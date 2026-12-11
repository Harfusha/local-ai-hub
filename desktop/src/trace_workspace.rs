//! A selected trace is a live workspace with exact identity and bounded event history.
use super::*;

#[path = "i18n/trace_workspace.rs"]
mod translations;

const POLL_INTERVAL: Duration = Duration::from_secs(1);
const MAX_EVENTS: usize = 500;
const MAX_EVENT_BYTES: usize = 2 * 1024 * 1024;
const MAX_DISPLAY_CHARS: usize = 160_000;
const CONTENT_WINDOW_CHARS: usize = 8_192;
const MAX_CONTENT_PAGE_CHARS: usize = 262_144;
const MAX_ERROR_CHARS: usize = 2_048;

fn bounded_error(message: &str) -> String {
    match message.char_indices().nth(MAX_ERROR_CHARS) {
        Some((end, _)) => format!("{}\n… Additional error detail omitted.", &message[..end]),
        None => message.to_owned(),
    }
}

#[derive(Clone)]
pub(super) struct ContentRead {
    trace_id: String,
    scope_id: u64,
    generation: u64,
    field: String,
    offset: u64,
}

pub(super) enum ContentReceipt {
    Loaded,
    Failed,
    Rejected,
}

struct ContentPage {
    text: String,
    offset: u64,
    next_offset: u64,
    total_chars: u64,
    storage_truncated: bool,
    encoding: String,
}

struct RetainedContent {
    field: String,
    requested_offset: u64,
    page: Option<ContentPage>,
    window_offset: u64,
    window_end: u64,
    window_bytes: std::ops::Range<usize>,
    error: Option<String>,
}

impl RetainedContent {
    fn new(field: String, offset: u64) -> Self {
        Self {
            field,
            requested_offset: offset,
            page: None,
            window_offset: offset,
            window_end: offset,
            window_bytes: 0..0,
            error: None,
        }
    }

    /// Keep a single bounded server page. Subdivide it only for display, without
    /// rewriting its canonical offsets or skipping the undisplayed characters.
    fn show_window(&mut self, offset: u64) -> bool {
        let Some(page) = &self.page else { return false };
        if offset < page.offset
            || offset > page.next_offset
            || (offset == page.next_offset && page.next_offset < page.total_chars)
        {
            return false;
        }
        let start = page
            .text
            .char_indices()
            .nth((offset - page.offset) as usize)
            .map(|(byte, _)| byte)
            .unwrap_or(page.text.len());
        let text = &page.text[start..];
        let end = text
            .char_indices()
            .nth(CONTENT_WINDOW_CHARS)
            .map(|(byte, _)| byte)
            .unwrap_or(text.len());
        self.window_offset = offset;
        self.window_end = offset + text[..end].chars().count() as u64;
        self.window_bytes = start..start + end;
        self.requested_offset = offset;
        self.error = None;
        true
    }

    fn text(&self) -> Option<&str> {
        self.page
            .as_ref()
            .map(|page| &page.text[self.window_bytes.clone()])
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum Tab {
    #[default]
    Overview,
    Output,
    Thinking,
    Tools,
    Input,
    Events,
    Raw,
}

impl Tab {
    const ALL: [Self; 7] = [
        Self::Overview,
        Self::Output,
        Self::Thinking,
        Self::Tools,
        Self::Input,
        Self::Events,
        Self::Raw,
    ];

    fn label(self) -> &'static str {
        match self {
            Self::Overview => "Overview",
            Self::Output => "Output",
            Self::Thinking => "Thinking",
            Self::Tools => "Tools",
            Self::Input => "Input",
            Self::Events => "Events",
            Self::Raw => "Raw",
        }
    }
}

#[derive(Clone)]
pub(super) struct Read {
    pub trace_id: String,
    pub scope_id: u64,
    after: i64,
    before: i64,
}

pub(super) struct State {
    trace_id: String,
    scope_id: u64,
    tab: Tab,
    follow: bool,
    follow_output: bool,
    last_read: Instant,
    last_observed: Option<Instant>,
    cursor: i64,
    backward_page: bool,
    events: Vec<Value>,
    dropped_events: usize,
    gaps: Vec<(i64, i64)>,
    error: Option<String>,
    reads: BTreeMap<u64, Read>,
    content_generation: u64,
    content: Option<RetainedContent>,
    content_reads: BTreeMap<u64, ContentRead>,
}

impl Default for State {
    fn default() -> Self {
        Self {
            trace_id: String::new(),
            scope_id: 0,
            tab: Tab::Overview,
            follow: true,
            follow_output: true,
            last_read: Instant::now(),
            last_observed: None,
            cursor: 0,
            backward_page: false,
            events: Vec::new(),
            dropped_events: 0,
            gaps: Vec::new(),
            error: None,
            reads: BTreeMap::new(),
            content_generation: 0,
            content: None,
            content_reads: BTreeMap::new(),
        }
    }
}

impl State {
    fn select(&mut self, trace_id: &str, scope_id: u64) {
        if self.trace_id == trace_id && self.scope_id == scope_id {
            return;
        }
        let reads = std::mem::take(&mut self.reads);
        let content_reads = std::mem::take(&mut self.content_reads);
        *self = Self {
            trace_id: trace_id.into(),
            scope_id,
            reads,
            content_generation: self.content_generation.wrapping_add(1),
            content_reads,
            ..Self::default()
        };
    }

    pub(super) fn leave(&mut self) {
        let reads = std::mem::take(&mut self.reads);
        let content_reads = std::mem::take(&mut self.content_reads);
        *self = Self {
            reads,
            content_generation: self.content_generation.wrapping_add(1),
            content_reads,
            ..Self::default()
        };
    }

    pub(super) fn record_request(&mut self, request_id: u64, scope_id: u64, payload: &Value) {
        if payload["op"] != "trace_detail" {
            return;
        }
        let Some(trace_id) = payload["args"]["id"].as_str().filter(|id| !id.is_empty()) else {
            return;
        };
        self.select(trace_id, scope_id);
        self.last_read = Instant::now();
        if payload["args"]["before"]
            .as_i64()
            .is_some_and(|before| before > 0)
        {
            self.follow = false;
        }
        self.reads.insert(
            request_id,
            Read {
                trace_id: trace_id.into(),
                scope_id,
                after: payload["args"]["after"].as_i64().unwrap_or(0),
                before: payload["args"]["before"].as_i64().unwrap_or(0),
            },
        );
    }

    pub(super) fn take_request(&mut self, request_id: u64) -> Option<Read> {
        self.reads.remove(&request_id)
    }

    fn close_content(&mut self) {
        self.content_generation = self.content_generation.wrapping_add(1);
        self.content = None;
    }

    fn open_content(&mut self, field: &str, offset: u64) -> Option<Value> {
        self.content_generation = self.content_generation.wrapping_add(1);
        let content = self
            .content
            .get_or_insert_with(|| RetainedContent::new(field.into(), offset));
        if content.field != field {
            *content = RetainedContent::new(field.into(), offset);
        }
        content.requested_offset = offset;
        content.error = None;
        if content.show_window(offset) {
            return None;
        }
        Some(content_request(&self.trace_id, field, offset))
    }

    pub(super) fn prepare_content_request(&mut self, scope_id: u64, payload: &Value) {
        let (Some(trace_id), Some(field), Some(offset)) = (
            payload["args"]["id"]
                .as_str()
                .filter(|value| !value.is_empty()),
            payload["args"]["field"]
                .as_str()
                .filter(|value| !value.is_empty()),
            payload["args"]["offset"].as_u64(),
        ) else {
            return;
        };
        self.select(trace_id, scope_id);
        if !self
            .content
            .as_ref()
            .is_some_and(|content| content.field == field && content.requested_offset == offset)
        {
            self.open_content(field, offset);
        }
    }

    pub(super) fn record_content_request(
        &mut self,
        request_id: u64,
        scope_id: u64,
        payload: &Value,
    ) {
        let Some(content) = &self.content else { return };
        if payload["op"] != "trace_content"
            || payload["args"]["id"].as_str() != Some(self.trace_id.as_str())
            || payload["args"]["field"].as_str() != Some(content.field.as_str())
            || payload["args"]["offset"].as_u64() != Some(content.requested_offset)
            || scope_id != self.scope_id
        {
            return;
        }
        self.content_reads.insert(
            request_id,
            ContentRead {
                trace_id: self.trace_id.clone(),
                scope_id,
                generation: self.content_generation,
                field: content.field.clone(),
                offset: content.requested_offset,
            },
        );
    }

    pub(super) fn take_content_request(&mut self, request_id: u64) -> Option<ContentRead> {
        self.content_reads.remove(&request_id)
    }

    fn content_pending(&self) -> bool {
        self.content_reads.values().any(|read| {
            read.scope_id == self.scope_id
                && read.trace_id == self.trace_id
                && read.generation == self.content_generation
        })
    }

    pub(super) fn observe_content(
        &mut self,
        read: &ContentRead,
        scope_id: u64,
        selected_trace: &str,
        result: &Result<Value, String>,
    ) -> ContentReceipt {
        let Some(content) = &mut self.content else {
            return ContentReceipt::Rejected;
        };
        if read.trace_id != selected_trace
            || read.trace_id != self.trace_id
            || read.scope_id != scope_id
            || read.scope_id != self.scope_id
            || read.generation != self.content_generation
            || read.field != content.field
            || read.offset != content.requested_offset
        {
            return ContentReceipt::Rejected;
        }
        let value = match result {
            Ok(value) if value["success"] == true => value,
            Ok(value) => {
                content.error = Some(bounded_error(
                    value["error"]
                        .as_str()
                        .unwrap_or("Retained content could not be loaded."),
                ));
                return ContentReceipt::Failed;
            }
            Err(error) => {
                content.error = Some(bounded_error(error));
                return ContentReceipt::Failed;
            }
        };
        let page = &value["content_page"];
        let parsed = (|| {
            if value["trace_id"].as_str()? != read.trace_id || page["field"].as_str()? != read.field
            {
                return None;
            }
            let text = page["text"].as_str()?;
            if text.len() > MAX_CONTENT_PAGE_CHARS * 4 {
                return None;
            }
            let count = text.chars().count();
            if count > MAX_CONTENT_PAGE_CHARS {
                return None;
            }
            let offset = page["offset"].as_u64()?;
            let next_offset = page["next_offset"].as_u64()?;
            let total_chars = page["total_chars"].as_u64()?;
            let encoding = page["encoding"].as_str()?;
            if total_chars > i64::MAX as u64
                || offset != read.offset.min(total_chars)
                || offset.checked_add(count as u64)? != next_offset
                || next_offset > total_chars
                || page["has_more"].as_bool()? != (next_offset < total_chars)
                || (count == 0 && next_offset < total_chars)
                || !matches!(encoding, "text" | "json")
            {
                return None;
            }
            Some(ContentPage {
                text: text.into(),
                offset,
                next_offset,
                total_chars,
                storage_truncated: page["storage_truncated"].as_bool()?,
                encoding: encoding.into(),
            })
        })();
        let Some(page) = parsed else {
            content.error = Some("The retained page did not match this trace, field or character range. The last readable page is kept.".into());
            return ContentReceipt::Failed;
        };
        let offset = page.offset;
        content.page = Some(page);
        content.show_window(offset);
        ContentReceipt::Loaded
    }

