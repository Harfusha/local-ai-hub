//! A selected trace is a live workspace with exact identity and bounded event history.
use super::*;

const POLL_INTERVAL: Duration = Duration::from_secs(1);
const MAX_EVENTS: usize = 500;
const MAX_EVENT_BYTES: usize = 2 * 1024 * 1024;
const MAX_DISPLAY_CHARS: usize = 160_000;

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
    cursor: i64,
    backward_page: bool,
    events: Vec<Value>,
    dropped_events: usize,
    gaps: Vec<(i64, i64)>,
    error: Option<String>,
    reads: BTreeMap<u64, Read>,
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
            cursor: 0,
            backward_page: false,
            events: Vec::new(),
            dropped_events: 0,
            gaps: Vec::new(),
            error: None,
            reads: BTreeMap::new(),
        }
    }
}

impl State {
    fn select(&mut self, trace_id: &str, scope_id: u64) {
        if self.trace_id == trace_id && self.scope_id == scope_id {
            return;
        }
        let reads = std::mem::take(&mut self.reads);
        *self = Self {
            trace_id: trace_id.into(),
            scope_id,
            reads,
            ..Self::default()
        };
    }

    pub(super) fn leave(&mut self) {
        let reads = std::mem::take(&mut self.reads);
        *self = Self {
            reads,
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

    pub(super) fn record_error(&mut self, error: &str) {
        self.error = Some(error.into());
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

fn content_panel(
    ui: &mut egui::Ui,
    title: &str,
    value: Option<&Value>,
    empty: &str,
    _follow: bool,
    _rows: usize,
) {
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.strong(title);
            let state = trace::capture_state(value, "");
            theme::badge(ui, state, if state == "Produced" { theme::accent(ui) } else { theme::muted(ui) });
            if let Some(text) = field_text(value) {
                if ui.small_button(format!("Copy {title}")).clicked() { ui.ctx().copy_text(text); }
            }
        });
        let Some(text) = field_text(value).filter(|text| !text.is_empty()) else {
            ui.add_space(8.0);
            ui.add(egui::Label::new(egui::RichText::new(empty).weak()).wrap());
            return;
        };
        if value.is_some_and(|value| value["truncated"] == true || value["has_more"] == true) {
            ui.colored_label(ui.visuals().warn_fg_color,
                "The server supplied a content preview. Open Trace tools to read the remaining stored content pages.");
        }
        let cutoff = text.char_indices().nth(MAX_DISPLAY_CHARS).map(|(offset, _)| offset);
        if let Some(cutoff) = cutoff {
            ui.small(format!("Showing the first {MAX_DISPLAY_CHARS} characters. Copy {title} includes the complete recorded field ({} bytes).", text.len()));
            ui.small(format!("{} bytes remain outside this preview.", text.len() - cutoff));
        }
        ui.add(egui::Label::new(egui::RichText::new(&text[..cutoff.unwrap_or(text.len())]).monospace()).wrap());
    });
}

fn event_kind(event: &Value) -> &str {
    event["event_type"]
        .as_str()
        .or_else(|| event["kind"].as_str())
        .unwrap_or("Event")
}

fn render_events(ui: &mut egui::Ui, events: &[Value], tools_only: bool) {
    let filtered: Vec<_> = events
        .iter()
        .filter(|event| !tools_only || matches!(event_kind(event), "tool_call" | "tool_result"))
        .collect();
    if filtered.is_empty() {
        theme::empty_state(
            ui,
            if tools_only {
                "No tool calls in the loaded events"
            } else {
                "No events loaded yet"
            },
            "Load another event page or follow this trace while it is running.",
        );
        return;
    }
    for event in filtered {
        ui.push_id(event["seq"].as_i64().unwrap_or_default(), |ui| {
            theme::card(ui).inner_margin(12).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                let kind = event_kind(event);
                ui.horizontal_wrapped(|ui| {
                    theme::badge(ui, &records::display(&event["seq"]), theme::muted(ui));
                    ui.strong(
                        trace::retry_attempt_label(event).unwrap_or_else(|| kind.replace('_', " ")),
                    );
                    if let Some(name) = event["payload"]["name"].as_str() {
                        ui.label(name);
                    }
                    let payload = event.get("payload").unwrap_or(event);
                    if ui.small_button("Copy event").clicked() {
                        ui.ctx()
                            .copy_text(serde_json::to_string_pretty(payload).unwrap_or_default());
                    }
                });
                let payload = event.get("payload").unwrap_or(event);
                let text = field_text(payload.get("text").or(Some(payload))).unwrap_or_default();
                let mut preview = text.as_str();
                if let Some((cutoff, _)) = text.char_indices().nth(4_000) {
                    preview = &text[..cutoff];
                    ui.small(
                        "Event preview shortened. Copy event contains the complete loaded payload.",
                    );
                }
                ui.add(
                    egui::Label::new(egui::RichText::new(preview).monospace().size(12.0)).wrap(),
                );
            });
        });
        ui.add_space(4.0);
    }
}

impl Desktop {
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