    #[cfg(test)]
    pub(super) fn load_content_fixture(&mut self, scope_id: u64, detail: &Value, content: &Value) {
        let trace_id = detail["session"]["trace_id"].as_str().unwrap();
        self.select(trace_id, scope_id);
        self.observe(
            &Read {
                trace_id: trace_id.into(),
                scope_id,
                after: 0,
                before: 0,
            },
            detail,
        );
        self.tab = Tab::Output;
        let field = content["content_page"]["field"].as_str().unwrap();
        let offset = content["content_page"]["offset"].as_u64().unwrap();
        let payload = self.open_content(field, offset).unwrap();
        self.record_content_request(0, scope_id, &payload);
        let read = self.take_content_request(0).unwrap();
        assert!(matches!(
            self.observe_content(&read, scope_id, trace_id, &Ok(content.clone())),
            ContentReceipt::Loaded
        ));
    }

    pub(super) fn record_error(&mut self, error: &str) {
        self.error = Some(bounded_error(error));
        self.follow = false;
        self.last_read = Instant::now();
    }

    pub(super) fn observe(&mut self, read: &Read, value: &Value) {
        if read.trace_id != self.trace_id
            || read.scope_id != self.scope_id
            || value["session"]["trace_id"].as_str() != Some(read.trace_id.as_str())
        {
            return;
        }
        self.last_read = Instant::now();
        self.last_observed = Some(self.last_read);
        self.error = None;
        self.backward_page = read.before > 0;
        if read.after == 0 && read.before == 0 {
            self.events.clear();
            self.gaps.clear();
            self.dropped_events = 0;
            self.cursor = 0;
        }
        if value["cursor_reset"] == true {
            self.events.clear();
            self.gaps.clear();
            self.dropped_events = 0;
            self.cursor = 0;
        }
        if let Some(events) = value["events"].as_array() {
            let mut merged: BTreeMap<i64, Value> = self
                .events
                .drain(..)
                .filter_map(|event| event["seq"].as_i64().map(|seq| (seq, event)))
                .collect();
            for event in events {
                if let Some(seq) = event["seq"].as_i64().filter(|seq| *seq > 0) {
                    merged.insert(seq, event.clone());
                }
            }
            let mut bytes = 0;
            let mut kept = Vec::new();
            // Retain the requested end of history. Keeping the newest events
            // while paging backward would silently discard every older page
            // as soon as the desktop buffer filled up.
            let mut candidates: Vec<_> = merged.into_values().collect();
            if !self.backward_page {
                candidates.reverse();
            }
            for event in candidates {
                let size = event.to_string().len();
                if kept.len() >= MAX_EVENTS || bytes + size > MAX_EVENT_BYTES {
                    self.dropped_events += 1;
                } else {
                    bytes += size;
                    kept.push(event);
                }
            }
            if !self.backward_page {
                kept.reverse();
            }
            self.events = kept;
        }
        if let Some(cursor) = value["next_seq"].as_i64() {
            self.cursor = self.cursor.max(cursor);
        }
        for gap in value["gap_ranges"].as_array().into_iter().flatten() {
            if let (Some(from), Some(to)) = (gap["from_seq"].as_i64(), gap["to_seq"].as_i64()) {
                if !self.gaps.contains(&(from, to)) {
                    self.gaps.push((from, to));
                }
            }
        }
        self.gaps.truncate(64);
    }
}

fn is_active(session: &Value) -> bool {
    matches!(session["state"].as_str(), Some("queued" | "running"))
}

fn poll_due(
    snapshot: Option<&Value>,
    selected: &str,
    follow: bool,
    focused: bool,
    idle: bool,
    elapsed: Duration,
) -> bool {
    follow
        && focused
        && idle
        && elapsed >= POLL_INTERVAL
        && !selected.is_empty()
        && snapshot.is_some_and(|value| {
            value["success"] == true
                && value["session"]["trace_id"].as_str() == Some(selected)
                && is_active(&value["session"])
        })
}

fn detail_request(trace_id: &str, after: i64) -> Value {
    request(
        "trace_detail",
        json!({"id": trace_id, "after": after, "before": 0}),
    )
}

fn selected_trace_snapshot<'a>(
    snapshot: Option<&'a Value>,
    view: &str,
    trace_id: &str,
) -> Option<&'a Value> {
    snapshot.filter(|value| {
        view == "Trace detail" && value["session"]["trace_id"].as_str() == Some(trace_id)
    })
}

fn content_request(trace_id: &str, field: &str, offset: u64) -> Value {
    request(
        "trace_content",
        json!({
            "id": trace_id, "field": field, "offset": offset, "confirmed": true,
        }),
    )
}

fn next_page_request(trace_id: &str, snapshot: &Value, backward: bool) -> Option<Value> {
    if snapshot["has_more"] != true {
        return None;
    }
    if backward {
        let before = snapshot["events_before_seq"]
            .as_i64()
            .filter(|before| *before > 0)?;
        Some(request(
            "trace_detail",
            json!({"id": trace_id, "after": 0, "before": before}),
        ))
    } else {
        let after = snapshot["next_seq"].as_i64().filter(|after| *after > 0)?;
        Some(detail_request(trace_id, after))
    }
}

fn field_text(value: Option<&Value>) -> Option<String> {
    value.filter(|value| !value.is_null()).map(|value| {
        value
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| serde_json::to_string_pretty(value).unwrap_or_default())
    })
}

fn state_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "running" | "queued" => theme::accent(ui),
        "done" | "completed" => theme::status_color(ui, Some(true)),
        "failed" | "error" => ui.visuals().error_fg_color,
        "interrupted" | "cancelled" => ui.visuals().warn_fg_color,
        _ => theme::muted(ui),
    }
}

fn duration_label(session: &Value) -> String {
    let duration = session["duration_ms"]
        .as_f64()
        .map(|value| value / 1000.0)
        .or_else(|| {
            let created = session["created_at"].as_f64()?;
            let last = session["finished_at"]
                .as_f64()
                .filter(|value| *value > 0.0)
                .or_else(|| session["updated_at"].as_f64())?;
            Some(last - created)
        })
        .filter(|value| value.is_finite() && *value >= 0.0);
    match duration {
        Some(value) if value >= 60.0 => format!("{}m {:.0}s", (value / 60.0) as u64, value % 60.0),
        Some(value) => format!("{value:.1}s"),
        None => "—".into(),
    }
}

fn token_label(session: &Value) -> String {
    let response = &session["response"];
    let total = response
        .pointer("/usage/total_tokens")
        .and_then(Value::as_u64)
        .or_else(|| session["total_tokens"].as_u64());
    if let Some(total) = total {
        return total.to_string();
    }
    let input = response
        .pointer("/usage/prompt_tokens")
        .and_then(Value::as_u64)
        .or_else(|| response["prompt_eval_count"].as_u64());
    let output = response
        .pointer("/usage/completion_tokens")
        .and_then(Value::as_u64)
        .or_else(|| response["eval_count"].as_u64());
    match (input, output) {
        (Some(input), Some(output)) => format!("{input} in · {output} out"),
        (Some(input), None) => format!("{input} in · — out"),
        (None, Some(output)) => format!("— in · {output} out"),
        _ => "—".into(),
    }
}

/// Keep stream previews at their newest end without cutting a UTF-8 character.
/// Copy still uses the complete field returned by the service.
fn content_preview(text: &str, newest: bool) -> &str {
    if newest {
        let start = text
            .char_indices()
            .rev()
            .nth(MAX_DISPLAY_CHARS - 1)
            .map(|(offset, _)| offset)
            .unwrap_or(0);
        &text[start..]
    } else {
        let end = text
            .char_indices()
            .nth(MAX_DISPLAY_CHARS)
            .map(|(offset, _)| offset)
            .unwrap_or(text.len());
        &text[..end]
    }
}

// Keep content labels, reader settings, and header actions explicit at call sites.
#[allow(clippy::too_many_arguments)]
fn content_panel(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &str,
    value: Option<&Value>,
    empty: &str,
    follow: bool,
    rows: usize,
    header_controls: impl FnOnce(&mut egui::Ui),
) -> Option<egui::scroll_area::ScrollAreaOutput<egui::Response>> {
    let text = value.filter(|value| !value.is_null()).map(|value| {
        if let Some(text) = value.as_str() {
            std::borrow::Cow::Borrowed(text)
        } else {
            std::borrow::Cow::Owned(serde_json::to_string_pretty(value).unwrap_or_default())
        }
    });
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.strong(title);
            let state = trace::capture_state(value, "");
            if state != "Produced" {
                theme::badge(ui, translations::text(locale, state), theme::muted(ui));
            }
            if let Some(text) = &text {
                let copy_label = translations::text(locale, "Copy");
                let response = ui.small_button(copy_label);
                response.widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), format!("{copy_label} {title}"))
                });
                if response.clicked() {
                    ui.ctx().copy_text(text.to_string());
                }
            }
            header_controls(ui);
        });
        let Some(text) = text.filter(|text| !text.is_empty()) else {
            ui.add_space(8.0);
            ui.add(egui::Label::new(egui::RichText::new(empty).weak()).wrap());
            return None;
        };
        if value.is_some_and(|value| value["truncated"] == true || value["has_more"] == true) {
            ui.colored_label(ui.visuals().warn_fg_color,
                translations::text(locale, "This is a captured preview. Open the retained content to read all available pages."));
        }
        let newest = matches!(title, "Output" | "Thinking");
        let preview = content_preview(&text, newest);
        if preview.len() != text.len() {
            let shown = translations::text(locale, if newest { "latest" } else { "first" });
            let summary = translations::text(locale, "Showing the {shown} {max} characters. Copy {title} includes all {bytes} loaded bytes.")
                .replace("{shown}", shown)
                .replace("{max}", &MAX_DISPLAY_CHARS.to_string())
                .replace("{title}", title)
                .replace("{bytes}", &text.len().to_string());
            ui.small(summary);
        }
        Some(content_reader(ui, title, preview, follow, rows))
    }).inner
}

fn stream_panel(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    field: &str,
    projection: &trace::Trace<'_>,
    empty: &str,
    follow: bool,
    rows: usize,
) -> bool {
    let (title, value) = if field == "thinking" {
        ("Thinking", projection.thinking)
    } else {
        ("Output", projection.output)
    };
    let preview = &projection.session["content_previews"][field];
    if let (Some(offset), Some(shown), Some(total)) = (
        preview["offset"].as_u64(),
        preview["shown_chars"].as_u64(),
        preview["total_chars"].as_u64(),
    ) {
        if offset > 0 {
            let previous = translations::text(
                locale,
                if field == "thinking" {
                    "earlier text is in the thinking events below"
                } else {
                    "earlier output is available in the retained reader"
                },
            );
            let summary = translations::text(
                locale,
                "Latest {shown} of {total} captured characters · {previous}",
            )
            .replace("{shown}", &shown.to_string())
            .replace("{total}", &total.to_string())
            .replace("{previous}", previous);
            ui.add(egui::Label::new(egui::RichText::new(summary).small().weak()).wrap());
        }
    }
    let value = value.map(|value| {
        if value["preview_position"] == "tail" && value["preview"].is_string() {
            &value["preview"]
        } else {
            value
        }
    });
    let output = content_panel(ui, locale, title, value, empty, follow, rows, |_| {});
    output.is_some_and(|output| reader_scrolled_away(ui, title, &output))
}

fn reader_scrolled_away(
    ui: &egui::Ui,
    title: &str,
    output: &egui::scroll_area::ScrollAreaOutput<egui::Response>,
) -> bool {
    let offset = output.state.clamped_offset().y;
    let at_end = offset + output.inner_rect.height() >= output.content_size.y - 2.0;
    let key = ui.make_persistent_id(("trace_reader_position", title));
    ui.ctx().data_mut(|data| {
        let previous = data.get_temp::<f32>(key);
        data.insert_temp(key, offset);
        !at_end && previous.is_some_and(|previous| offset < previous - 1.0)
    })
}

fn content_reader(
    ui: &mut egui::Ui,
    title: &str,
    text: &str,
    follow: bool,
    rows: usize,
) -> egui::scroll_area::ScrollAreaOutput<egui::Response> {
    let height =
        (ui.text_style_height(&egui::TextStyle::Monospace) * rows as f32).clamp(80.0, 480.0);
    let follow_id = ui.make_persistent_id(("trace_content_follow", title));
    let resumed = ui.ctx().data_mut(|data| {
        let resumed = follow && data.get_temp::<bool>(follow_id) == Some(false);
        data.insert_temp(follow_id, follow);
        resumed
    });
    egui::ScrollArea::vertical()
        .id_salt(("trace_content", title))
        .max_height(height)
        .auto_shrink([false, true])
        .stick_to_bottom(follow)
        .animated(false)
        .show(ui, |ui| {
            let response = ui
                .with_layout(egui::Layout::top_down(egui::Align::LEFT), |ui| {
                    ui.add(egui::Label::new(egui::RichText::new(text).monospace()).wrap())
                })
                .inner;
            if resumed {
                ui.scroll_to_cursor_animation(
                    Some(egui::Align::BOTTOM),
                    egui::style::ScrollAnimation::none(),
                );
            }
            response
        })
}

fn live_label_for(
    locale: crate::settings::Locale,
    follow: bool,
    focused: bool,
    idle: bool,
    reading: bool,
) -> &'static str {
    if !follow || !focused {
        translations::text(locale, "Paused")
    } else if reading {
        translations::text(locale, "Updating…")
    } else if !idle {
        translations::text(locale, "Waiting for current operation")
    } else {
        translations::text(locale, "Live · 1 s")
    }
}

#[cfg(test)]
fn live_label(follow: bool, focused: bool, idle: bool, reading: bool) -> &'static str {
    live_label_for(
        crate::settings::Locale::English,
        follow,
        focused,
        idle,
        reading,
    )
}

fn observed_age(locale: crate::settings::Locale, elapsed: Duration) -> String {
    match elapsed.as_secs() {
        0..=2 => translations::text(locale, "Updated just now").into(),
        seconds @ 3..=59 => translations::text(locale, "Updated {seconds}s ago")
            .replace("{seconds}", &seconds.to_string()),
        seconds => translations::text(locale, "Updated {minutes}m ago")
            .replace("{minutes}", &(seconds / 60).to_string()),
    }
}

fn trace_details(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    session: &Value,
    snapshot: &Value,
    observed: Option<Instant>,
    selected: Tab,
) -> Option<Tab> {
    let mut next = None;
    if let Some(observed) = observed {
        ui.small(observed_age(locale, observed.elapsed()));
    }
    ui.horizontal_wrapped(|ui| {
        for (label, value) in [
            (
                translations::text(locale, "Model"),
                session["model"]
                    .as_str()
                    .filter(|value| !value.is_empty())
                    .unwrap_or(translations::text(locale, "Not reported"))
                    .to_owned(),
            ),
            (
                translations::text(locale, "Recorded duration"),
                duration_label(session),
            ),
            (translations::text(locale, "Tokens"), token_label(session)),
            (
                translations::text(locale, "Retained events"),
                snapshot["events_total"]
                    .as_u64()
                    .map(|count| count.to_string())
                    .unwrap_or_else(|| "—".into()),
            ),
        ] {
            ui.label(egui::RichText::new(format!("{label} · {value}")).small())
                .on_hover_text(value);
        }
    });
    let mut tab_responses = Vec::with_capacity(Tab::ALL.len());
    let mut focus_tab = None;
    ui.horizontal_wrapped(|ui| {
        for (index, tab) in Tab::ALL.into_iter().enumerate() {
            let response = ui.add(
                egui::Button::new(translations::text(locale, tab.label()))
                    .selected(selected == tab),
            );
            if response.clicked() {
                next = Some(tab);
                response.request_focus();
            }
            if response.has_focus() {
                let key = ui.input(|input| {
                    input.events.iter().find_map(|event| match event {
                        egui::Event::Key {
                            key,
                            pressed: true,
                            modifiers: egui::Modifiers::NONE,
                            ..
                        } if matches!(
                            key,
                            egui::Key::ArrowLeft
                                | egui::Key::ArrowRight
                                | egui::Key::Home
                                | egui::Key::End
                        ) =>
                        {
                            Some(*key)
                        }
                        _ => None,
                    })
                });
                if let Some(key) = key {
                    if let Some(target) = trace_tab_key_target(index, key) {
                        ui.input_mut(|input| {
                            input.consume_key(egui::Modifiers::NONE, key);
                        });
                        next = Some(target);
                        focus_tab = Some(target);
                    }
                }
            }
            tab_responses.push((tab, response));
        }
    });
    if let Some(target) = focus_tab {
        if let Some((_, response)) = tab_responses.iter().find(|(tab, _)| *tab == target) {
            response.request_focus();
        }
    }
    next
}

fn trace_tab_key_target(index: usize, key: egui::Key) -> Option<Tab> {
    match key {
        egui::Key::ArrowLeft => index.checked_sub(1).and_then(|index| Tab::ALL.get(index)),
        egui::Key::ArrowRight => Tab::ALL.get(index + 1),
        egui::Key::Home => Tab::ALL.first(),
        egui::Key::End => Tab::ALL.last(),
        _ => None,
    }
    .copied()
}

fn event_kind(event: &Value) -> &str {
    event["event_type"]
        .as_str()
        .or_else(|| event["kind"].as_str())
        .unwrap_or("Event")
}

fn event_label(locale: crate::settings::Locale, kind: &str) -> (String, String) {
    let label = match kind {
        "request_received" => "Request received",
        "request_body_captured" => "Request body captured",
        "model_request" => "Model request",
        "output_delta" => "Output update",
        "thinking" => "Thinking",
        "tool_call" => "Tool call",
        "tool_result" => "Tool result",
        "scheduled" => "Scheduled",
        "async_job_submitted" => "Async job submitted",
        "handler_started" => "Handler started",
        "prewarm_attempt_failed" => "Prewarm attempt failed",
        "progress" => "Progress",
        "queued" => "Queued",
        "running" => "Running",
        "retry" => "Retry",
        "recovered" => "Recovered",
        "done" => "Done",
        "failed" => "Failed",
        "cancelled" => "Cancelled",
        "expired" => "Expired",
        "outcome_unknown" => "Outcome unknown",
        "state" => "State update",
        _ => "Event",
    };
    (
        translations::text(locale, label).to_owned(),
        translations::text(locale, "Event type: {}").replace("{}", kind),
    )
}