    pub(super) fn render_trace_workspace(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
    ) -> bool {
        if self.current() != "Trace index" || self.shell.expanded_actions {
            return false;
        }
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Trace detail")
            .filter(|value| value["session"]["trace_id"].as_str() == Some(self.entity.as_str()))
            .cloned();
        let opening = self.trace_workspace.trace_id == self.entity
            && !self.entity.is_empty()
            && (self
                .operations
                .iter()
                .any(|operation| operation.label == "Trace detail")
                || self.trace_workspace.error.is_some());
        if snapshot.is_none() && !opening {
            return false;
        }
        if let Some(snapshot) = &snapshot {
            if self.trace_workspace.trace_id != self.entity
                || self.trace_workspace.scope_id != self.scope_id
            {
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
        let idle = self.operations.is_empty() && self.can_edit_context();
        let mut back = false;
        let mut load_after = None;
        let mut page_request = None;
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(self.can_navigate(), egui::Button::new("Back to traces"))
                .clicked()
            {
                back = true;
            }
            if ui
                .add_enabled(idle, egui::Button::new("Refresh trace"))
                .clicked()
            {
                load_after = Some(self.trace_workspace.cursor);
            }
            if ui
                .add_enabled(self.can_edit_context(), egui::Button::new("Trace tools"))
                .on_hover_text("Event cursors, stored content pages, metrics and redacted export")
                .clicked()
            {
                self.shell.expanded_actions = true;
            }
            if snapshot
                .as_ref()
                .is_some_and(|snapshot| is_active(&snapshot["session"]))
                && ui
                    .add(egui::Button::new(if self.trace_workspace.follow {
                        "Pause live updates"
                    } else {
                        "Resume live updates"
                    }))
                    .clicked()
            {
                self.trace_workspace.follow = !self.trace_workspace.follow;
                if self.trace_workspace.follow && idle {
                    load_after = Some(self.trace_workspace.cursor);
                }
            }
        });
        if back {
            self.view_id = self.view_id.wrapping_add(1);
            self.clear_response();
            self.entity.clear();
            self.refresh(ctx);
            return true;
        }
        if let Some(error) = &self.trace_workspace.error {
            theme::card(ui).show(ui, |ui| {
                theme::badge(ui, "Updates paused", ui.visuals().error_fg_color);
                ui.label(error);
                ui.small("The last captured content is kept. Refresh the trace to try again.");
            });
        }
        let Some(snapshot) = snapshot else {
            if opening && self.trace_workspace.error.is_none() {
                theme::empty_state(
                    ui,
                    "Loading trace",
                    "Recorded input, output and events will appear here.",
                );
            }
            if let Some(after) = load_after {
                self.submit(
                    ctx,
                    "Trace detail".into(),
                    detail_request(&self.entity, after),
                );
            }
            return true;
        };
        let Some(projection) = trace::trace(&snapshot) else {
            return true;
        };
        let session = projection.session;
        ui.add_space(8.0);
        theme::card(ui).inner_margin(12).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(
                            session["action"]
                                .as_str()
                                .filter(|value| !value.is_empty())
                                .unwrap_or("Retained trace"),
                        )
                        .size(19.0)
                        .strong(),
                    )
                    .wrap(),
                );
                let state = session["state"].as_str().unwrap_or("State unavailable");
                theme::badge(ui, state, state_color(ui, state));
                if is_active(session) {
                    let live = self.trace_workspace.follow && ctx.input(|input| input.focused);
                    theme::badge(
                        ui,
                        if live { "Live · 1 s" } else { "Paused" },
                        if live {
                            theme::accent(ui)
                        } else {
                            theme::muted(ui)
                        },
                    );
                }
            });
            ui.horizontal_wrapped(|ui| {
                for (label, value) in [
                    (
                        "Model",
                        session["model"]
                            .as_str()
                            .filter(|value| !value.is_empty())
                            .unwrap_or("Not reported")
                            .to_owned(),
                    ),
                    ("Recorded duration", duration_label(session)),
                    ("Tokens", token_label(session)),
                    (
                        "Retained events",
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
            ui.horizontal_wrapped(|ui| {
                for tab in Tab::ALL {
                    if ui
                        .add(
                            egui::Button::new(tab.label())
                                .selected(self.trace_workspace.tab == tab),
                        )
                        .clicked()
                    {
                        self.trace_workspace.tab = tab;
                    }
                }
            });
        });
        ui.horizontal_wrapped(|ui| {
            ui.small(format!(
                "{} events loaded · {} on latest page · cursor {}",
                self.trace_workspace.events.len(),
                projection.events.len(),
                self.trace_workspace.cursor
            ));
            if ui
                .add_enabled(
                    idle && self.trace_workspace.cursor > 0,
                    egui::Button::new("First event page"),
                )
                .clicked()
            {
                self.trace_workspace.follow = false;
                load_after = Some(0);
            }
            let next_page =
                next_page_request(&self.entity, &snapshot, self.trace_workspace.backward_page);
            if ui
                .add_enabled(
                    idle && next_page.is_some(),
                    egui::Button::new(if self.trace_workspace.backward_page {
                        "Older event page"
                    } else {
                        "Next event page"
                    }),
                )
                .clicked()
            {
                page_request = next_page;
            }
            if matches!(
                self.trace_workspace.tab,
                Tab::Output | Tab::Thinking | Tab::Overview
            ) {
                ui.checkbox(&mut self.trace_workspace.follow_output, "Follow output");
            }
        });
        egui::ScrollArea::vertical().id_salt(("trace_workspace", &self.entity, self.trace_workspace.tab.label()))
            .auto_shrink([false, false]).show(ui, |ui| {
                if self.trace_workspace.dropped_events > 0 {
                    ui.colored_label(ui.visuals().warn_fg_color, format!("{} loaded events are outside the desktop buffer. Use First event page to read them again.", self.trace_workspace.dropped_events));
                }
                for (from, to) in &self.trace_workspace.gaps {
                    ui.colored_label(ui.visuals().warn_fg_color, format!("Retention gap · events {from}–{to} are unavailable."));
                }
                for (field, message) in [
                    ("page_truncated", "This event page reached its response limit. Load the next event page to continue."),
                    ("payload_truncated", "The server reports truncated stored content. The captured text below may be incomplete."),
                    ("cursor_reset", "The server reset the event cursor to retained history."),
                ] {
                    if snapshot[field] == true { ui.colored_label(ui.visuals().warn_fg_color, message); }
                }
                let output_empty = "No output has been captured yet. It will appear as the model produces it when detailed telemetry is enabled.";
                let thinking_empty = "No thinking content was captured. This model or request may not provide a separate thinking stream.";
                let follow = self.trace_workspace.follow_output;
                match self.trace_workspace.tab {
                    Tab::Overview => {
                        let effective = session.get("effective_payload").filter(|value| !value.is_null());
                        let input = session.get("request").filter(|value| !value.is_null())
                            .or(effective).or(projection.input);
                        if ui.available_width() >= 900.0 {
                            ui.columns(2, |columns| {
                                content_panel(&mut columns[0], "Input", input, "Input was not captured for this request.", false, 16);
                                content_panel(&mut columns[1], "Output", projection.output, output_empty, follow, 16);
                            });
                        } else {
                            content_panel(ui, "Input", input, "Input was not captured for this request.", false, 16);
                            content_panel(ui, "Output", projection.output, output_empty, follow, 16);
                        }
                        ui.add_space(6.0);
                        if projection.thinking.is_some() {
                            content_panel(ui, "Thinking", projection.thinking, thinking_empty, follow, 7);
                        }
                        if session["error"].as_str().is_some_and(|value| !value.is_empty()) {
                            content_panel(ui, "Recorded error", session.get("error"), "No error was captured.", false, 4);
                        }
                        ui.add_space(10.0);
                        theme::section_heading(ui, "Recent tools", "Recorded calls and results from the loaded event pages.");
                        let tools: Vec<_> = self.trace_workspace.events.iter().filter(|event| matches!(event_kind(event), "tool_call" | "tool_result")).rev().take(4).cloned().collect::<Vec<_>>().into_iter().rev().collect();
                        render_events(ui, &tools, true);
                    }
                    Tab::Output => content_panel(ui, "Output", projection.output, output_empty, follow, 24),
                    Tab::Thinking => content_panel(ui, "Thinking", projection.thinking, thinking_empty, follow, 24),
                    Tab::Tools => render_events(ui, &self.trace_workspace.events, true),
                    Tab::Input => {
                        let effective = session.get("effective_payload").filter(|value| !value.is_null());
                        // The latest event page may contain a tool's arguments.
                        // Keep the original request stable as those pages advance.
                        let input = session.get("request").filter(|value| !value.is_null())
                            .or(effective).or(projection.input);
                        content_panel(ui, "Input", input, "Input was not captured for this request.", false, 16);
                        ui.add_space(10.0);
                        if effective.is_some() && effective == input {
                            ui.small("The effective model payload matches the captured input above.");
                        } else {
                            content_panel(ui, "Effective payload", effective, "The effective model payload was not captured.", false, 12);
                        }
                    }
                    Tab::Events => render_events(ui, &self.trace_workspace.events, false),
                    Tab::Raw => {
                        content_panel(ui, "Recorded response", Some(&snapshot), "No response was recorded.", false, 30);
                        ui.small("This is the latest recorded response page. The Events tab also contains earlier pages retained in this window.");
                    }
                }
            });
        if let Some(after) = load_after {
            self.trace_cursor = after;
            self.trace_before = 0;
            self.submit(
                ctx,
                "Trace detail".into(),
                detail_request(&self.entity, after),
            );
        } else if let Some(payload) = page_request {
            self.trace_cursor = payload["args"]["after"].as_i64().unwrap_or(0);
            self.trace_before = payload["args"]["before"].as_i64().unwrap_or(0);
            self.submit(ctx, "Trace detail".into(), payload);
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
            "Copy Input",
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