fn render_events<'a>(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    events: impl IntoIterator<Item = &'a Value>,
    tools_only: bool,
    idle: bool,
) -> Option<String> {
    let mut read_field = None;
    let filtered: Vec<_> = events
        .into_iter()
        .filter(|event| !tools_only || matches!(event_kind(event), "tool_call" | "tool_result"))
        .collect();
    if filtered.is_empty() {
        theme::empty_state(
            ui,
            if tools_only {
                translations::text(locale, "No tool calls in the loaded events")
            } else {
                translations::text(locale, "No events loaded yet")
            },
            translations::text(
                locale,
                "Load another event page or follow this trace while it is running.",
            ),
        );
        return None;
    }
    for event in filtered {
        let sanitized = trace::sanitize(event);
        let event = &sanitized;
        ui.push_id(event["seq"].as_i64().unwrap_or_default(), |ui| {
            theme::card(ui).inner_margin(12).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                let kind = event_kind(event);
                let (event_label, event_tooltip) = event_label(locale, kind);
                ui.horizontal_wrapped(|ui| {
                    theme::badge(ui, &records::display(&event["seq"]), theme::muted(ui));
                    let label = trace::retry_attempt_label(event)
                        .map(|retry| {
                            format!(
                                "{} · {}",
                                translations::text(locale, "Retry"),
                                retry.strip_prefix("Retry · ").unwrap_or(&retry)
                            )
                        })
                        .unwrap_or(event_label);
                    ui.strong(label).on_hover_text(event_tooltip);
                    if let Some(name) = event["payload"]["name"].as_str() {
                        ui.label(name);
                    }
                    let payload = event.get("payload").unwrap_or(event);
                    if ui.small_button(translations::text(locale, "Copy event")).clicked() {
                        ui.ctx()
                            .copy_text(serde_json::to_string_pretty(payload).unwrap_or_default());
                    }
                    if let Some(seq) = event["seq"].as_u64().filter(|seq| *seq > 0) {
                        if ui.add_enabled(idle, egui::Button::new(translations::text(locale, "Read full event")).small())
                            .on_hover_text(translations::text(locale, "Read this exact event's retained payload, including text beyond the preview"))
                            .clicked()
                        {
                            read_field = Some(format!("event:{seq}"));
                        }
                    }
                });
                let payload = event.get("payload").unwrap_or(event);
                let text = field_text(payload.get("text").or(Some(payload))).unwrap_or_default();
                let mut preview = text.as_str();
                if let Some((cutoff, _)) = text.char_indices().nth(4_000) {
                    preview = &text[..cutoff];
                    ui.small(
                        translations::text(locale, "Event preview shortened. Copy event contains the complete loaded payload."),
                    );
                }
                ui.add(
                    egui::Label::new(egui::RichText::new(preview).monospace().size(12.0)).wrap(),
                );
            });
        });
        ui.add_space(4.0);
    }
    read_field
}

enum ContentAction {
    Open(String, u64),
    Close,
    Latest,
}

fn content_title(locale: crate::settings::Locale, field: &str) -> String {
    match field {
        "output" => translations::text(locale, "Retained output").into(),
        "request" => translations::text(locale, "Captured input").into(),
        "effective_payload" => translations::text(locale, "Effective model input").into(),
        "response" => translations::text(locale, "Captured response").into(),
        field => format!(
            "{} {} · {}",
            translations::text(locale, "Event"),
            field.strip_prefix("event:").unwrap_or(field),
            translations::text(locale, "retained payload")
        ),
    }
}

fn read_content_button(
    ui: &mut egui::Ui,
    label: &str,
    field: &str,
    idle: bool,
) -> Option<ContentAction> {
    ui.add_enabled(idle, egui::Button::new(label))
        .clicked()
        .then(|| ContentAction::Open(field.into(), 0))
}

fn read_full_input_button(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    label: &str,
    field: &str,
    idle: bool,
) -> Option<ContentAction> {
    let response = ui.add_enabled(
        idle,
        egui::Button::new(translations::text(locale, "Read full")).small(),
    );
    response
        .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, response.enabled(), label));
    response
        .clicked()
        .then(|| ContentAction::Open(field.into(), 0))
}

fn error_details_menu(ui: &mut egui::Ui, label: &str, error: &str) {
    ui.menu_button(label, |ui| {
        ui.set_max_width(360.0);
        egui::ScrollArea::vertical()
            .max_height(160.0)
            .show(ui, |ui| {
                ui.add(egui::Label::new(error).wrap());
            });
    });
}

fn output_content_controls(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    session: &Value,
    idle: bool,
) -> Option<ContentAction> {
    let mut action = None;
    ui.horizontal_wrapped(|ui| {
        let earlier = session["content_previews"]["output"]["offset"]
            .as_u64()
            .unwrap_or(0);
        if earlier > 0
            && ui
                .add_enabled(
                    idle,
                    egui::Button::new(translations::text(locale, "Earlier output")),
                )
                .clicked()
        {
            action = Some(ContentAction::Open(
                "output".into(),
                earlier.saturating_sub(CONTENT_WINDOW_CHARS as u64),
            ));
        }
        if trace::capture_state(session.get("output"), "") == "Produced" {
            action = read_content_button(
                ui,
                translations::text(locale, "Read output from beginning"),
                "output",
                idle,
            )
            .or(action.take());
        } else if trace::capture_state(session.get("response"), "") == "Produced" {
            action = read_content_button(
                ui,
                translations::text(locale, "Read captured response"),
                "response",
                idle,
            )
            .or(action.take());
        }
    });
    action
}

fn retained_content_panel(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    content: &RetainedContent,
    pending: bool,
    idle: bool,
) -> Option<ContentAction> {
    let mut action = None;
    let compact = ui
        .ctx()
        .input(|input| input.content_rect().height() < 700.0);
    theme::card(ui)
        .inner_margin(if compact { 8 } else { 12 })
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            let range = content.page.as_ref().map(|page| {
                if content.window_end == content.window_offset {
                    translations::text(locale, "No captured characters in this field.").into()
                } else {
                    format!("Characters {}–{} of {} at this read",
                        content.window_offset + 1, content.window_end, page.total_chars)
                }
            });
            ui.horizontal_wrapped(|ui| {
                if compact {
                    let title = ui.strong(content_title(locale, &content.field));
                    if content.page.as_ref().is_some_and(|page| page.encoding == "json") {
                        title.on_hover_text(translations::text(locale, "JSON is shown as recorded. A long value may continue on the next page."));
                    }
                    if let Some(range) = &range { ui.small(range); }
                } else {
                    ui.heading(content_title(locale, &content.field));
                    theme::badge(ui, translations::text(locale, "Reading retained content"), theme::muted(ui));
                }
            });
            if let Some(page) = &content.page {
                if !compact { ui.small(range.as_ref().unwrap()); }
                if !compact && page.encoding == "json" {
                    ui.small(
                        translations::text(locale, "JSON is shown as recorded. A long value may continue on the next page."),
                    );
                }
                if page.storage_truncated {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(locale, "The service reports incomplete stored content."),
                    );
                }
            }
            ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(
                        idle && content.page.is_some() && content.window_offset > 0,
                        egui::Button::new(translations::text(locale, "Earlier")),
                    )
                    .clicked()
                {
                    let stride = content
                        .page
                        .as_ref()
                        .map(|page| {
                            (page.next_offset - page.offset).clamp(1, CONTENT_WINDOW_CHARS as u64)
                        })
                        .unwrap_or(CONTENT_WINDOW_CHARS as u64);
                    action = Some(ContentAction::Open(
                        content.field.clone(),
                        content.window_offset.saturating_sub(stride),
                    ));
                }
                if ui
                    .add_enabled(
                        idle && content
                            .page
                            .as_ref()
                            .is_some_and(|page| content.window_end < page.total_chars),
                        egui::Button::new(translations::text(locale, "Newer")),
                    )
                    .clicked()
                {
                    action = Some(ContentAction::Open(
                        content.field.clone(),
                        content.window_end,
                    ));
                }
                if ui
                    .add_enabled(
                        idle && content.window_offset > 0,
                        egui::Button::new(translations::text(locale, "Beginning")),
                    )
                    .clicked()
                {
                    action = Some(ContentAction::Open(content.field.clone(), 0));
                }
                if ui
                    .button(if content.field == "output" {
                        translations::text(locale, "Latest output")
                    } else {
                        translations::text(locale, "Back to trace")
                    })
                    .clicked()
                {
                    action = Some(if content.field == "output" {
                        ContentAction::Latest
                    } else {
                        ContentAction::Close
                    });
                }
                if let Some(text) = content.text().filter(|text| !text.is_empty()) {
                    if ui.small_button(translations::text(locale, "Copy this page")).clicked() {
                        ui.ctx().copy_text(text.to_owned());
                    }
                }
            });
            if pending {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(translations::text(locale, "Loading retained content…"));
                });
            } else if content.error.is_some() || content.page.is_none() {
                ui.horizontal_wrapped(|ui| {
                    if content.error.is_some() {
                        ui.colored_label(ui.visuals().error_fg_color, translations::text(locale, "Content read failed"));
                    }
                    if ui
                        .add_enabled(idle, egui::Button::new(translations::text(locale, "Retry content read")))
                        .clicked()
                    {
                        action = Some(ContentAction::Open(
                            content.field.clone(),
                            content.requested_offset,
                        ));
                    }
                    if let Some(error) = &content.error {
                        error_details_menu(ui, translations::text(locale, "Content error"), error);
                    }
                });
            }
            if let Some(text) = content.text() {
                // A fresh window starts at its beginning, independently of live output scroll.
                ui.push_id((&content.field, content.window_offset), |ui| {
                    content_reader(ui, translations::text(locale, "Retained content"), text, false, 26);
                });
            }
        });
    action
}

impl Desktop {
    fn apply_trace_content_action(&mut self, ctx: &egui::Context, action: ContentAction) {
        match action {
            ContentAction::Open(field, offset) => {
                if let Some(payload) = self.trace_workspace.open_content(&field, offset) {
                    self.submit(ctx, "Trace content".into(), payload);
                }
            }
            ContentAction::Close => {
                self.trace_workspace.close_content();
                if self.snapshot_view != "Trace detail"
                    || self.snapshot.as_ref().is_none_or(|value| {
                        value["session"]["trace_id"].as_str() != Some(self.entity.as_str())
                    })
                {
                    self.submit(
                        ctx,
                        "Trace detail".into(),
                        detail_request(&self.entity, self.trace_workspace.cursor),
                    );
                }
            }
            ContentAction::Latest => {
                self.trace_workspace.close_content();
                self.trace_workspace.tab = Tab::Output;
                self.trace_workspace.follow_output = true;
                self.trace_workspace.follow = true;
                self.submit(
                    ctx,
                    "Trace detail".into(),
                    detail_request(&self.entity, self.trace_workspace.cursor),
                );
            }
        }
    }

    pub(super) fn follow_selected_trace(&mut self, ctx: &egui::Context) {
        if self.current() != "Trace index" || self.snapshot_view != "Trace detail" {
            return;
        }
        if self.trace_workspace.trace_id != self.entity
            || self.trace_workspace.scope_id != self.scope_id
        {
            return;
        }
        let focused = ctx.input(|input| input.focused);
        let idle =
            self.operations.is_empty() && self.can_edit_context() && !self.shell.expanded_actions;
        let elapsed = self.trace_workspace.last_read.elapsed();
        if poll_due(
            self.snapshot.as_ref(),
            &self.entity,
            self.trace_workspace.follow,
            focused,
            idle,
            elapsed,
        ) {
            let payload = detail_request(&self.entity, self.trace_workspace.cursor);
            self.submit(ctx, "Trace detail".into(), payload);
        } else if poll_due(
            self.snapshot.as_ref(),
            &self.entity,
            self.trace_workspace.follow,
            focused,
            idle,
            POLL_INTERVAL,
        ) {
            ctx.request_repaint_after(POLL_INTERVAL.saturating_sub(elapsed));
        }
    }

    fn trace_workspace_matches_selection(&self) -> bool {
        self.trace_workspace.trace_id == self.entity
            && self.trace_workspace.scope_id == self.scope_id
    }

    pub(super) fn has_selected_trace(&self) -> bool {
        self.current() == "Trace index"
            && !self.entity.is_empty()
            && (selected_trace_snapshot(self.snapshot.as_ref(), &self.snapshot_view, &self.entity)
                .is_some()
                || (self.trace_workspace_matches_selection()
                    && (self.operations.iter().any(|operation| {
                        operation.label == "Trace detail" && operation.scope_id == self.scope_id
                    }) || self.trace_workspace.error.is_some()
                        || self.trace_workspace.content.is_some())))
    }

    pub(super) fn refresh_selected_trace(&mut self, ctx: &egui::Context) -> bool {
        if !self.has_selected_trace() {
            return false;
        }
        if self.operations.is_empty() && self.can_edit_context() {
            let after = if self.trace_workspace_matches_selection() {
                self.trace_workspace.cursor
            } else {
                0
            };
            self.load_trace_events_after(ctx, after);
        }
        true
    }

    fn load_trace_events_after(&mut self, ctx: &egui::Context, after: i64) {
        self.trace_cursor = after;
        self.trace_before = 0;
        self.submit(
            ctx,
            "Trace detail".into(),
            detail_request(&self.entity, after),
        );
    }

    pub(super) fn render_trace_workspace(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
    ) -> bool {
        if self.shell.expanded_actions || !self.has_selected_trace() {
            return false;
        }
        // A cached result can be restored before its event reader is rebuilt.
        // Borrow the response fields directly to avoid copying retained content.
        let snapshot =
            selected_trace_snapshot(self.snapshot.as_ref(), &self.snapshot_view, &self.entity);
        if let Some(snapshot) = &snapshot {
            if !self.trace_workspace_matches_selection() {
                self.trace_workspace.select(&self.entity, self.scope_id);
                let read = Read {
                    trace_id: self.entity.clone(),
                    scope_id: self.scope_id,
                    after: 0,
                    before: 0,
                };
                self.trace_workspace.observe(&read, snapshot);
            }
        }
        let active = snapshot.is_some_and(|snapshot| is_active(&snapshot["session"]));
        let idle = self.operations.is_empty() && self.can_edit_context();
        let request_id_for_logs = snapshot
            .filter(|value| {
                value["success"] == true && value["session"]["request_id_exact"] != false
            })
            .and_then(|value| records::recovery_request_id(&value["session"]))
            .filter(|id| {
                !id.eq_ignore_ascii_case("redacted")
                    && id.bytes().any(|byte| byte.is_ascii_alphanumeric())
                    && id
                        .bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() || b"._:-".contains(&byte))
            })
            .map(str::to_owned);
        let offer_logs = request_id_for_logs.is_some() && self.trace_workspace.content.is_none();
        let mut back = false;
        let mut open_logs = false;
        let mut load_after = None;
        let mut page_request = None;
        let mut content_action = None;
        let mut scrolled_away = false;
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    self.can_navigate(),
                    egui::Button::new(translations::text(self.locale, "Back to traces")),
                )
                .clicked()
            {
                back = true;
            }
            if ui
                .add_enabled(
                    idle,
                    egui::Button::new(translations::text(self.locale, "Refresh trace")),
                )
                .clicked()
            {
                load_after = Some(self.trace_workspace.cursor);
            }
            if offer_logs {
                open_logs = ui
                    .add_enabled(
                        self.can_navigate(),
                        egui::Button::new(translations::text(self.locale, "Service logs")),
                    )
                    .on_hover_text(translations::text(
                        self.locale,
                        "Filter the latest Hub log by this request ID",
                    ))
                    .clicked();
            }
            if ui
                .add_enabled(
                    self.can_edit_context(),
                    egui::Button::new(translations::text(self.locale, "Trace tools")),
                )
                .on_hover_text(translations::text(
                    self.locale,
                    "Event cursors, stored content pages, metrics and redacted export",
                ))
                .clicked()
            {
                self.shell.expanded_actions = true;
            }
            if active
                && ui
                    .add(egui::Button::new(if self.trace_workspace.follow {
                        translations::text(self.locale, "Pause live updates")
                    } else {
                        translations::text(self.locale, "Resume live updates")
                    }))
                    .clicked()
            {
                self.trace_workspace.follow = !self.trace_workspace.follow;
                if self.trace_workspace.follow && idle {
                    load_after = Some(self.trace_workspace.cursor);
                }
            }
            if (!self.trace_workspace.follow_output || self.trace_workspace.content.is_some())
                && ui
                    .button(translations::text(self.locale, "Jump to latest"))
                    .on_hover_text(translations::text(
                        self.locale,
                        "Return to the newest output and resume live updates",
                    ))
                    .clicked()
            {
                content_action = Some(ContentAction::Latest);
            }
        });
        if let (true, Some(request_id)) = (open_logs, request_id_for_logs) {
            self.open_request_logs(ctx, &request_id);
            return true;
        }
        if back {
            self.view_id = self.view_id.wrapping_add(1);
            self.clear_response();
            self.entity.clear();
            self.refresh(ctx);
            return true;
        }
        if let Some(error) = &self.trace_workspace.error {
            let compact_reader = self.trace_workspace.content.is_some()
                && ctx.input(|input| input.content_rect().height() < 700.0);
            theme::card(ui)
                .inner_margin(if compact_reader { 8 } else { 12 })
                .show(ui, |ui| {
                    if compact_reader {
                        ui.horizontal_wrapped(|ui| {
                            theme::badge(
                                ui,
                                translations::text(self.locale, "Updates paused"),
                                ui.visuals().error_fg_color,
                            );
                            ui.small(translations::text(
                                self.locale,
                                "Retained content is still available.",
                            ));
                            error_details_menu(
                                ui,
                                translations::text(self.locale, "Refresh error"),
                                error,
                            );
                        });
                    } else {
                        theme::badge(
                            ui,
                            translations::text(self.locale, "Updates paused"),
                            ui.visuals().error_fg_color,
                        );
                        ui.label(error);
                        ui.small(translations::text(
                            self.locale,
                            "The last captured content is kept. Refresh the trace to try again.",
                        ));
                    }
                });
        }
        // Reborrow after the toolbar: navigation and control changes above
        // must not require cloning megabytes of captured content each frame.
        let Some(snapshot) =
            selected_trace_snapshot(self.snapshot.as_ref(), &self.snapshot_view, &self.entity)
        else {
            if let Some(content) = &self.trace_workspace.content {
                ui.small(format!(
                    "{} {}",
                    translations::text(self.locale, "Trace"),
                    self.entity
                ));
                content_action = retained_content_panel(
                    ui,
                    self.locale,
                    content,
                    self.trace_workspace.content_pending(),
                    idle,
                )
                .or(content_action.take());
            } else if self.trace_workspace.error.is_none() {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "Loading trace"),
                    translations::text(
                        self.locale,
                        "Recorded input, output and events will appear here.",
                    ),
                );
            }
            if let Some(action) = content_action {
                self.apply_trace_content_action(ctx, action);
                return true;
            }
            if let Some(after) = load_after {
                self.load_trace_events_after(ctx, after);
            }
            return true;
        };
        let Some(projection) = trace::trace(snapshot) else {
            return true;
        };
        let session = projection.session;
        let compact_reader = self.trace_workspace.content.is_some()
            && ctx.input(|input| input.content_rect().height() < 700.0);
        let mut selected_tab = None;
        ui.add_space(8.0);
        theme::card(ui)
            .inner_margin(if compact_reader { 8 } else { 12 })
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(
                                session["action"]
                                    .as_str()
                                    .filter(|value| !value.is_empty())
                                    .unwrap_or(translations::text(self.locale, "Retained trace")),
                            )
                            .size(if compact_reader { 15.0 } else { 19.0 })
                            .strong(),
                        )
                        .wrap(),
                    );
                    let state = session["state"]
                        .as_str()
                        .unwrap_or(translations::text(self.locale, "State unavailable"));
                    theme::badge(ui, state, state_color(ui, state));
                    if is_active(session) {
                        let live = self.trace_workspace.follow && ctx.input(|input| input.focused);
                        let reading = self.operations.iter().any(|operation| {
                            operation.label == "Trace detail" && operation.scope_id == self.scope_id
                        });
                        theme::badge(
                            ui,
                            live_label_for(
                                self.locale,
                                self.trace_workspace.follow,
                                ctx.input(|input| input.focused),
                                idle,
                                reading,
                            ),
                            if live {
                                theme::accent(ui)
                            } else {
                                theme::muted(ui)
                            },
                        );
                    }
                    if compact_reader {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(format!(
                                    "{} {}",
                                    translations::text(self.locale, "Trace"),
                                    self.entity
                                ))
                                .small(),
                            )
                            .wrap(),
                        );
                        ui.menu_button(translations::text(self.locale, "Trace details"), |ui| {
                            selected_tab = trace_details(
                                ui,
                                self.locale,
                                session,
                                snapshot,
                                self.trace_workspace.last_observed,
                                self.trace_workspace.tab,
                            );
                        });
                    }
                });
                if !compact_reader {
                    selected_tab = trace_details(
                        ui,
                        self.locale,
                        session,
                        snapshot,
                        self.trace_workspace.last_observed,
                        self.trace_workspace.tab,
                    );
                }
            });
        if let Some(tab) = selected_tab {
            self.trace_workspace.tab = tab;
            self.trace_workspace.close_content();
        }
        if self.trace_workspace.content.is_none() && self.trace_workspace.tab != Tab::Input {
            ui.horizontal_wrapped(|ui| {
            ui.small(
                translations::text(self.locale, "{loaded} events loaded · {latest} on latest page · cursor {cursor}")
                    .replace("{loaded}", &self.trace_workspace.events.len().to_string())
                    .replace("{latest}", &projection.events.len().to_string())
                    .replace("{cursor}", &self.trace_workspace.cursor.to_string()),
            );
            if ui
                .add_enabled(
                    idle && self.trace_workspace.cursor > 0,
                    egui::Button::new(translations::text(self.locale, "First event page")),
                )
                .clicked()
            {
                self.trace_workspace.follow = false;
                load_after = Some(0);
            }
            let next_page =
                next_page_request(&self.entity, snapshot, self.trace_workspace.backward_page);
            if ui
                .add_enabled(
                    idle && next_page.is_some(),
                    egui::Button::new(if self.trace_workspace.backward_page {
                        translations::text(self.locale, "Older event page")
                    } else {
                        translations::text(self.locale, "Next event page")
                    }),
                )
                .clicked()
            {
                page_request = next_page;
            }
            if self.trace_workspace.content.is_none() && matches!(
                self.trace_workspace.tab,
                Tab::Output | Tab::Thinking | Tab::Overview
            ) {
                if ui.checkbox(&mut self.trace_workspace.follow_output, translations::text(self.locale, "Follow output"))
                    .on_hover_text(translations::text(self.locale, "Keep output and thinking at their newest text. Scrolling up holds your reading position; Jump to latest resumes updates."))
                    .changed()
                {
                    self.trace_workspace.follow = self.trace_workspace.follow_output;
                    if self.trace_workspace.follow && idle { load_after = Some(self.trace_workspace.cursor); }
                }
                if !self.trace_workspace.follow_output {
                    ui.small(translations::text(self.locale, "Reading position held · Jump to latest resumes updates"));
                }
            }
        });
        }
        egui::ScrollArea::vertical().id_salt(("trace_workspace", &self.entity, self.trace_workspace.tab.label()))
            .auto_shrink([false, false]).show(ui, |ui| {
                if let Some(content) = &self.trace_workspace.content {
                    content_action = retained_content_panel(ui, self.locale, content, self.trace_workspace.content_pending(), idle)
                        .or(content_action.take());
                    return;
                }
                if self.trace_workspace.tab != Tab::Input && self.trace_workspace.dropped_events > 0 {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(self.locale, "{dropped} loaded events are outside the desktop buffer. Use First event page to read them again.")
                            .replace("{dropped}", &self.trace_workspace.dropped_events.to_string()),
                    );
                }
                if self.trace_workspace.tab != Tab::Input {
                    for (from, to) in &self.trace_workspace.gaps {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            translations::text(self.locale, "Retention gap · events {from}–{to} are unavailable.")
                                .replace("{from}", &from.to_string())
                                .replace("{to}", &to.to_string()),
                        );
                    }
                }
                for (field, message) in [
                    ("page_truncated", "This event page reached its response limit. Load the next event page to continue."),
                    ("payload_truncated", "Some captured fields are previews or incomplete. Open their retained content below to read available pages."),
                    ("cursor_reset", "The server reset the event cursor to retained history."),
                ] {
                    if snapshot[field] == true && (self.trace_workspace.tab != Tab::Input || field == "payload_truncated") {
                        ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, message));
                    }
                }
                let output_empty = translations::text(self.locale, "No output has been captured yet. It will appear as the model produces it when detailed telemetry is enabled.");
                let thinking_empty = translations::text(self.locale, "No thinking content was captured. This model or request may not provide a separate thinking stream.");
                let follow = self.trace_workspace.follow_output;
                match self.trace_workspace.tab {
                    Tab::Overview => {
                        let effective = session.get("effective_payload").filter(|value| trace::capture_state(Some(value), "") == "Produced");
                        let original = session.get("request").filter(|value| trace::capture_state(Some(value), "") == "Produced");
                        let input = effective.or(original).or(projection.input);
                        let (input_title, input_reader) = if effective.is_some() {
                            ("Effective model input", Some(("Read full effective input", "effective_payload")))
                        } else if original.is_some() {
                            ("Original request", Some(("Read full input", "request")))
                        } else {
                            ("Recorded input preview", None)
                        };
                        if ui.available_width() >= 900.0 {
                            ui.columns(2, |columns| {
                                content_panel(&mut columns[0], self.locale, translations::text(self.locale, input_title), input, translations::text(self.locale, "Input was not captured for this request."), false, 16, |_| {});
                                if let Some((label, field)) = input_reader {
                                    content_action = read_content_button(&mut columns[0], translations::text(self.locale, label), field, idle).or(content_action.take());
                                }
                                scrolled_away |= stream_panel(&mut columns[1], self.locale, "output", &projection, output_empty, follow, 16);
                                content_action = output_content_controls(&mut columns[1], self.locale, session, idle).or(content_action.take());
                            });
                        } else {
                            content_panel(ui, self.locale, translations::text(self.locale, input_title), input, translations::text(self.locale, "Input was not captured for this request."), false, 16, |_| {});
                            if let Some((label, field)) = input_reader {
                                content_action = read_content_button(ui, translations::text(self.locale, label), field, idle).or(content_action.take());
                            }
                            scrolled_away |= stream_panel(ui, self.locale, "output", &projection, output_empty, follow, 16);
                            content_action = output_content_controls(ui, self.locale, session, idle).or(content_action.take());
                        }
                        ui.add_space(6.0);
                        if projection.thinking.is_some() {
                            scrolled_away |= stream_panel(ui, self.locale, "thinking", &projection, thinking_empty, follow, 7);
                            if ui.button(translations::text(self.locale, "Read thinking events")).clicked() { self.trace_workspace.tab = Tab::Thinking; }
                        }
                        if session["error"].as_str().is_some_and(|value| !value.is_empty()) {
                            content_panel(ui, self.locale, translations::text(self.locale, "Recorded error"), session.get("error"), translations::text(self.locale, "No error was captured."), false, 4, |_| {});
                        }
                        ui.add_space(10.0);
                        theme::section_heading(ui, translations::text(self.locale, "Recent tools"), translations::text(self.locale, "Recorded calls and results from the loaded event pages."));
                        let tools: Vec<_> = self.trace_workspace.events.iter().filter(|event| matches!(event_kind(event), "tool_call" | "tool_result")).rev().take(4).collect();
                        content_action = render_events(ui, self.locale, tools.into_iter().rev(), true, idle)
                            .map(|field| ContentAction::Open(field, 0)).or(content_action.take());
                    }
                    Tab::Output => {
                        scrolled_away |= stream_panel(ui, self.locale, "output", &projection, output_empty, follow, 24);
                        content_action = output_content_controls(ui, self.locale, session, idle).or(content_action.take());
                    }
                    Tab::Thinking => {
                        scrolled_away |= stream_panel(ui, self.locale, "thinking", &projection, thinking_empty, follow, 16);
                        ui.add_space(8.0);
                        theme::section_heading(ui, translations::text(self.locale, "Recorded thinking events"), translations::text(self.locale, "Open an event to read its full retained payload. Use the event page controls above for earlier history."));
                        content_action = render_events(ui, self.locale, self.trace_workspace.events.iter().filter(|event| event_kind(event) == "thinking"), false, idle)
                            .map(|field| ContentAction::Open(field, 0)).or(content_action.take());
                    }
                    Tab::Tools => {
                        content_action = render_events(ui, self.locale, &self.trace_workspace.events, true, idle)
                            .map(|field| ContentAction::Open(field, 0)).or(content_action.take());
                    }
                    Tab::Input => {
                        let effective = session.get("effective_payload").filter(|value| trace::capture_state(Some(value), "") == "Produced");
                        // The latest event page may contain a tool's arguments.
                        // Keep the original request stable as those pages advance.
                        let original = session.get("request").filter(|value| trace::capture_state(Some(value), "") == "Produced");
                        let show_original = |ui: &mut egui::Ui| {
                            let mut action = None;
                            content_panel(ui, self.locale, translations::text(self.locale, "Original request"), original, translations::text(self.locale, "The original request was not captured."), false, 12, |ui| {
                                action = original.and_then(|_| read_full_input_button(ui, self.locale, translations::text(self.locale, "Read full input"), "request", idle));
                            });
                            action
                        };
                        let show_effective = |ui: &mut egui::Ui| {
                            let read = |ui: &mut egui::Ui| {
                                effective.and_then(|_| read_full_input_button(ui, self.locale, translations::text(self.locale, "Read full effective input"), "effective_payload", idle))
                            };
                            if effective.is_some() && effective == original {
                                ui.small(translations::text(self.locale, "The effective input preview matches the original request preview."));
                                read(ui)
                            } else {
                                let mut action = None;
                                content_panel(ui, self.locale, translations::text(self.locale, "Effective model input"), effective, translations::text(self.locale, "The effective model payload was not captured."), false, 12, |ui| {
                                    action = read(ui);
                                });
                                action
                            }
                        };
                        let action = if original.is_some() && effective.is_some() && original != effective && ui.available_width() >= 560.0 {
                            ui.columns(2, |columns| {
                                let original_action = show_original(&mut columns[0]);
                                show_effective(&mut columns[1]).or(original_action)
                            })
                        } else {
                            let original_action = show_original(ui);
                            ui.add_space(10.0);
                            show_effective(ui).or(original_action)
                        };
                        content_action = action.or(content_action.take());
                        if original.is_none() && effective.is_none() && projection.input.is_some() {
                            content_panel(ui, self.locale, translations::text(self.locale, "Recorded input preview"), projection.input, "", false, 12, |_| {});
                        }
                    }
                    Tab::Events => {
                        content_action = render_events(ui, self.locale, &self.trace_workspace.events, false, idle)
                            .map(|field| ContentAction::Open(field, 0)).or(content_action.take());
                    }
                    Tab::Raw => {
                        let safe_snapshot = trace::sanitize(snapshot);
                        content_panel(ui, self.locale, translations::text(self.locale, "Recorded response"), Some(&safe_snapshot), translations::text(self.locale, "No response was recorded."), false, 30, |_| {});
                        ui.small(translations::text(self.locale, "This is the latest recorded response page. The Events tab also contains earlier pages retained in this window."));
                        if trace::capture_state(session.get("response"), "") == "Produced" {
                            content_action = read_content_button(ui, translations::text(self.locale, "Read captured response"), "response", idle).or(content_action.take());
                        }
                    }
                }
            });
        if scrolled_away && self.trace_workspace.follow_output {
            self.trace_workspace.follow_output = false;
            // Hold the captured window as well as its scroll position: a live
            // tail otherwise removes earlier text underneath the reader.
            self.trace_workspace.follow = false;
        }
        if let Some(action) = content_action {
            self.apply_trace_content_action(ctx, action);
            return true;
        }
        if let Some(after) = load_after {
            self.load_trace_events_after(ctx, after);
        } else if let Some(payload) = page_request {
            self.trace_cursor = payload["args"]["after"].as_i64().unwrap_or(0);
            self.trace_before = payload["args"]["before"].as_i64().unwrap_or(0);
            self.submit(ctx, "Trace detail".into(), payload);
        }
        true
    }
}

#[cfg(test)]
#[path = "trace_content_tests.rs"]
mod content_tests;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn event_labels_translate_known_kinds_and_keep_raw_identifiers() {
        let (known, known_tooltip) = event_label(crate::settings::Locale::Czech, "tool_call");
        assert_eq!(known, "Volání nástroje");
        assert_eq!(known_tooltip, "Typ události: tool_call");

        let (unknown, unknown_tooltip) =
            event_label(crate::settings::Locale::Czech, "vendor_specific_event");
        assert_eq!(unknown, "Událost");
        assert_eq!(unknown_tooltip, "Typ události: vendor_specific_event");
    }

    #[test]
    fn focused_trace_tabs_move_with_arrows_home_and_end() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let locale = crate::settings::Locale::English;
        let session = json!({});
        let snapshot = json!({});
        let frame = |events, selected| {
            let mut next = None;
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| next = trace_details(ui, locale, &session, &snapshot, None, selected),
            );
            (output, next)
        };
        let (output, _) = frame(vec![], Tab::Overview);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some("Output")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("trace output tab is accessible");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let _ = frame(
            vec![
                egui::Event::PointerMoved(position),
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            Tab::Overview,
        );
        let (_, clicked) = frame(
            vec![egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: false,
                modifiers: egui::Modifiers::NONE,
            }],
            Tab::Overview,
        );
        assert_eq!(clicked, Some(Tab::Output));
        let (_, next) = frame(
            vec![egui::Event::Key {
                key: egui::Key::ArrowRight,
                physical_key: Some(egui::Key::ArrowRight),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
            Tab::Output,
        );
        assert_eq!(next, Some(Tab::Thinking));
        let (_, last) = frame(
            vec![egui::Event::Key {
                key: egui::Key::End,
                physical_key: Some(egui::Key::End),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
            Tab::Thinking,
        );
        assert_eq!(last, Some(Tab::Raw));
        let (_, first) = frame(
            vec![egui::Event::Key {
                key: egui::Key::Home,
                physical_key: Some(egui::Key::Home),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
            Tab::Raw,
        );
        assert_eq!(first, Some(Tab::Overview));
        let (_, modified) = frame(
            vec![egui::Event::Key {
                key: egui::Key::ArrowRight,
                physical_key: Some(egui::Key::ArrowRight),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::SHIFT,
            }],
            Tab::Overview,
        );
        assert_eq!(modified, None);
    }

    fn page(id: &str, state: &str, seq: i64) -> Value {
        json!({"success":true,"session":{"trace_id":id,"state":state,"action":"review","model":"local-model",
            "request":{"prompt":"Keep token=literal exactly"},"output":"Captured output","thinking":"Captured thinking"},
            "events":[{"seq":seq,"event_type":"tool_call","payload":{"name":"read_file"}}],
            "next_seq":seq,"has_more":false,"events_total":seq})
    }

    #[test]
    fn polling_requires_the_selected_active_focused_idle_trace() {
        let active = page("trace_a", "running", 1);
        assert!(poll_due(
            Some(&active),
            "trace_a",
            true,
            true,
            true,
            POLL_INTERVAL
        ));
        for (follow, focused, idle) in [
            (false, true, true),
            (true, false, true),
            (true, true, false),
        ] {
            assert!(!poll_due(
                Some(&active),
                "trace_a",
                follow,
                focused,
                idle,
                POLL_INTERVAL
            ));
        }
        assert!(!poll_due(
            Some(&active),
            "trace_b",
            true,
            true,
            true,
            POLL_INTERVAL
        ));
        assert!(!poll_due(
            Some(&active),
            "trace_a",
            true,
            true,
            true,
            Duration::ZERO
        ));
        assert!(!poll_due(
            Some(&page("trace_a", "done", 1)),
            "trace_a",
            true,
            true,
            true,
            POLL_INTERVAL
        ));
        assert!(!poll_due(None, "trace_a", true, true, true, POLL_INTERVAL));
    }

    #[test]
    fn live_status_distinguishes_paused_waiting_and_in_flight_reads() {
        assert_eq!(live_label(true, true, true, false), "Live · 1 s");
        assert_eq!(live_label(true, true, false, true), "Updating…");
        assert_eq!(
            live_label(true, true, false, false),
            "Waiting for current operation"
        );
        assert_eq!(live_label(false, true, true, false), "Paused");
        assert_eq!(live_label(true, false, true, false), "Paused");
    }

    #[test]
    fn long_stream_previews_keep_the_latest_unicode_text_and_inputs_keep_the_start() {
        let text = format!("start{}latest", "ě".repeat(MAX_DISPLAY_CHARS));
        let latest = content_preview(&text, true);
        let first = content_preview(&text, false);
        assert!(latest.ends_with("latest"));
        assert!(!latest.starts_with("start"));
        assert!(first.starts_with("start"));
        assert!(!first.ends_with("latest"));
        assert_eq!(latest.chars().count(), MAX_DISPLAY_CHARS);
        assert_eq!(first.chars().count(), MAX_DISPLAY_CHARS);
        assert_eq!(content_preview("Small output", true), "Small output");
        assert_eq!(content_preview("", false), "");
    }

    #[test]
    fn content_readers_follow_new_output_in_a_bounded_viewport_and_pause_in_place() {
        let ctx = egui::Context::default();
        let frame = |title: &str, text: &str, follow| {
            let mut result = None;
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    result = Some(content_reader(ui, title, text, follow, 6));
                },
            );
            result.unwrap()
        };
        let initial = "Captured output line\n".repeat(80);
        let later = "Captured output line\n".repeat(120);
        let _ = frame("Output", &initial, true);
        let following = frame("Output", &initial, true);
        assert!(following.state.clamped_offset().y > 0.0);
        assert!(following.inner_rect.height() <= 150.0);
        let updated = frame("Output", &later, true);
        assert!(updated.state.clamped_offset().y > following.state.clamped_offset().y);
        let paused = frame(
            "Output",
            &format!("{later}{}", "More output\n".repeat(40)),
            false,
        );
        assert_eq!(
            paused.state.clamped_offset().y,
            updated.state.clamped_offset().y
        );
        let resumed = frame(
            "Output",
            &format!("{later}{}", "More output\n".repeat(40)),
            true,
        );
        assert!(
            resumed.state.clamped_offset().y > paused.state.clamped_offset().y,
            "resume={} paused={} content={} viewport={}",
            resumed.state.clamped_offset().y,
            paused.state.clamped_offset().y,
            resumed.content_size.y,
            resumed.inner_rect.height()
        );
        // A different panel starts independently at the top when following is off.
        let _ = frame("Input", &initial, false);
        let input = frame("Input", &initial, false);
        assert_eq!(input.state.clamped_offset().y, 0.0);
    }

    #[test]
    fn stream_panels_render_literal_latest_text_and_disclose_earlier_content() {
        let snapshot = json!({
            "session": {
                "output": {"preview":"Newest output · token=literal 😀", "preview_position":"tail",
                    "offset":200000, "original_chars":208192, "has_more":true},
                "thinking":"Newest thought · captured exactly 秘密",
                "content_previews": {
                    "output":{"offset":200000,"shown_chars":8192,"total_chars":208192},
                    "thinking":{"offset":100000,"shown_chars":8192,"total_chars":108192}
                }
            },
            "events":[]
        });
        let projection = trace::trace(&snapshot).unwrap();
        for (field, literal, metadata) in [
            (
                "output",
                "Newest output · token=literal 😀",
                "Latest 8192 of 208192",
            ),
            (
                "thinking",
                "Newest thought · captured exactly 秘密",
                "Latest 8192 of 108192",
            ),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let frame = || {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(900.0, 600.0),
                        )),
                        ..Default::default()
                    },
                    |ui| {
                        stream_panel(
                            ui,
                            crate::settings::Locale::English,
                            field,
                            &projection,
                            "No captured text",
                            true,
                            12,
                        );
                    },
                )
            };
            let _ = frame();
            let output = frame();
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(
                labels.contains(&literal),
                "The literal stream text must be readable"
            );
            assert!(labels.iter().any(|label| label.starts_with(metadata)));
            assert!(!labels
                .iter()
                .any(|label| label.contains("preview_position")));
            assert!(!labels.iter().any(|label| label.contains("original_chars")));
        }
    }

    #[test]
    fn selected_trace_paging_merges_exact_events_and_first_page_resets_the_buffer() {
        let mut state = State::default();
        state.record_request(1, 4, &detail_request("trace_a", 0));
        let first = state.take_request(1).unwrap();
        state.observe(&first, &page("trace_a", "running", 1));
        state.record_request(2, 4, &detail_request("trace_a", 1));
        let second = state.take_request(2).unwrap();
        state.observe(&second, &page("trace_a", "running", 2));
        state.observe(&second, &page("trace_a", "running", 2));
        assert_eq!(state.events.len(), 2);
        assert_eq!(state.cursor, 2);
        state.observe(&first, &page("trace_a", "done", 1));
        assert_eq!(state.events.len(), 1);
        assert_eq!(state.cursor, 1);
        assert_eq!(
            detail_request("trace_a", 7)["args"],
            json!({"id":"trace_a","after":7,"before":0})
        );
    }

    #[test]
    fn changing_trace_or_scope_rejects_a_late_page_and_preserves_literal_content() {
        let mut state = State::default();
        state.record_request(1, 2, &detail_request("trace_old", 0));
        let old = state.take_request(1).unwrap();
        state.record_request(2, 2, &detail_request("trace_new", 0));
        let new = state.take_request(2).unwrap();
        state.observe(&old, &page("trace_old", "running", 50));
        assert!(state.events.is_empty());
        state.observe(&new, &page("trace_new", "running", 3));
        assert_eq!(state.cursor, 3);
        state.select("trace_new", 3);
        state.observe(&new, &page("trace_new", "running", 99));
        assert!(state.events.is_empty());
        let raw = page("trace_new", "done", 3);
        let projected = trace::trace(&raw).unwrap();
        assert_eq!(
            projected.input.unwrap()["prompt"],
            "Keep token=literal exactly"
        );
        assert_eq!(projected.thinking, Some(&json!("Captured thinking")));
        assert_eq!(
            field_text(Some(&json!("token=literal"))),
            Some("token=literal".into())
        );
    }

    #[test]
    fn trace_errors_pause_automatic_reads_without_erasing_loaded_events() {
        let mut state = State::default();
        state.record_request(1, 0, &detail_request("trace_a", 0));
        let read = state.take_request(1).unwrap();
        state.observe(&read, &page("trace_a", "running", 1));
        state.record_error("Hub is not reachable.");
        assert!(!state.follow);
        assert_eq!(state.cursor, 1);
        assert_eq!(state.events.len(), 1);
        assert!(state.error.is_some());
    }

    #[test]
    fn trace_metrics_keep_missing_and_partial_usage_distinct_from_zero() {
        assert_eq!(duration_label(&json!({})), "—");
        assert_eq!(
            duration_label(&json!({"created_at":10,"updated_at":13.5})),
            "3.5s"
        );
        assert_eq!(token_label(&json!({})), "—");
        assert_eq!(
            token_label(&json!({"response":{"usage":{"total_tokens":0}}})),
            "0"
        );
        assert_eq!(
            token_label(&json!({"response":{"eval_count":17}})),
            "— in · 17 out"
        );
    }

    #[test]
    fn backward_history_pauses_live_reads_and_preserves_the_returned_page_direction() {
        let mut state = State::default();
        let payload = request(
            "trace_detail",
            json!({"id":"trace_a","after":0,"before":90}),
        );
        state.record_request(1, 0, &payload);
        assert!(!state.follow);
        let read = state.take_request(1).unwrap();
        let mut snapshot = page("trace_a", "running", 89);
        snapshot["has_more"] = json!(true);
        snapshot["events_before_seq"] = json!(40);
        state.observe(&read, &snapshot);
        assert!(state.backward_page);
        let next = next_page_request("trace_a", &snapshot, state.backward_page).unwrap();
        assert_eq!(next["args"], json!({"id":"trace_a","after":0,"before":40}));
        assert_eq!(
            next_page_request("trace_a", &snapshot, false).unwrap()["args"],
            json!({"id":"trace_a","after":89,"before":0})
        );
        snapshot["has_more"] = json!(false);
        assert!(next_page_request("trace_a", &snapshot, true).is_none());
    }

    #[test]
    fn backward_pages_remain_visible_when_the_event_buffer_is_full() {
        let mut state = State::default();
        state.record_request(1, 0, &detail_request("trace_a", 0));
        let first = state.take_request(1).unwrap();
        let mut latest = page("trace_a", "done", 600);
        latest["events"] = json!((101..=600)
            .map(|seq| json!({"seq":seq,"payload":{"text":"recent"}}))
            .collect::<Vec<_>>());
        state.observe(&first, &latest);
        assert_eq!(state.events.len(), MAX_EVENTS);

        let payload = request(
            "trace_detail",
            json!({"id":"trace_a","after":0,"before":101}),
        );
        state.record_request(2, 0, &payload);
        let older = state.take_request(2).unwrap();
        let mut history = page("trace_a", "done", 100);
        history["events"] = json!((1..=100)
            .map(|seq| json!({"seq":seq,"payload":{"text":"older"}}))
            .collect::<Vec<_>>());
        state.observe(&older, &history);
        assert_eq!(state.events.len(), MAX_EVENTS);
        assert_eq!(state.events.first().unwrap()["seq"], 1);
        assert_eq!(state.events.last().unwrap()["seq"], 500);
        assert_eq!(state.dropped_events, 100);
        assert_eq!(
            state.cursor, 600,
            "the live high-water mark remains separate"
        );
        assert!(!state.follow);

        state.record_request(3, 0, &detail_request("trace_a", 600));
        let newer = state.take_request(3).unwrap();
        state.observe(&newer, &page("trace_a", "running", 601));
        assert_eq!(state.events.len(), MAX_EVENTS);
        assert_eq!(state.events.first().unwrap()["seq"], 2);
        assert_eq!(state.events.last().unwrap()["seq"], 601);
    }

    #[test]
    fn cursor_reset_discards_old_retention_gaps_and_eviction_counts() {
        let mut state = State::default();
        state.record_request(1, 0, &detail_request("trace_a", 0));
        let first = state.take_request(1).unwrap();
        let mut initial = page("trace_a", "running", 20);
        initial["gap_ranges"] = json!([{"from_seq":1,"to_seq":19}]);
        state.observe(&first, &initial);
        state.dropped_events = 50;
        state.record_request(2, 0, &detail_request("trace_a", 20));
        let reset_read = state.take_request(2).unwrap();
        let mut reset = page("trace_a", "running", 1);
        reset["cursor_reset"] = json!(true);
        state.observe(&reset_read, &reset);
        assert_eq!(state.cursor, 1);
        assert!(state.gaps.is_empty());
        assert_eq!(state.dropped_events, 0);
        assert_eq!(state.events.len(), 1);
    }

    #[test]
    fn receive_does_not_replace_another_selected_trace_with_a_late_response() {
        for requested in ["trace_old", "trace_new"] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            (app.page, app.view) = view_destination("Trace index").unwrap();
            app.entity = requested.into();
            let payload = detail_request(requested, 0);
            let (key, mutating) = request_operation_key(&payload);
            app.trace_workspace
                .record_request(1, app.scope_id, &payload);
            let (sender, receiver) = mpsc::channel();
            app.operation_views.insert(1, app.view_id);
            app.operations.push(RunningOperation {
                request_id: 1,
                scope_id: app.scope_id,
                key,
                conflict_scope: app.repo.clone(),
                label: "Trace detail".into(),
                mutating,
                lifecycle_restart: false,
                receiver,
            });
            app.entity = "trace_new".into();
            app.snapshot_view = "Trace detail".into();
            app.snapshot = Some(page("trace_new", "running", 4));
            sender
                .send(Completed {
                    request_id: 1,
                    scope_id: app.scope_id,
                    view_id: app.view_id,
                    label: "Trace detail".into(),
                    result: Ok(page("trace_old", "done", 100)),
                    probe: false,
                    live: false,
                })
                .unwrap();
            app.receive();
            assert_eq!(
                app.snapshot.as_ref().unwrap()["session"]["trace_id"],
                "trace_new"
            );
            assert_eq!(app.snapshot.as_ref().unwrap()["next_seq"], 4);
            assert!(app.background_results.contains_key(&1));
            if requested == "trace_new" {
                assert!(!app.trace_workspace.follow);
                assert!(app.trace_workspace.error.is_some());
            }
        }
    }

    #[test]
    fn trace_opens_hub_logs_for_its_recorded_request_id() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-trace-log-test-installation".into();
        app.repo = "/repo/traced-project".into();
        (app.page, app.view) = view_destination("Trace index").unwrap();
        app.entity = "trace_a".into();
        app.snapshot_view = "Trace detail".into();
        app.snapshot = Some(page("trace_a", "completed", 1));
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    app.render_trace_workspace(ui, &ctx);
                },
            )
        };
        for (id, exact, link_expected) in [
            ("[redacted]", true, false),
            ("req_partial…", true, false),
            ("", true, false),
            ("req_unverified", false, false),
            ("req_trace_logs_123", true, true),
        ] {
            let session = &mut app.snapshot.as_mut().unwrap()["session"];
            session["request_id"] = json!(id);
            session["request_id_exact"] = json!(exact);
            let _ = frame(&mut app, vec![]);
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let link = tree.nodes.iter().find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some("Service logs")
            });
            if !link_expected {
                assert!(link.is_none(), "Unusable request ID was linked: {id:?}");
                continue;
            }
            let bounds = link
                .and_then(|(_, node)| node.bounds())
                .expect("Trace service logs link");
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(position),
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
        }
        assert_eq!(app.current(), "Service health");
        assert_eq!(app.repo, "/repo/traced-project");
        assert_eq!(app.filter, "req_trace_logs_123");
        assert_eq!(app.logs.tail_request(100)["args"]["source"], "hub");
        assert!(app.logs.tail_request(100)["args"]["before"].is_null());
        assert!(!app.auto_log);
        assert!(app.navigate_history(history::Direction::Back));
        assert_eq!(app.current(), "Trace index");
        assert_eq!(app.entity, "trace_a");
    }

    #[test]
    fn rendered_trace_has_direct_tabs_and_literal_input_without_a_reveal_gate() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Trace index").unwrap();
        app.entity = "trace_a".into();
        app.snapshot_view = "Trace detail".into();
        app.snapshot = Some(page("trace_a", "running", 1));
        app.snapshot.as_mut().unwrap()["session"]["effective_payload"] =
            json!({"prompt":"Prepared model payload"});
        app.snapshot.as_mut().unwrap()["events"][0]["payload"]["arguments"] =
            json!({"query":"Tool arguments are not the original request"});
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 1000.0),
                    )),
                    ..Default::default()
                },
                |ui| assert!(app.render_trace_workspace(ui, &ctx)),
            )
        };
        let _ = frame(&mut app);
        app.trace_workspace.tab = Tab::Input;
        let output = frame(&mut app);
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for label in [
            "Back to traces",
            "Pause live updates",
            "Overview",
            "Output",
            "Thinking",
            "Tools",
            "Input",
            "Events",
            "Raw",
            "Copy Original request",
            "Copy Effective model input",
        ] {
            assert!(labels.contains(&label), "Missing trace control: {label}");
        }
        assert!(labels
            .iter()
            .any(|label| label.contains("Keep token=literal exactly")));
        assert!(labels
            .iter()
            .any(|label| label.contains("Prepared model payload")));
        assert!(!labels
            .iter()
            .any(|label| label.contains("Tool arguments are not the original request")));
        assert!(!labels.iter().any(|label| label.contains("[redacted")));
    }
}
