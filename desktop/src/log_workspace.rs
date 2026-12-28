//! Bounded operational log snapshots with explicit sources and cursor identity.
use super::*;

#[path = "i18n/log_workspace.rs"]
mod translations;

const MAX_PAGE_HISTORY: usize = 128;
const DETAIL_DISABLED: &str = "detailed_diagnostics_disabled";

fn requires_telemetry(error: &str) -> bool {
    error == DETAIL_DISABLED || error.starts_with("detailed_diagnostics_disabled:")
}

#[derive(Clone, Debug)]
struct Source {
    id: String,
    label: String,
    family: Option<String>,
    archived: bool,
    available: bool,
    size_bytes: Option<u64>,
    modified_at: Option<f64>,
    reason: Option<String>,
    recording_mode: Option<String>,
    file_recording_enabled: Option<bool>,
}

impl Source {
    fn description(&self, locale: crate::settings::Locale) -> String {
        let mut detail = vec![self.id.clone()];
        detail.push(
            if self.archived {
                translations::text(locale, "Retained archive")
            } else {
                translations::text(locale, "Current log")
            }
            .into(),
        );
        if let Some(family) = &self.family {
            detail.push(format!(
                "{}: {family}",
                translations::text(locale, "Source family")
            ));
        }
        if let Some(bytes) = self.size_bytes {
            detail.push(format!(
                "{}: {}",
                translations::text(locale, "Size at source refresh"),
                format_bytes(bytes)
            ));
        }
        if let Some(timestamp) = self.modified_at {
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .ok()
                .map(|duration| duration.as_secs_f64());
            let relative = records::relative_time("modified_at", &json!(timestamp), now);
            detail.push(format!(
                "{}: {} · Unix {timestamp}",
                translations::text(locale, "Modified"),
                relative
                    .as_deref()
                    .unwrap_or(translations::text(locale, "timestamp recorded"))
            ));
        }
        if let Some(reason) = &self.reason {
            detail.push(reason.clone());
        }
        if let Some(mode) = &self.recording_mode {
            detail.push(format!(
                "{}: {mode}",
                translations::text(locale, "Recording mode")
            ));
        }
        if let Some(enabled) = self.file_recording_enabled {
            detail.push(format!(
                "{}: {}",
                translations::text(locale, "Disk recording"),
                translations::text(locale, if enabled { "on" } else { "off" })
            ));
        }
        detail.join("\n")
    }
}

fn source_display_label(
    id: &str,
    source: Option<&Source>,
    catalog_loaded: bool,
    catalog_complete: bool,
    locale: crate::settings::Locale,
) -> String {
    let label = source.map_or(id, |source| source.label.as_str());
    let suffix = if !catalog_loaded {
        ""
    } else if let Some(source) = source.filter(|source| !source.available) {
        if source.reason.as_deref() == Some("Not created") {
            translations::text(locale, " · not recorded")
        } else {
            translations::text(locale, " · unavailable")
        }
    } else if source.is_none() && !id.is_empty() {
        if catalog_complete {
            translations::text(locale, " · unavailable")
        } else {
            translations::text(locale, " · not listed")
        }
    } else {
        ""
    };
    format!("{label}{suffix}")
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum Level {
    Debug,
    Info,
    Warning,
    Error,
    #[default]
    Other,
}

impl Level {
    const ALL: [Self; 5] = [
        Self::Error,
        Self::Warning,
        Self::Info,
        Self::Debug,
        Self::Other,
    ];

    fn parse(value: &str) -> Option<Self> {
        match value {
            "DEBUG" | "TRACE" => Some(Self::Debug),
            "INFO" => Some(Self::Info),
            "WARN" | "WARNING" => Some(Self::Warning),
            "ERROR" | "CRITICAL" | "FATAL" => Some(Self::Error),
            _ => None,
        }
    }

    fn label(self, locale: crate::settings::Locale) -> &'static str {
        translations::text(
            locale,
            match self {
                Self::Debug => "Debug",
                Self::Info => "Info",
                Self::Warning => "Warnings",
                Self::Error => "Errors",
                Self::Other => "Unclassified",
            },
        )
    }

    fn color(self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Error => ui.visuals().error_fg_color,
            Self::Warning => ui.visuals().warn_fg_color,
            Self::Info => theme::accent(ui),
            Self::Debug => theme::series_color(ui, 2),
            Self::Other => theme::muted(ui),
        }
    }
}

#[derive(Clone, Debug)]
struct Entry {
    first: usize,
    end: usize,
    level: Level,
    level_text: String,
    timestamp: Option<String>,
    component: Option<String>,
    message: String,
    traceback: bool,
    atomic: bool,
    metadata: Option<String>,
}

impl Entry {
    // Previews only. The original message remains the source for search, selection and copy.
    fn headline(&self, locale: crate::settings::Locale) -> std::borrow::Cow<'_, str> {
        use std::borrow::Cow::{Borrowed, Owned};
        let raw = self.message.as_str();
        if self.timestamp.is_none() || self.level == Level::Other || self.atomic {
            return Borrowed(raw);
        }
        let text = raw.strip_prefix("local_ai_hub ").unwrap_or(raw);
        let cz = locale == crate::settings::Locale::Czech;
        if let Some(rest) = text.strip_prefix("agent_state schema preflight path=") {
            let status = rest.rsplit_once(" status=").and_then(|(_, tail)| tail.split_whitespace().next());
            let title = if cz { "Kontrola databáze agentů" } else { "Agent database check" };
            return match status {
                Some("ok") => Owned(format!("{title} · OK")),
                Some(status) => Owned(format!("{title} · {status}")),
                None => Borrowed(title),
            };
        }
        if text.starts_with("RAG index fingerprint differs; continuing with per-workspace embedding-space checks and lexical fallback") {
            return Borrowed(if cz { "Index RAG se liší · kontrola pracovních prostorů a záložní textové hledání" }
                else { "RAG index mismatch · workspace checks and text search fallback" });
        }
        if text.starts_with("RAG search failed metadata=") {
            return Borrowed(if cz { "Vyhledávání RAG selhalo" } else { "RAG search failed" });
        }
        if text == "Hub shutdown cleanup remains unconfirmed" {
            return Borrowed(if cz { "Dokončení úklidu při vypínání Hubu není potvrzené" }
                else { "Hub shutdown cleanup unconfirmed" });
        }
        for (prefix, title) in [
            ("hub started version=", if cz { "Hub spuštěn" } else { "Hub started" }),
            ("hub stopping version=", if cz { "Hub se vypíná" } else { "Hub stopping" }),
        ] {
            if let Some(version) = text.strip_prefix(prefix).and_then(|tail| tail.split_whitespace().next()) {
                return Owned(format!("{title} · {version}"));
            }
        }
        Borrowed(text)
    }
}

#[derive(Clone)]
struct Page {
    source: String,
    before: Option<String>,
    generation: u64,
    lines: Vec<String>,
    entries: Vec<Entry>,
    next_cursor: Option<String>,
    available: bool,
    reason: Option<String>,
    recording_mode: Option<String>,
    file_recording_enabled: Option<bool>,
    truncated: bool,
    byte_limit_reached: bool,
    range_start: Option<u64>,
    range_end: Option<u64>,
    snapshot_end: Option<u64>,
}

#[derive(Clone)]
pub(super) struct Read {
    scope_id: u64,
    generation: u64,
    source: Option<String>,
    before: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Receipt {
    Sources,
    Page,
    Failed,
    Rejected,
}

pub(super) struct State {
    scope_id: Option<u64>,
    generation: u64,
    sources: Vec<Source>,
    sources_loaded: bool,
    sources_error: Option<String>,
    selected_source: String,
    error_context: Option<String>,
    before: Option<String>,
    history: Vec<Option<String>>,
    page: Option<Page>,
    severity: Option<Level>,
    wrap: bool,
    compact_entries: bool,
    selected_entry: Option<usize>,
    error: Option<String>,
    reset_required: bool,
    reads: BTreeMap<u64, Read>,
}

impl Default for State {
    fn default() -> Self {
        Self {
            scope_id: None,
            generation: 0,
            sources: Vec::new(),
            sources_loaded: false,
            sources_error: None,
            selected_source: "hub".into(),
            error_context: None,
            before: None,
            history: Vec::new(),
            page: None,
            severity: None,
            wrap: true,
            compact_entries: true,
            selected_entry: None,
            error: None,
            reset_required: false,
            reads: BTreeMap::new(),
        }
    }
}

impl State {
    pub(super) fn sources_request() -> Value {
        request("log_sources", json!({}))
    }

    pub(super) fn choosing_source(&self) -> bool {
        self.error_context.is_some() && self.selected_source.is_empty()
    }

    pub(super) fn sources_loaded(&self) -> bool {
        self.sources_loaded
    }

    pub(super) fn telemetry_required(&self) -> bool {
        [self.sources_error.as_deref(), self.error.as_deref()]
            .into_iter()
            .flatten()
            .any(requires_telemetry)
    }

    pub(super) fn tail_request(&self, lines: i64) -> Value {
        let mut args = json!({"lines": lines, "source": self.selected_source});
        if let Some(before) = &self.before {
            args["before"] = json!(before);
        }
        request("log_tail", args)
    }

    pub(super) fn leave(&mut self) {
        let reads = std::mem::take(&mut self.reads);
        *self = Self {
            generation: self.generation.wrapping_add(1),
            reads,
            ..Self::default()
        };
    }

    pub(super) fn record_request(&mut self, request_id: u64, scope_id: u64, payload: &Value) {
        let source = match payload["op"].as_str() {
            Some("log_sources") => None,
            Some("log_tail") => Some(
                payload["args"]["source"]
                    .as_str()
                    .unwrap_or("hub")
                    .to_owned(),
            ),
            _ => return,
        };
        if self.scope_id.is_some_and(|scope| scope != scope_id) {
            self.leave();
        }
        self.scope_id = Some(scope_id);
        self.reads.insert(
            request_id,
            Read {
                scope_id,
                generation: self.generation,
                source,
                before: payload["args"]["before"].as_str().map(str::to_owned),
            },
        );
    }

    pub(super) fn take_request(&mut self, request_id: u64) -> Option<Read> {
        self.reads.remove(&request_id)
    }

    fn pending(&self, scope_id: u64) -> bool {
        self.reads
            .values()
            .any(|read| read.scope_id == scope_id && read.generation == self.generation)
    }

    pub(super) fn can_follow(&self, scope_id: u64) -> bool {
        self.scope_id == Some(scope_id)
            && self.before.is_none()
            && self.error.is_none()
            && self.page.is_some()
            && !self.pending(scope_id)
    }

    /// Transport scope/view fencing runs first; this additionally fences the
    /// selected source, exact cursor, and a view that was left and reopened.
    pub(super) fn observe(
        &mut self,
        read: &Read,
        scope_id: u64,
        result: &Result<Value, String>,
    ) -> Receipt {
        if read.scope_id != scope_id
            || self.scope_id != Some(scope_id)
            || read.generation != self.generation
            || read
                .source
                .as_ref()
                .is_some_and(|source| source != &self.selected_source || read.before != self.before)
        {
            return Receipt::Rejected;
        }
        let value = match result {
            Ok(value) if value["success"] != false => value,
            Ok(value) => {
                let message = if value["error_code"] == DETAIL_DISABLED {
                    DETAIL_DISABLED
                } else {
                    value["error"]
                        .as_str()
                        .or_else(|| value["message"].as_str())
                        .unwrap_or("The log request could not be completed.")
                };
                self.fail(
                    read,
                    message,
                    value["reset_required"] == true || value["error_code"] == "log_cursor_stale",
                );
                return Receipt::Failed;
            }
            Err(error) => {
                self.fail(read, error, error.contains("log_cursor_stale"));
                return Receipt::Failed;
            }
        };
        if read.source.is_none() {
            let Some(sources) = value["sources"].as_array() else {
                self.fail(read, "The source list did not contain log sources.", false);
                return Receipt::Failed;
            };
            self.sources = sources
                .iter()
                .filter_map(|source| {
                    let id = source["id"].as_str()?;
                    Some(Source {
                        id: id.into(),
                        label: source["label"].as_str().unwrap_or(id).into(),
                        family: source["family"].as_str().map(str::to_owned),
                        archived: source["archived"].as_bool().unwrap_or(false),
                        available: source["available"].as_bool().unwrap_or(false),
                        size_bytes: source["size_bytes"].as_u64(),
                        modified_at: source["modified_at"].as_f64(),
                        reason: source["reason"].as_str().map(str::to_owned),
                        recording_mode: source["recording_mode"].as_str().map(str::to_owned),
                        file_recording_enabled: source["file_recording_enabled"].as_bool(),
                    })
                })
                .collect();
            self.sources_loaded = true;
            self.sources_error = value["sources_truncated"]
                .as_bool()
                .filter(|truncated| *truncated)
                .map(|_| {
                    "The source list reached its server limit. Some older archives are omitted."
                        .into()
                });
            return Receipt::Sources;
        }
        let Some(source) = value["source"].as_str() else {
            self.fail(
                read,
                "The response did not identify its log source. Refresh to load matching data.",
                false,
            );
            return Receipt::Rejected;
        };
        if read.source.as_deref() != Some(source)
            || !value
                .get("before")
                .is_some_and(|before| match read.before.as_deref() {
                    Some(expected) => before.as_str() == Some(expected),
                    None => before.is_null(),
                })
        {
            self.fail(read, "The response did not match the selected source and page. Refresh to load matching data.", false);
            return Receipt::Rejected;
        }
        let Some(lines) = value["lines"].as_array().and_then(|lines| {
            lines
                .iter()
                .map(|line| line.as_str().map(str::to_owned))
                .collect::<Option<Vec<_>>>()
        }) else {
            self.fail(
                read,
                "The response did not contain a readable log page.",
                false,
            );
            return Receipt::Failed;
        };
        let next_cursor = (value["has_more"] == true)
            .then(|| value["next_cursor"].as_str().map(str::to_owned))
            .flatten()
            .filter(|cursor| !cursor.is_empty());
        self.page = Some(Page {
            source: source.into(),
            before: read.before.clone(),
            generation: read.generation,
            entries: entries(&lines),
            lines,
            next_cursor,
            available: value["available"].as_bool().unwrap_or(true),
            reason: value["reason"].as_str().map(str::to_owned),
            recording_mode: value["recording_mode"].as_str().map(str::to_owned),
            file_recording_enabled: value["file_recording_enabled"].as_bool(),
            truncated: value["truncated"].as_bool().unwrap_or(false),
            byte_limit_reached: value["byte_limit_reached"].as_bool().unwrap_or(false),
            range_start: value["range_start"].as_u64(),
            range_end: value["range_end"].as_u64(),
            snapshot_end: value["snapshot_end"].as_u64(),
        });
        self.selected_entry = None;
        self.error = None;
        self.reset_required = false;
        Receipt::Page
    }

    fn fail(&mut self, read: &Read, message: &str, reset_required: bool) {
        if requires_telemetry(message) {
            self.generation = self.generation.wrapping_add(1);
            self.page = None;
            self.selected_entry = None;
            self.sources.clear();
            self.sources_loaded = false;
        }
        if read.source.is_none() {
            self.sources_error = Some(message.into());
        } else {
            self.error = Some(message.into());
            self.reset_required = reset_required;
        }
    }

    fn select_source(&mut self, source: String) {
        self.selected_source = source;
        self.before = None;
        self.history.clear();
        self.page = None;
        self.selected_entry = None;
        self.error = None;
        self.reset_required = false;
    }

    fn latest(&mut self) {
        self.generation = self.generation.wrapping_add(1);
        self.before = None;
        self.history.clear();
        self.error = None;
        self.reset_required = false;
    }

    fn older(&mut self) -> bool {
        let Some(cursor) = self.page.as_ref().and_then(|page| page.next_cursor.clone()) else {
            return false;
        };
        if self.before.as_ref() == Some(&cursor) {
            return false;
        }
        self.history.push(self.before.clone());
        if self.history.len() > MAX_PAGE_HISTORY {
            self.history.remove(0);
        }
        self.before = Some(cursor);
        self.error = None;
        true
    }

    fn newer(&mut self) -> bool {
        let Some(cursor) = self.history.pop() else {
            return false;
        };
        self.before = cursor;
        self.error = None;
        self.reset_required = false;
        true
    }

    fn source_label(&self, locale: crate::settings::Locale) -> String {
        source_display_label(
            &self.selected_source,
            self.sources.iter().find(|source| source.id == self.selected_source),
            self.sources_loaded,
            self.sources_loaded && self.sources_error.is_none(),
            locale,
        )
    }
}

/// A timestamp is recognized only in the formats actually emitted by the Hub
/// logger and supervisor. No severity is guessed from message wording.
fn timestamp_end(line: &str) -> Option<usize> {
    let bytes = line.as_bytes();
    if bytes.len() < 20 {
        return None;
    }
    for (index, byte) in bytes.iter().take(19).enumerate() {
        let expected = match index {
            4 | 7 => Some(b'-'),
            10 => Some(b' '),
            13 | 16 => Some(b':'),
            _ => None,
        };
        if expected.map_or(!byte.is_ascii_digit(), |expected| *byte != expected) {
            return None;
        }
    }
    let part = |start: usize, end: usize| line[start..end].parse::<u32>().ok();
    if !(1..=12).contains(&part(5, 7)?)
        || !(1..=31).contains(&part(8, 10)?)
        || part(11, 13)? > 23
        || part(14, 16)? > 59
        || part(17, 19)? > 60
    {
        return None;
    }
    if bytes.get(19) == Some(&b',') {
        (bytes.len() > 23 && bytes[20..23].iter().all(u8::is_ascii_digit) && bytes[23] == b' ')
            .then_some(23)
    } else {
        (bytes[19] == b' ').then_some(19)
    }
}

fn header(line: &str, first: usize) -> Option<Entry> {
    let end = timestamp_end(line);
    let remainder = end.map_or(line, |end| line[end + 1..].trim_start());
    let (token, rest) = remainder
        .split_once(char::is_whitespace)
        .unwrap_or((remainder, ""));
    let colon = token.ends_with(':');
    let level = Level::parse(token.trim_end_matches(':'));
    if end.is_none() && (!colon || level.is_none()) {
        return None;
    }
    let mut component = None;
    let mut message = remainder.to_owned();
    if level.is_some() {
        message = rest.trim_start().to_owned();
        if end.is_some() && !colon {
            if let Some((candidate, body)) = message.split_once(char::is_whitespace) {
                if candidate.contains('.')
                    && candidate
                        .bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte))
                {
                    component = Some(candidate.to_owned());
                    message = body.trim_start().to_owned();
                }
            }
        }
    }
    Some(Entry {
        first,
        end: first + 1,
        level: level.unwrap_or_default(),
        level_text: level
            .map(|_| token.trim_end_matches(':').to_owned())
            .unwrap_or_else(|| "LOG".into()),
        timestamp: end.map(|end| line[..end].to_owned()),
        component,
        message,
        traceback: false,
        atomic: false,
        metadata: None,
    })
}

/// AgentTelemetryRecorder emits UTC ISO timestamps. Recognize this exact
/// calendar form rather than slicing arbitrary JSON strings as timestamps.
fn valid_agent_timestamp(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.len() != 20 {
        return false;
    }
    for (index, byte) in bytes.iter().enumerate() {
        let expected = match index {
            4 | 7 => Some(b'-'),
            10 => Some(b'T'),
            13 | 16 => Some(b':'),
            19 => Some(b'Z'),
            _ => None,
        };
        if expected.map_or(!byte.is_ascii_digit(), |expected| *byte != expected) {
            return false;
        }
    }
    let number = |start: usize, end: usize| value[start..end].parse::<u32>().unwrap_or(u32::MAX);
    let (year, month, day) = (number(0, 4), number(5, 7), number(8, 10));
    let leap = year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400));
    let days = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => return false,
    };
    year > 0
        && (1..=days).contains(&day)
        && number(11, 13) <= 23
        && number(14, 16) <= 59
        && number(17, 19) <= 60
}

fn agent_event(value: &Value, first: usize) -> Option<Entry> {
    let fields = value.as_object()?;
    let timestamp = fields.get("time_iso")?.as_str()?;
    if !valid_agent_timestamp(timestamp) {
        return None;
    }
    let epoch = fields.get("timestamp")?.as_f64()?;
    let agent = fields.get("agent")?.as_str()?;
    let tool = fields.get("tool")?.as_str()?;
    let action = fields.get("action")?.as_str()?;
    let profile = fields.get("profile")?.as_str()?;
    let outcome = fields.get("outcome")?.as_str()?;
    let duration = fields.get("duration_ms")?.as_f64()?;
    let tokens = fields.get("tokens_est")?.as_u64()?;
    let saved = fields.get("tokens_saved_est")?.as_u64()?;
    if !epoch.is_finite()
        || !duration.is_finite()
        || duration < 0.0
        || agent.is_empty()
        || tool.is_empty()
    {
        return None;
    }
    let declared: Vec<_> = ["level", "severity"]
        .into_iter()
        .filter_map(|field| fields.get(field).and_then(Value::as_str))
        .filter_map(|label| Level::parse(&label.to_ascii_uppercase()).map(|level| (level, label)))
        .collect();
    let classification = declared
        .first()
        .filter(|(level, _)| declared.iter().all(|(other, _)| other == level));
    let mut message = format!(
        "action: {action} · outcome: {outcome} · {} ms · {tokens} estimated tokens · {saved} estimated tokens saved · profile: {profile}",
        fields["duration_ms"],
    );
    if let Some(details) = fields.get("details") {
        if let Some(object) = details.as_object() {
            if object.is_empty() {
                message.push_str("\nDetails: {}");
            } else {
                for (key, value) in object {
                    message.push_str(&format!(
                        "\n{key}: {}",
                        value
                            .as_str()
                            .map(str::to_owned)
                            .unwrap_or_else(|| value.to_string())
                    ));
                }
            }
        } else {
            message.push_str(&format!("\nDetails: {details}"));
        }
    }
    const DISPLAYED: [&str; 11] = [
        "timestamp",
        "time_iso",
        "agent",
        "tool",
        "action",
        "profile",
        "outcome",
        "duration_ms",
        "tokens_est",
        "tokens_saved_est",
        "details",
    ];
    for (key, value) in fields {
        if !DISPLAYED.contains(&key.as_str()) {
            message.push_str(&format!("\n{key}: {value}"));
        }
    }
    Some(Entry {
        first,
        end: first + 1,
        level: classification.map_or(Level::Other, |(level, _)| *level),
        level_text: classification
            .map_or_else(|| "EVENT".into(), |(_, label)| label.to_ascii_uppercase()),
        timestamp: Some(timestamp.into()),
        component: Some(format!("{agent} / {tool}")),
        message,
        traceback: false,
        atomic: true,
        metadata: Some(format!(
            "Recorded timestamp: {}\nOutcome is reported separately from severity. Copy entry preserves the original JSON line.",
            fields["timestamp"]
        )),
    })
}

fn json_entry(line: &str, first: usize) -> Option<Entry> {
    match serde_json::from_str::<Value>(line) {
        Ok(value) => {
            if let Some(entry) = agent_event(&value, first) {
                return Some(entry);
            }
        }
        Err(_) if !line.trim_start().starts_with(['{', '[']) => return None,
        Err(_) => {}
    }
    // Unknown JSON and incomplete/malformed JSON rows stay literal and cannot
    // absorb adjacent events, even when they follow an exception traceback.
    Some(Entry {
        first,
        end: first + 1,
        level: Level::Other,
        level_text: "LOG".into(),
        timestamp: None,
        component: None,
        message: line.into(),
        traceback: false,
        atomic: true,
        metadata: None,
    })
}

fn entries(lines: &[String]) -> Vec<Entry> {
    let mut result: Vec<Entry> = Vec::new();
    for (index, line) in lines.iter().enumerate() {
        if let Some(entry) = json_entry(line, index).or_else(|| header(line, index)) {
            result.push(entry);
            continue;
        }
        let traceback = line.starts_with("Traceback (most recent call last):")
            || line.starts_with("Exception Group Traceback (most recent call last):");
        if let Some(previous) = result.last_mut() {
            if !previous.atomic
                && (previous.traceback
                    || traceback
                    || line.is_empty()
                    || line.starts_with(char::is_whitespace)
                    || previous.timestamp.is_none() && previous.level == Level::Other)
            {
                previous.end = index + 1;
                previous.traceback |= traceback;
                previous.message.push('\n');
                previous.message.push_str(line);
                continue;
            }
        }
        result.push(Entry {
            first: index,
            end: index + 1,
            level: Level::Other,
            level_text: "LOG".into(),
            timestamp: None,
            component: None,
            message: line.clone(),
            traceback,
            atomic: false,
            metadata: None,
        });
    }
    result
}

fn visible_entries(page: &Page, filter: &str, level: Option<Level>) -> Vec<usize> {
    let needle = filter.trim().to_lowercase();
    page.entries
        .iter()
        .enumerate()
        .filter(|(_, entry)| {
            level.is_none_or(|level| entry.level == level)
                && (needle.is_empty()
                    || page.lines[entry.first..entry.end]
                        .iter()
                        .any(|line| line.to_lowercase().contains(&needle)))
        })
        .map(|(index, _)| index)
        .collect()
}

fn visible_text(page: &Page, visible: &[usize]) -> String {
    visible
        .iter()
        .flat_map(|index| {
            let entry = &page.entries[*index];
            page.lines[entry.first..entry.end]
                .iter()
                .map(String::as_str)
        })
        .collect::<Vec<_>>()
        .join("\n")
}

fn export_log_page(page: &Page, visible: &[usize], path: &std::path::Path) -> std::io::Result<()> {
    use std::io::Write;
    let entries: Vec<_> = visible.iter().map(|&index| {
        let entry = &page.entries[index];
        let raw = Value::String(page.lines[entry.first..entry.end].join("\n"));
        json!({
            "first_line": entry.first + 1,
            "last_line": entry.end,
            "content": crate::inspector::sanitized_record(&raw),
        })
    }).collect();
    let document = json!({
        "source": page.source,
        "page": {
            "range_start": page.range_start, "range_end": page.range_end,
            "snapshot_end": page.snapshot_end, "line_count": page.lines.len(),
            "truncated": page.truncated, "byte_limit_reached": page.byte_limit_reached,
        },
        "visible_entries": entries.len(),
        "entries": entries,
    });
    let bytes = serde_json::to_vec_pretty(&document).map_err(std::io::Error::other)?;
    let mut file = std::fs::OpenOptions::new().write(true).create_new(true).open(path)?;
    file.write_all(&bytes)?;
    file.sync_all()
}

fn format_bytes(bytes: u64) -> String {
    if bytes < 1024 {
        format!("{bytes} B")
    } else if bytes < 1024 * 1024 {
        format!("{:.1} KiB", bytes as f64 / 1024.0)
    } else {
        format!("{:.1} MiB", bytes as f64 / (1024.0 * 1024.0))
    }
}

impl Desktop {
    pub(super) fn open_error_logs(&mut self, ctx: &egui::Context, context: String) {
        let Some((page, view)) = view_destination("Service health") else { return };
        if !self.navigate(page, view) {
            return;
        }
        self.logs.leave();
        self.logs.error_context = Some(context);
        self.logs.selected_source.clear();
        self.auto_log = false;
        self.raw_view = false;
        self.filter.clear();
        self.refresh(ctx);
    }

    fn error_log_picker(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, editable: bool) {
        ui.label(translations::text(self.locale, "This error does not identify a log file. Choose a source to inspect."));
        if self.logs.telemetry_required() {
            ui.label(translations::text(self.locale, "Enable Detailed telemetry to read these logs. It can retain request content."));
            if ui.add_enabled(self.can_navigate(), egui::Button::new(
                translations::text(self.locale, "Open telemetry settings"),
            )).clicked() {
                self.open_telemetry_settings(ctx);
            }
            return;
        }
        if let Some(reason) = &self.logs.sources_error {
            ui.colored_label(ui.visuals().warn_fg_color, reason);
        }
        if self.logs.pending(self.scope_id) {
            ui.spinner();
            return;
        }
        if self.logs.sources_loaded && self.logs.sources.is_empty() {
            ui.label(translations::text(self.locale, "No log sources reported"));
        }
        let mut selection = None;
        egui::ScrollArea::vertical().id_salt(("error_logs", self.scope_id)).show(ui, |ui| {
            for source in &self.logs.sources {
                ui.horizontal_wrapped(|ui| {
                    let title = source_display_label(
                        &source.id,
                        Some(source),
                        self.logs.sources_loaded,
                        self.logs.sources_loaded && self.logs.sources_error.is_none(),
                        self.locale,
                    );
                    if ui.add_enabled(editable && source.available, egui::Button::new(title).wrap()).clicked() {
                        selection = Some(source.id.clone());
                    }
                    ui.small(source.description(self.locale));
                });
            }
        });
        if let Some(source) = selection {
            self.logs.select_source(source);
            self.refresh(ctx);
        }
    }

    pub(super) fn open_request_logs(&mut self, ctx: &egui::Context, request_id: &str) {
        let (page, view) = view_destination("Service health").expect("Service logs view");
        if self.navigate(page, view) {
            self.filter = request_id.to_owned();
            self.read_after_navigation(ctx);
        }
    }

    pub(super) fn log_workspace(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.scope(|ui| {
            ui.spacing_mut().item_spacing = egui::vec2(6.0, 4.0);
            ui.spacing_mut().interact_size.y = 28.0;
            ui.spacing_mut().button_padding = egui::vec2(7.0, 3.0);
            self.log_workspace_content(ui, ctx);
        });
    }

    fn log_workspace_content(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let pending = self.logs.pending(self.scope_id);
        let editable = self.can_edit_context() && !pending;
        if let Some(context) = self.logs.error_context.as_deref() {
            let back = ui.horizontal_wrapped(|ui| {
                let back = ui.add_enabled(self.can_navigate(), egui::Button::new(
                    translations::text(self.locale, "Back to errors"),
                )).clicked();
                ui.add(egui::Label::new(context).wrap());
                back
            }).inner;
            if back {
                self.open_history(ctx, crate::history::Direction::Back);
                return;
            }
            if self.logs.choosing_source() {
                self.error_log_picker(ui, ctx, editable);
                return;
            }
        }
        let mut refresh = false;
        let mut refresh_sources = false;
        let mut selected = self.logs.selected_source.clone();
        theme::card(ui).inner_margin(8).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.horizontal(|ui| {
                    let source_name = translations::text(self.locale, "Source");
                    let source_label = ui.add(egui::Label::new(egui::RichText::new(source_name).strong()));
                    source_label.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), source_name)
                    });
                    let selected_label = if selected.is_empty() {
                        translations::text(self.locale, "Choose a source").to_owned()
                    } else {
                        self.logs.source_label(self.locale)
                    };
                    let selected_width = ui.fonts_mut(|fonts| {
                        fonts.layout_no_wrap(
                            selected_label.clone(),
                            ui.style().text_styles[&egui::TextStyle::Button].clone(),
                            ui.visuals().text_color(),
                        ).size().x
                    });
                    let source_width = (selected_width + 48.0).clamp(72.0, 180.0);
                    ui.add_enabled_ui(editable, |ui| {
                        egui::ComboBox::from_id_salt(("log_source", self.scope_id))
                            .selected_text(selected_label.clone())
                            .width(source_width)
                            .show_ui(ui, |ui| {
                                if self.logs.sources.is_empty() {
                                    ui.selectable_value(&mut selected, "hub".into(), "Hub");
                                }
                                for source in &self.logs.sources {
                                    ui.selectable_value(
                                        &mut selected,
                                        source.id.clone(),
                                        source_display_label(
                                            &source.id,
                                            Some(source),
                                            self.logs.sources_loaded,
                                            self.logs.sources_loaded && self.logs.sources_error.is_none(),
                                            self.locale,
                                        ),
                                    ).on_hover_text(source.description(self.locale));
                                }
                            }).response.labelled_by(source_label.id).on_hover_text(selected_label);
                    });
                    refresh_sources = ui
                        .add_enabled(editable, egui::Button::new(translations::text(self.locale, "Refresh sources")).frame(false))
                        .on_hover_text(translations::text(self.locale, "Discover available current logs and retained archives."))
                        .clicked();
                });
                let following = self.auto_log;
                if ui
                    .add_enabled(editable, egui::Checkbox::new(&mut self.auto_log, translations::text(self.locale, "Follow")))
                    .on_hover_text(translations::text(self.locale, "Refresh the latest bounded snapshot every 5 seconds while this view is focused. This is not a continuous stream."))
                    .changed()
                    && !following
                {
                    self.logs.latest();
                    refresh = true;
                }
                ui.horizontal(|ui| {
                    if ui.add_enabled(editable, egui::Button::new(translations::text(self.locale, "Latest"))).on_hover_text(translations::text(self.locale, "Read a fresh tail and leave older-page history.")).clicked() {
                        self.logs.latest();
                        refresh = true;
                    }
                    if ui.add_enabled(editable && !self.logs.reset_required && !self.logs.history.is_empty(), egui::Button::new(translations::text(self.locale, "Newer"))).clicked() {
                        self.auto_log = false;
                        refresh |= self.logs.newer();
                    }
                    let older = self.logs.page.as_ref().is_some_and(|page| page.next_cursor.is_some());
                    if ui.add_enabled(editable && older && !self.logs.reset_required, egui::Button::new(translations::text(self.locale, "Older"))).on_hover_text(translations::text(self.locale, "Read the previous page within the same file snapshot.")).clicked() {
                        self.auto_log = false;
                        refresh |= self.logs.older();
                    }
                });
            });
            ui.horizontal(|ui| {
                let label = ui.label(translations::text(self.locale, "Search"));
                let reset_label = translations::text(self.locale, "Reset filters");
                let reset_text_width = ui.fonts_mut(|fonts| {
                    fonts
                        .layout_no_wrap(
                            reset_label.to_owned(),
                            ui.style().text_styles[&egui::TextStyle::Button].clone(),
                            ui.visuals().text_color(),
                        )
                        .size()
                        .x
                });
                let reset_width = (reset_text_width + ui.spacing().button_padding.x * 2.0)
                    .max(ui.spacing().interact_size.x)
                    + 4.0;
                let text_edit_padding = ui.spacing().button_padding.x * 2.0;
                let field_width = (ui.available_width()
                    - reset_width
                    - ui.spacing().item_spacing.x
                    - text_edit_padding
                    - 8.0)
                    .max(80.0);
                let response = ui.add(
                    egui::TextEdit::singleline(&mut self.filter)
                        .id(egui::Id::unique("log_search"))
                        .hint_text(translations::text(self.locale, "Search this page…"))
                        .desired_width(field_width),
                ).labelled_by(label.id);
                if self.can_edit_context()
                    && ctx.input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, egui::Key::F))
                {
                    response.request_focus();
                }
                let filters_active = !self.filter.is_empty() || self.logs.severity.is_some();
                if ui.add_enabled(
                    filters_active,
                    egui::Button::new(reset_label)
                        .frame(false)
                        .min_size(egui::vec2(reset_width, ui.spacing().interact_size.y)),
                ).clicked() {
                    self.filter.clear();
                    self.logs.severity = None;
                    response.request_focus();
                }
            });
            if let Some(page) = self.logs.page.as_ref().filter(|page| page.available) {
                let parts = Level::ALL.map(|level| {
                    let count = page.entries.iter().filter(|entry| entry.level == level).count();
                    (level.label(self.locale), count as u64, level.color(ui))
                });
                theme::distribution_track(ui, &parts);
                ui.horizontal_wrapped(|ui| {
                    ui.spacing_mut().interact_size.y = 24.0;
                    ui.spacing_mut().button_padding = egui::vec2(6.0, 2.0);
                    let total = page.entries.len();
                    if ui.selectable_label(self.logs.severity.is_none(), format!("{} {total}", translations::text(self.locale, "All"))).clicked() {
                        self.logs.severity = None;
                    }
                    for (level, (label, count, color)) in Level::ALL.into_iter().zip(parts) {
                        if ui.selectable_label(
                            self.logs.severity == Some(level),
                            egui::RichText::new(format!("{label} {count}")).color(color),
                        ).on_hover_text(translations::text(self.locale, "Filter recognized entries in this loaded page. Continuation lines stay with their entry.")).clicked() {
                            self.logs.severity = Some(level);
                        }
                    }
                });
            }
            let previous_lines = self.log_lines;
            egui::CollapsingHeader::new(translations::text(self.locale, "Display options"))
                .id_salt(("log_display_options", self.scope_id))
                .default_open(false)
                .show(ui, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        let page_size_label = ui.label(translations::text(self.locale, "Page size"));
                        ui.add_enabled_ui(editable, |ui| {
                            egui::ComboBox::from_id_salt(("log_page_size", self.scope_id))
                                .selected_text(format!(
                                    "{} {}",
                                    self.log_lines,
                                    translations::text(self.locale, "lines")
                                ))
                                .width(85.0)
                                .show_ui(ui, |ui| {
                                    for lines in [100, 250, 500] {
                                        ui.selectable_value(
                                            &mut self.log_lines,
                                            lines,
                                            format!("{lines} {}", translations::text(self.locale, "lines")),
                                        );
                                    }
                                }).response.labelled_by(page_size_label.id);
                            ui.checkbox(&mut self.logs.wrap, translations::text(self.locale, "Wrap"));
                            ui.checkbox(&mut self.logs.compact_entries, match self.locale {
                                crate::settings::Locale::English => "One-line previews",
                                crate::settings::Locale::Czech => "Jednořádkové náhledy",
                            });
                        });
                    });
                });
            if previous_lines != self.log_lines {
                self.logs.latest();
                self.auto_log = false;
                refresh = true;
            }
        });
        if selected != self.logs.selected_source {
            self.logs.select_source(selected);
            self.auto_log = false;
            refresh = true;
        }
        if refresh_sources {
            self.submit(ctx, "Log sources".into(), State::sources_request());
        }
        if refresh {
            self.last_log = Instant::now();
            self.submit(
                ctx,
                "Service health".into(),
                self.logs.tail_request(self.log_lines),
            );
        }
        if self.logs.telemetry_required() {
            let open_settings = theme::card(ui)
                .inner_margin(10)
                .show(ui, |ui| {
                    theme::section_heading(
                    ui,
                    translations::text(self.locale, "Detailed telemetry is off"),
                    translations::text(self.locale, "Enable Detailed telemetry to read these logs. It can retain request content."),
                );
                    ui.add_enabled(
                        self.can_navigate(),
                        egui::Button::new(translations::text(self.locale, "Open telemetry settings")),
                    )
                    .clicked()
                })
                .inner;
            if open_settings {
                self.open_telemetry_settings(ctx);
            }
            return;
        }
        if let Some(error) = self.logs.sources_error.as_deref()
            .filter(|message| Some(*message) != self.logs.error.as_deref())
        {
            ui.add(
                egui::Label::new(
                    egui::RichText::new(error)
                        .small()
                        .color(ui.visuals().warn_fg_color),
                )
                .wrap(),
            );
        }
        if let Some(error) = self.logs.error.as_deref() {
            ui.add_space(5.0);
            theme::card(ui).inner_margin(10).show(ui, |ui| {
                ui.label(
                    egui::RichText::new(if self.logs.reset_required {
                        translations::text(
                            self.locale,
                            "Log changed on disk · load Latest to continue",
                        )
                    } else if self.logs.page.is_some() {
                        translations::text(
                            self.locale,
                            "Log read failed · the last successful page is preserved",
                        )
                    } else {
                        translations::text(self.locale, "Could not read the selected log")
                    })
                    .strong()
                    .color(ui.visuals().warn_fg_color),
                );
                let offline = self.service == Some(false);
                // The localized offline notice already explains the common transport error.
                if !offline || error.trim().trim_end_matches('.') != "Hub is not reachable" {
                    ui.add(egui::Label::new(error).wrap().selectable(true));
                }
                if offline && self.logs.page.is_none() {
                    ui.small(translations::text(self.locale, "Hub is disconnected. No log snapshot is available."));
                }
            });
        }
        ui.add_space(2.0);
        let Some(page) = &self.logs.page else {
            if self.logs.error.is_some() && !pending {
                return;
            }
            theme::card(ui).show(ui, |ui| {
                if pending {
                    ui.spinner();
                    ui.label(translations::text(self.locale, "Reading the selected log…"));
                } else {
                    theme::section_heading(
                        ui,
                        translations::text(self.locale, "No log page loaded"),
                        translations::text(self.locale, if self.service == Some(false) {
                            "Hub is disconnected. No log snapshot is available. Reconnect and select Latest to read logs."
                        } else {
                            "Choose a source and select Latest. Use Older to browse retained entries."
                        }),
                    );
                }
            });
            return;
        };
        let visible = visible_entries(page, &self.filter, self.logs.severity);
        let visible_lines: usize = visible
            .iter()
            .map(|index| {
                let entry = &page.entries[*index];
                entry.end - entry.first
            })
            .sum();
        let is_filtering = !self.filter.trim().is_empty() || self.logs.severity.is_some();
        if page.available {
            ui.horizontal_wrapped(|ui| {
                ui.spacing_mut().interact_size.y = 24.0;
                let selected = self.logs.selected_entry.filter(|index| visible.contains(index));
                let show_copy_entry = selected.is_some() || ui.available_width() >= 680.0;
                let entries_label = translations::text(self.locale, "entries");
                let lines_label = translations::text(self.locale, "lines");
                let mut count = format!("{} {entries_label} · {visible_lines} {lines_label}", visible.len());
                if is_filtering {
                    let of_label = translations::text(self.locale, "of");
                    count.push_str(&format!(" {of_label} {}", page.lines.len()));
                }
                ui.label(egui::RichText::new(count).strong().size(12.0));
                let guidance = translations::text(self.locale, "Filters apply to this page. Follow refreshes a bounded snapshot every 5 seconds and can skip bursts between reads.");
                let context = match (page.range_start, page.range_end, page.snapshot_end) {
                    (Some(start), Some(end), Some(snapshot)) => format!("{} · bytes {start}–{end} of {snapshot}\n{guidance}", page.source),
                    _ => guidance.into(),
                };
                let snapshot = if self.logs.error.is_some() {
                    "Last successful snapshot"
                } else if self.auto_log && self.logs.can_follow(self.scope_id) {
                    "Following · 5s"
                } else if page.before.is_some() {
                    "Older snapshot"
                } else {
                    "Latest snapshot"
                };
                ui.label(egui::RichText::new(translations::text(self.locale, snapshot)).size(11.0).color(theme::muted(ui))).on_hover_text(context);
                if self.service == Some(false) {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(self.locale, "Hub is disconnected. This is the last available log snapshot."),
                    );
                }
                if pending {
                    ui.spinner();
                    ui.small(translations::text(self.locale, "Reading…")).on_hover_text(translations::text(self.locale, "The previous successful page remains visible while reading."));
                }
                if ui.add_enabled(
                    !pending && !visible.is_empty(),
                    egui::Button::new(translations::text(self.locale, "Export visible…")),
                ).on_hover_text(translations::text(self.locale,
                    "Save the visible entries from this page as JSON. Recognized credentials are masked. Review before sharing."
                )).clicked() {
                    let title = format!("{} · {} · {} {}",
                        translations::text(self.locale, "Export visible…"),
                        page.source, visible.len(), entries_label);
                    let destination = rfd::FileDialog::new()
                        .set_title(title)
                        .set_file_name("hub-log.json")
                        .add_filter("JSON", &["json"])
                        .save_file();
                    self.status = match destination {
                        None => translations::text(self.locale, "Log export cancelled").into(),
                        Some(path) => match export_log_page(page, &visible, &path) {
                            Ok(()) => format!("{} · {} {entries_label} · {}",
                                translations::text(self.locale, "Log saved"), visible.len(), path.display()),
                            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => format!("{} · {}",
                                translations::text(self.locale, "File exists. Choose a new name."), path.display()),
                            Err(e) => format!("{} · {} · {e}",
                                translations::text(self.locale, "Export failed. The file may be incomplete."), path.display()),
                        },
                    };
                }
                if ui.add_enabled(!visible.is_empty(), egui::Button::new(translations::text(self.locale, "Copy visible")).frame(false)).on_hover_text(translations::text(self.locale, "Copy complete original lines for every visible entry, including multiline continuations.")).clicked() {
                    ctx.copy_text(visible_text(page, &visible));
                }
                if show_copy_entry {
                    if ui.add_enabled(selected.is_some(), egui::Button::new(translations::text(self.locale, "Copy entry")).frame(false)).clicked() {
                        if let Some(index) = selected {
                            ctx.copy_text(visible_text(page, &[index]));
                        }
                    }
                }
            });
            ui.small(translations::text(self.locale,
                "Export includes displayed entries. Recognized credentials will be masked."
            ));
        }
        if page.source == "agent_telemetry" {
            let source = self
                .logs
                .sources
                .iter()
                .find(|source| source.id == page.source);
            let enabled = page
                .file_recording_enabled
                .or_else(|| source.and_then(|source| source.file_recording_enabled));
            let mode = page
                .recording_mode
                .as_deref()
                .or_else(|| source.and_then(|source| source.recording_mode.as_deref()));
            if let Some(enabled) = enabled {
                let state = if enabled {
                    translations::text(self.locale, "Disk recording on")
                } else if page.available && !page.lines.is_empty() {
                    translations::text(self.locale, "Retained events · disk recording off")
                } else {
                    translations::text(self.locale, "Disk recording off")
                };
                let mode = mode.map(|mode| format!(" ({mode})")).unwrap_or_default();
                ui.label(
                    egui::RichText::new(format!("{state}{mode}"))
                        .size(11.0)
                        .color(if enabled {
                            theme::muted(ui)
                        } else {
                            ui.visuals().warn_fg_color
                        }),
                );
            } else if let Some(mode) = mode {
                ui.label(
                    egui::RichText::new(format!(
                        "{}: {mode}",
                        translations::text(self.locale, "Recording mode")
                    ))
                    .size(11.0)
                    .color(theme::muted(ui)),
                );
            }
        }
        if page.truncated || page.byte_limit_reached {
            ui.add(egui::Label::new(egui::RichText::new(if page.truncated {
                translations::text(self.locale, "A line was clipped at the server byte limit. This page does not contain its complete text.")
            } else {
                translations::text(self.locale, "The server byte limit was reached before the selected line count. Use Older for earlier content.")
            }).small().color(ui.visuals().warn_fg_color)).wrap());
        }
        let reader_height = ui.available_height().max(60.0);
        let wrap = self.logs.wrap;
        // Search hits, errors and selected records always expose the complete message.
        let compact = self.logs.compact_entries && wrap && self.filter.trim().is_empty();
        let selected = &mut self.logs.selected_entry;
        egui::Frame::new()
            .fill(ui.visuals().extreme_bg_color)
            .stroke(ui.visuals().window_stroke)
            .corner_radius(10)
            .inner_margin(4)
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                if !page.available {
                    if page.source == "agent_telemetry" {
                        theme::section_heading(ui, translations::text(self.locale, "No agent event log is available"), page.reason.as_deref().unwrap_or(translations::text(self.locale, "The configured recorder has no readable event file. Its reported recording mode is shown above when available.")));
                    } else if page.reason.as_deref() == Some("Not created") {
                        theme::section_heading(ui, translations::text(self.locale, "This source has not recorded a log yet"), translations::text(self.locale, "The source is known to the Hub. Its file will appear when the related service produces output. Refresh Latest after that service runs."));
                    } else {
                        theme::section_heading(ui, translations::text(self.locale, "This log source is unavailable"), page.reason.as_deref().unwrap_or(translations::text(self.locale, "The Hub did not return readable content for this source. Refresh sources to check its current availability.")));
                    }
                } else if page.lines.is_empty() {
                    theme::section_heading(ui, translations::text(self.locale, "The log is empty"), translations::text(self.locale, "The file is available but this snapshot contains no lines. Follow can check for new output every 5 seconds."));
                } else if visible.is_empty() {
                    theme::section_heading(ui, translations::text(self.locale, "No matching entries in this page"), translations::text(self.locale, "Clear Search or choose All. Search and severity filters apply to the loaded page; use Older to inspect earlier content."));
                } else {
                    egui::ScrollArea::both()
                        .id_salt(("log_reader", &page.source, &page.before, page.generation))
                        .auto_shrink([false, false])
                        .max_height((reader_height - 10.0).max(50.0))
                        .stick_to_bottom(page.before.is_none())
                        .show(ui, |ui| {
                            ui.spacing_mut().interact_size.y = 18.0;
                            ui.spacing_mut().button_padding = egui::vec2(4.0, 1.0);
                            ui.spacing_mut().item_spacing = egui::vec2(6.0, 0.0);
                            let width = ui.available_width();
                            for (position, index) in visible.iter().enumerate() {
                                let entry = &page.entries[*index];
                                ui.push_id(*index, |ui| {
                                    let fill = if *selected == Some(*index) {
                                        ui.visuals().selection.bg_fill.gamma_multiply(0.35)
                                    } else if matches!(entry.level, Level::Error | Level::Warning) {
                                        entry.level.color(ui).gamma_multiply(0.10)
                                    } else if position % 2 == 0 {
                                        ui.visuals().faint_bg_color
                                    } else {
                                        egui::Color32::TRANSPARENT
                                    };
                                    egui::Frame::new().fill(fill).corner_radius(3).inner_margin(egui::Margin::symmetric(5, 3)).show(ui, |ui| {
                                        ui.set_min_width((width - 10.0).max(0.0));
                                        if wrap { ui.set_max_width((width - 10.0).max(0.0)); }
                                        ui.horizontal_top(|ui| {
                                            let line_label = if entry.end == entry.first + 1 { format!("{}", entry.first + 1) } else { format!("{}–{}", entry.first + 1, entry.end) };
                                            let can_expand = compact && entry.level != Level::Error;
                                            let preview = can_expand && *selected != Some(*index);
                                            let prefix = if preview { "▸ " } else if can_expand { "▾ " } else { "" };
                                            let hint = if can_expand {
                                                match self.locale {
                                                    crate::settings::Locale::English => "Expand or collapse this entry. Select it to copy the full text.",
                                                    crate::settings::Locale::Czech => "Rozbalit nebo sbalit záznam. Výběrem ho připravíte ke kopírování.",
                                                }
                                            } else {
                                                translations::text(self.locale, "Select this entry for Copy entry. Numbers are local to this page.")
                                            };
                                            if ui.selectable_label(
                                                *selected == Some(*index),
                                                egui::RichText::new(format!("{prefix}{line_label}")).size(11.0).monospace().color(theme::muted(ui)),
                                            ).on_hover_text(hint).clicked() {
                                                *selected = if can_expand && !preview { None } else { Some(*index) };
                                            }
                                            let mut line = egui::text::LayoutJob::default();
                                            let font = egui::FontId::monospace(12.0);
                                            let muted = egui::TextFormat { font_id: font.clone(), color: theme::muted(ui), ..Default::default() };
                                            if let Some(timestamp) = &entry.timestamp {
                                                let time = if preview {
                                                    timestamp.get(11..19).unwrap_or(timestamp)
                                                } else {
                                                    timestamp.get(11..).unwrap_or(timestamp)
                                                };
                                                line.append(&format!("{time}  "), 0.0, muted.clone());
                                            }
                                            let severity = match (preview, self.locale, entry.level_text.as_str()) {
                                                (true, crate::settings::Locale::Czech, "WARNING" | "WARN") => "POZOR",
                                                _ => &entry.level_text,
                                            };
                                            line.append(&format!("{severity:<7} "), 0.0, egui::TextFormat {
                                                font_id: font.clone(), color: entry.level.color(ui), ..Default::default()
                                            });
                                            if preview {
                                                line.append(&entry.headline(self.locale), 0.0, egui::TextFormat {
                                                    font_id: egui::FontId::proportional(14.0),
                                                    color: ui.visuals().text_color(), ..Default::default()
                                                });
                                            } else {
                                                if let Some(component) = &entry.component {
                                                    line.append(&format!("{component}  "), 0.0, muted);
                                                }
                                                line.append(&entry.message, 0.0, egui::TextFormat {
                                                    font_id: font, color: ui.visuals().text_color(), ..Default::default()
                                                });
                                            }
                                            let label = egui::Label::new(line);
                                            let response = if preview {
                                                ui.add(label.truncate().selectable(false).sense(egui::Sense::click()))
                                                    .on_hover_cursor(egui::CursorIcon::PointingHand)
                                            } else {
                                                let label = label.selectable(true);
                                                ui.add(if wrap { label.wrap() } else { label.extend() })
                                            };
                                            if preview {
                                                // The preview opens the full entry. Expose that
                                                // action to assistive technology as well as pointer users.
                                                response.widget_info(|| egui::WidgetInfo::labeled(
                                                    egui::Role::Button, ui.is_enabled(),
                                                    format!("{hint} · {}", entry.headline(self.locale)),
                                                ));
                                                if response.clicked() {
                                                    *selected = Some(*index);
                                                }
                                            }
                                            response.on_hover_text(format!("{}{}{}", entry.timestamp.as_deref().unwrap_or(translations::text(self.locale, "No recognized timestamp")), entry.component.as_ref().map(|component| format!(" · {component}")).unwrap_or_default(), entry.metadata.as_ref().map(|metadata| format!("\n{metadata}")).unwrap_or_default()));
                                        });
                                    });
                                });
                            }
                        });
                }
            });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn response(source: &str, before: Option<&str>, lines: &[&str]) -> Value {
        json!({"success":true,"source":source,"before":before,"lines":lines,"available":true,"has_more":false,"next_cursor":null,"range_start":0,"range_end":600,"snapshot_end":600})
    }

    fn read(state: &mut State, id: u64, scope: u64, value: Value) -> Receipt {
        state.record_request(id, scope, &state.tail_request(250));
        let request = state.take_request(id).unwrap();
        state.observe(&request, scope, &Ok(value))
    }

    fn agent_event_value() -> Value {
        json!({"timestamp":1796069554.25,"time_iso":"2026-11-30T20:12:34Z",
            "agent":"Antigravity","tool":"hub_context","action":"inspect","profile":"compact",
            "outcome":"deny","duration_ms":12.375,"tokens_est":245,"tokens_saved_est":120,
            "details":{"reason":"Keep literal čtení\nwith a second line","attempts":2},
            "extension":{"observed":true}})
    }

    #[test]
    fn agent_json_events_are_readable_independent_and_copy_the_complete_original_lines() {
        let first = agent_event_value().to_string();
        let mut next = agent_event_value();
        next["outcome"] = json!("error");
        next["action"] = json!("second action");
        let second = next.to_string();
        let mut state = State::default();
        assert_eq!(
            read(&mut state, 1, 7, response("hub", None, &[&first, &second])),
            Receipt::Page
        );
        let page = state.page.as_ref().unwrap();
        assert_eq!(page.entries.len(), 2);
        let entry = &page.entries[0];
        assert_eq!(entry.timestamp.as_deref(), Some("2026-11-30T20:12:34Z"));
        assert_eq!(
            entry.component.as_deref(),
            Some("Antigravity / hub_context")
        );
        assert_eq!(entry.level, Level::Other);
        assert_eq!(
            page.entries[1].level,
            Level::Other,
            "reported error outcome is not declared severity"
        );
        for text in [
            "action: inspect",
            "outcome: deny",
            "12.375 ms",
            "245 estimated tokens",
            "120 estimated tokens saved",
            "profile: compact",
            "reason: Keep literal čtení\nwith a second line",
            "attempts: 2",
            "extension: {\"observed\":true}",
        ] {
            assert!(
                entry.message.contains(text),
                "missing observed field: {text}"
            );
        }
        assert!(entry.metadata.as_ref().unwrap().contains("1796069554.25"));
        let selected = visible_entries(page, "second action", None);
        assert_eq!(selected, [1]);
        assert_eq!(visible_text(page, &selected), second);
        assert_eq!(visible_text(page, &[0, 1]), format!("{first}\n{second}"));
    }

    #[test]
    fn arbitrary_or_malformed_json_never_merges_with_adjacent_events_or_tracebacks() {
        let event = agent_event_value().to_string();
        let lines = [
            "2026-11-30 20:12:34,123 ERROR local_ai_hub.worker Failure".to_owned(),
            "Traceback (most recent call last):".into(),
            "  raise RuntimeError()".into(),
            "{\"arbitrary\":\"one\"}".into(),
            "  {\"arbitrary\":\"two\"}".into(),
            "{\"incomplete\": [".into(),
            "[1,2,3]".into(),
            event,
            "  trailing plain output".into(),
        ];
        let parsed = entries(&lines);
        assert_eq!(parsed.len(), 7);
        assert_eq!(parsed[0].end, 3);
        for (index, line) in lines[3..7].iter().enumerate() {
            assert_eq!(parsed[index + 1].message, *line);
            assert_eq!(parsed[index + 1].end - parsed[index + 1].first, 1);
        }
        assert_eq!(parsed[5].end - parsed[5].first, 1);
        assert_eq!(parsed[6].message, "  trailing plain output");
    }

    #[test]
    fn agent_timestamp_and_explicit_severity_validation_preserve_unsafe_rows_literally() {
        for timestamp in [
            "",
            "x",
            "čtení",
            "2026-11-30",
            "2026-11-30T20:12:34",
            "2026-13-30T20:12:34Z",
            "2026-02-29T20:12:34Z",
            "2026-11-31T20:12:34Z",
            "2026-11-30T24:12:34Z",
            "2026-11-30T20:99:34Z",
            "2026-11-30T20:12:99Z",
            "２０２６-11-30T20:12:34Z",
        ] {
            let mut value = agent_event_value();
            value["time_iso"] = json!(timestamp);
            let literal = value.to_string();
            let parsed = entries(std::slice::from_ref(&literal));
            assert!(
                parsed[0].timestamp.is_none(),
                "accepted invalid timestamp: {timestamp}"
            );
            assert_eq!(parsed[0].message, literal);
        }
        assert!(valid_agent_timestamp("2024-02-29T20:12:34Z"));
        assert!(!valid_agent_timestamp("2100-02-29T20:12:34Z"));
        let mut value = agent_event_value();
        value["severity"] = json!("warning");
        let parsed = entries(&[value.to_string()]);
        assert_eq!(parsed[0].level, Level::Warning);
        assert!(parsed[0].message.contains("severity: \"warning\""));
        value["level"] = json!("ERROR");
        assert_eq!(
            entries(&[value.to_string()])[0].level,
            Level::Other,
            "conflicting declarations stay unclassified"
        );
        value["duration_ms"] = json!("not a duration");
        let literal = value.to_string();
        assert_eq!(entries(std::slice::from_ref(&literal))[0].message, literal);
    }

    #[test]
    fn agent_recording_mode_is_visible_and_unavailable_metadata_is_not_inferred() {
        for (mode, enabled, expected) in [
            (
                "minimal",
                json!(false),
                "Retained events · disk recording off (minimal)",
            ),
            ("full", json!(true), "Disk recording on (full)"),
            ("unknown", Value::Null, "Recording mode: unknown"),
        ] {
            let mut app = app();
            app.logs.select_source("agent_telemetry".into());
            let event = agent_event_value().to_string();
            let mut page = response("agent_telemetry", None, &[&event]);
            page["recording_mode"] = json!(mode);
            page["file_recording_enabled"] = enabled;
            assert_eq!(read(&mut app.logs, 2, app.scope_id, page), Receipt::Page);
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let _ = frame(&mut app, &ctx, vec![]);
            let output = frame(&mut app, &ctx, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(
                labels.contains(&expected),
                "missing recording state: {expected}; observed: {labels:?}"
            );
        }
        let mut app = app();
        app.logs.select_source("agent_telemetry".into());
        let mut page = response("agent_telemetry", None, &[]);
        page["available"] = json!(false);
        page["reason"] = json!("Disk recording is disabled in minimal mode.");
        page["recording_mode"] = json!("minimal");
        page["file_recording_enabled"] = json!(false);
        assert_eq!(read(&mut app.logs, 2, app.scope_id, page), Receipt::Page);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let _ = frame(&mut app, &ctx, vec![]);
        let output = frame(&mut app, &ctx, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Disk recording off (minimal)"));
        assert!(labels.contains(&"No agent event log is available"));
        assert!(labels.contains(&"Disk recording is disabled in minimal mode."));
        assert!(!labels
            .iter()
            .any(|label| label.contains("file will appear")));
    }

    #[test]
    fn error_picker_waits_for_selection_and_exports_only_visible_entries() {
        let mut state = State {
            error_context: Some("example".into()),
            selected_source: String::new(),
            ..Default::default()
        };
        state.record_request(1, 7, &State::sources_request());
        let request = state.take_request(1).unwrap();
        let sources = json!({"success":true,"default_source":"hub","sources":[
            {"id":"hub","available":true},{"id":"supervisor","available":true}
        ]});
        assert_eq!(state.observe(&request, 7, &Ok(sources)), Receipt::Sources);
        assert!(state.choosing_source());
        assert!(state.page.is_none());
        state.select_source("supervisor".into());
        assert!(!state.choosing_source());
        assert_eq!(state.tail_request(100)["args"]["source"], "supervisor");
        let lines = [
            "2026-11-30 20:12:34,123 INFO local_ai_hub.worker omitted",
            "2026-11-30 20:12:35,123 ERROR local_ai_hub.worker Attempt failed",
            "Traceback (most recent call last):",
            "ValueError: žluťoučký",
            "2026-11-30 20:12:36,123 ERROR local_ai_hub.worker Attempt token=synthetic-secret",
        ];
        assert_eq!(read(&mut state, 2, 7, response("supervisor", None, &lines)), Receipt::Page);
        let page = state.page.as_ref().unwrap();
        let visible = visible_entries(page, "Attempt", Some(Level::Error));
        let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap();
        let path = std::env::temp_dir().join(format!(
            "hub-log-{}-{}.json", std::process::id(), stamp.as_nanos()
        ));
        export_log_page(page, &visible, &path).unwrap();
        let duplicate = export_log_page(page, &[], &path);
        let body = std::fs::read_to_string(&path).unwrap();
        std::fs::remove_file(path).unwrap();
        assert_eq!(duplicate.unwrap_err().kind(), std::io::ErrorKind::AlreadyExists);
        assert!(!body.contains("synthetic-secret") && !body.contains("omitted"));
        let saved: Value = serde_json::from_str(&body).unwrap();
        assert_eq!(saved["source"], "supervisor");
        assert_eq!(saved["visible_entries"], 2);
        assert_eq!(saved["entries"][0]["content"], lines[1..4].join("\n"));
        assert_eq!(saved["entries"][0]["first_line"], 2);
        assert_eq!(saved["entries"][0]["last_line"], 4);
        assert!(saved["entries"][1]["content"].as_str().unwrap().contains("redacted"));
    }

    #[test]
    fn filtering_an_exception_retains_the_complete_original_multiline_record() {
        let original = [
            "unstructured startup output with ERROR in its message",
            "2026-11-30 20:12:34,123 INFO local_ai_hub.scheduler Queue ready",
            "2026-11-30 20:12:35,123 ERROR local_ai_hub.worker Attempt failed",
            "Traceback (most recent call last):",
            "  File \"/work/žluťoučký.py\", line 42, in run",
            "    raise ValueError('bad input')",
            "ValueError: bad input",
            "2026-11-30 20:12:36,123 WARNING local_ai_hub.worker Retrying",
        ];
        let mut state = State::default();
        assert_eq!(
            read(&mut state, 1, 7, response("hub", None, &original)),
            Receipt::Page
        );
        let page = state.page.as_ref().unwrap();
        assert_eq!(page.entries.len(), 4);
        assert_eq!(page.entries[0].level, Level::Other);
        assert_eq!(
            page.entries[2].component.as_deref(),
            Some("local_ai_hub.worker")
        );
        let visible = visible_entries(page, "ŽLUŤOUČKÝ", Some(Level::Error));
        assert_eq!(visible.len(), 1);
        assert_eq!(visible_text(page, &visible), original[2..7].join("\n"));
        assert!(visible_entries(page, "Queue ready", Some(Level::Error)).is_empty());
    }

    #[test]
    fn unknown_and_supervisor_output_remains_literal_without_invented_severity() {
        let lines = [
            "Server ERROR budget is only a plain message",
            "  a continuation preserves indentation",
            "2026-11-30 20:12:34 Hub started pid=99",
            "2026-99-30 20:12:34 ERROR invalid timestamp stays literal",
            "INFO:     Started server process [99]",
            "模型已载入 · načteno",
        ]
        .map(str::to_owned);
        let records = entries(&lines);
        assert_eq!(records.len(), 5);
        assert_eq!(records[0].level, Level::Other);
        assert_eq!(records[0].message, lines[0..2].join("\n"));
        assert_eq!(records[1].timestamp.as_deref(), Some("2026-11-30 20:12:34"));
        assert_eq!(records[1].level, Level::Other);
        assert_eq!(records[2].message, lines[3]);
        assert_eq!(records[3].level, Level::Info);
        assert_eq!(records[4].message, lines[5]);
    }

    #[test]
    fn source_scope_cursor_and_view_identity_cannot_replace_the_visible_page() {
        let mut state = State::default();
        let good = response("hub", None, &["accepted page"]);
        assert_eq!(read(&mut state, 1, 7, good.clone()), Receipt::Page);
        for stale in [
            response("supervisor", None, &["wrong source"]),
            response("hub", Some("wrong-cursor"), &["wrong page"]),
        ] {
            assert_eq!(read(&mut state, 2, 7, stale), Receipt::Rejected);
            assert_eq!(state.page.as_ref().unwrap().lines, ["accepted page"]);
        }
        state.record_request(3, 7, &state.tail_request(250));
        let pending = state.take_request(3).unwrap();
        assert_eq!(
            state.observe(&pending, 8, &Ok(good.clone())),
            Receipt::Rejected
        );
        state.leave();
        state.record_request(4, 7, &state.tail_request(250));
        assert_eq!(state.observe(&pending, 7, &Ok(good)), Receipt::Rejected);
        assert!(state.page.is_none());
    }

    #[test]
    fn history_preserves_the_last_page_on_rotation_and_latest_restarts_follow() {
        let mut state = State::default();
        let mut latest = response("hub", None, &["latest"]);
        latest["has_more"] = json!(true);
        latest["next_cursor"] = json!("opaque-before-1");
        assert_eq!(read(&mut state, 1, 7, latest), Receipt::Page);
        assert!(state.can_follow(7));
        assert!(state.older());
        assert_eq!(state.tail_request(100)["args"]["before"], "opaque-before-1");
        assert!(!state.can_follow(7));
        let failure = json!({"success":false,"error_code":"log_cursor_stale","reset_required":true,"error":"File rotated"});
        assert_eq!(read(&mut state, 2, 7, failure), Receipt::Failed);
        assert_eq!(state.page.as_ref().unwrap().lines, ["latest"]);
        assert!(state.reset_required);
        state.latest();
        assert_eq!(state.tail_request(100)["args"].get("before"), None);
        assert!(state.history.is_empty());
        assert_eq!(
            read(&mut state, 3, 7, response("hub", None, &["new file"])),
            Receipt::Page
        );
        assert!(state.can_follow(7));
    }

    #[test]
    fn changing_page_size_restarts_latest_and_rejects_the_old_cursor_response() {
        let mut state = State::default();
        let mut first = response("hub", None, &["latest"]);
        first["has_more"] = json!(true);
        first["next_cursor"] = json!("opaque-before-1");
        assert_eq!(read(&mut state, 1, 7, first), Receipt::Page);
        assert!(state.older());

        state.record_request(2, 7, &state.tail_request(100));
        let old_page = state.take_request(2).unwrap();
        state.latest();
        let latest_request = state.tail_request(500);
        assert_eq!(latest_request["args"]["lines"], 500);
        assert!(latest_request["args"].get("before").is_none());
        assert_eq!(
            state.observe(
                &old_page,
                7,
                &Ok(response("hub", Some("opaque-before-1"), &["stale"]))
            ),
            Receipt::Rejected
        );
        assert_eq!(state.page.as_ref().unwrap().lines, ["latest"]);
    }

    #[test]
    fn source_catalog_does_not_replace_a_tail_and_distinguishes_missing_from_empty() {
        let mut state = State::default();
        assert_eq!(
            read(&mut state, 1, 7, response("hub", None, &["retained"])),
            Receipt::Page
        );
        state.record_request(2, 7, &State::sources_request());
        let request = state.take_request(2).unwrap();
        assert_eq!(state.observe(&request, 7, &Ok(json!({"success":true,"sources":[{"id":"hub","label":"Hub","available":true,"size_bytes":1024},{"id":"supervisor","label":"Supervisor","available":false}],"default_source":"hub"}))), Receipt::Sources);
        assert_eq!(state.page.as_ref().unwrap().lines, ["retained"]);
        state.select_source("supervisor".into());
        let mut missing = response("supervisor", None, &[]);
        missing["available"] = json!(false);
        assert_eq!(read(&mut state, 3, 7, missing), Receipt::Page);
        assert!(!state.page.as_ref().unwrap().available);
        assert_eq!(
            read(&mut state, 4, 7, response("supervisor", None, &[])),
            Receipt::Page
        );
        assert!(state.page.as_ref().unwrap().available);
    }

    fn app() -> Desktop {
        let mut app = Desktop::new();
        app.installation_open = false;
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Service health").unwrap();
        let value = response(
            "hub",
            None,
            &[
                "2026-11-30 20:12:34,123 ERROR local_ai_hub.worker Visible failure in compact reader",
                "Traceback (most recent call last):",
                "  raise ValueError('needle')",
                "ValueError: needle",
                "2026-11-30 20:12:35,123 INFO local_ai_hub.scheduler Queue ready",
            ],
        );
        assert_eq!(read(&mut app.logs, 1, app.scope_id, value), Receipt::Page);
        app
    }

    fn frame(app: &mut Desktop, ctx: &egui::Context, events: Vec<egui::Event>) -> egui::FullOutput {
        crate::run_ui_frame(
            ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(720.0, 480.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.log_workspace(ui, ctx),
        )
    }

    fn apply_log_response(
        app: &mut Desktop,
        label: &str,
        payload: &Value,
        result: Result<Value, String>,
    ) {
        app.next_request_id += 1;
        let request_id = app.next_request_id;
        let scope_id = app.scope_id;
        let view_id = app.view_id;
        let (key, mutating) = request_operation_key(payload);
        let (send, receiver) = mpsc::channel();
        app.logs.record_request(request_id, scope_id, payload);
        app.operation_views.insert(request_id, view_id);
        app.operations.push(RunningOperation {
            request_id,
            scope_id,
            key,
            conflict_scope: app.repo.clone(),
            label: label.into(),
            mutating,
            lifecycle_restart: false,
            receiver,
        });
        send.send(Completed {
            request_id,
            scope_id,
            view_id,
            label: label.into(),
            result,
            probe: false,
            live: false,
        })
        .unwrap();
        app.receive();
    }

    fn count_visible(shape: &egui::Shape, clip: egui::Rect, needle: &str) -> usize {
        match shape {
            egui::Shape::Text(text) => usize::from(
                text.galley.text().contains(needle)
                    && clip.contains_rect(text.galley.rect.translate(text.pos.to_vec2())),
            ),
            egui::Shape::Vec(shapes) => shapes
                .iter()
                .map(|shape| count_visible(shape, clip, needle))
                .sum(),
            _ => 0,
        }
    }

    #[test]
    fn log_read_error_keeps_sources_and_distinguishes_the_first_failure_from_retained_content() {
        for retained in [false, true] {
            let mut app = app();
            if !retained {
                app.logs.page = None;
            }
            apply_log_response(
                &mut app,
                "Log sources",
                &State::sources_request(),
                Ok(
                    json!({"success":true,"sources":[{"id":"hub","label":"Hub log","available":true}]}),
                ),
            );
            app.auto_log = true;
            let payload = app.logs.tail_request(250);
            apply_log_response(
                &mut app,
                "Service health",
                &payload,
                Err("Isolated log read failure.".into()),
            );
            assert_eq!(
                app.logs.source_label(crate::settings::Locale::English),
                "Hub log"
            );
            assert_eq!(app.logs.page.is_some(), retained);
            assert!(app.response_error.is_none());
            assert!(!app.auto_log);
            app.service = Some(false);
            app.logs.sources_error = app.logs.error.clone();
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            frame(&mut app, &ctx, vec![]);
            let output = frame(&mut app, &ctx, vec![]);
            let visible: usize = output.shapes.iter().map(|shape| {
                count_visible(&shape.shape, shape.clip_rect, "Isolated log read failure.")
            }).sum();
            assert_eq!(visible, 1, "Duplicate transport errors should paint once");
            let tree = output
                .platform_output
                .accesskit_update
                .unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&"Isolated log read failure."));
            assert!(!labels.contains(&"No log page loaded"));
            if retained {
                assert!(labels.contains(&"Last successful snapshot"));
                assert!(labels.contains(&"Hub is disconnected. This is the last available log snapshot."));
                assert!(labels
                    .iter()
                    .any(|label| label.contains("Visible failure in compact reader")));
            } else {
                assert!(labels.contains(&"Could not read the selected log"));
                assert!(labels.contains(&"Hub is disconnected. No log snapshot is available."));
                assert!(!labels.contains(&"All 0"));
            }
        }
    }

    #[test]
    fn disabled_diagnostics_offers_a_route_to_telemetry_settings() {
        let mut app = app();
        let payload = app.logs.tail_request(250);
        apply_log_response(
            &mut app,
            "Service health",
            &payload,
            Ok(response("hub", None, &["Retained detailed text"])),
        );
        assert!(app.snapshot.is_some());
        app.logs.record_request(99, app.scope_id, &payload);
        apply_log_response(
            &mut app,
            "Log sources",
            &State::sources_request(),
            Err(
                "detailed_diagnostics_disabled: Enable detailed diagnostics in desktop settings."
                    .into(),
            ),
        );
        assert!(
            app.logs.page.is_none(),
            "Previously retained log text must stop rendering"
        );
        assert!(
            app.snapshot.is_none(),
            "The technical view must drop the old log response"
        );
        let late = app.logs.take_request(99).unwrap();
        assert_eq!(
            app.logs.observe(
                &late,
                app.scope_id,
                &Ok(response("hub", None, &["Late page"]))
            ),
            Receipt::Rejected
        );
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let _ = frame(&mut app, &ctx, vec![]);
        let output = frame(&mut app, &ctx, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let settings = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Open telemetry settings"))
                .then_some(node)
            })
            .expect("Logs must link to the setting that controls diagnostics access");
        let bounds = settings.bounds().unwrap();
        assert!(bounds.y1 <= 480.0, "{bounds:?}");
        assert!(
            app.operations.is_empty(),
            "Diagnostics access must not be changed automatically"
        );
    }

    #[test]
    fn log_headlines_hide_technical_details_without_altering_searchable_messages() {
        use crate::settings::Locale::{Czech, English};
        let lines = [
            "2026-11-30 20:12:34,123 INFO local_ai_hub hub started version=8.2.1 bind=127.0.0.1 port=11435",
            "2026-11-30 20:12:35,123 INFO local_ai_hub.agent_events agent_state schema preflight path=two words status=failed phase=retry",
            "2026-11-30 20:12:36,123 INFO local_ai_hub RAG search failed metadata={} elapsed_seconds=2.3",
        ].map(str::to_owned);
        let parsed = entries(&lines);
        assert_eq!(parsed[0].headline(Czech), "Hub spuštěn · 8.2.1");
        assert_eq!(parsed[0].headline(English), "Hub started · 8.2.1");
        assert_eq!(parsed[1].headline(Czech), "Kontrola databáze agentů · failed");
        assert_eq!(parsed[2].headline(English), "RAG search failed");
        assert_eq!(parsed[2].level, Level::Info);
        assert!(parsed[1].message.contains("path=two words"));
        assert!(parsed[2].message.contains("elapsed_seconds=2.3"));
    }

    #[test]
    fn compact_log_preview_opens_the_exact_entry_and_keeps_original_text() {
        let mut app = app();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let _ = frame(&mut app, &ctx, vec![]);
        let output = frame(&mut app, &ctx, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        let bounds = update.nodes.iter().find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button)
                .then(|| node.label().or_else(|| node.value()))
                .flatten()
                .filter(|label| label.contains("Queue ready"))
                .and_then(|_| node.bounds())
        }).expect("The preview should be present");
        let pos = egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32, ((bounds.y0 + bounds.y1) / 2.0) as f32);
        for pressed in [true, false] {
            let _ = frame(&mut app, &ctx, vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
                },
            ]);
        }
        assert_eq!(app.logs.selected_entry, Some(1));
        assert_eq!(
            visible_text(app.logs.page.as_ref().unwrap(), &[1]),
            "2026-11-30 20:12:35,123 INFO local_ai_hub.scheduler Queue ready"
        );
    }

    #[test]
    fn compact_log_preview_accepts_accessibility_activation() {
        let mut app = app();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let _ = frame(&mut app, &ctx, vec![]);
        let output = frame(&mut app, &ctx, vec![]);
        let target_node = output.platform_output.accesskit_update.unwrap().nodes.into_iter()
            .find_map(|(id, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label().is_some_and(|label| label.contains("Queue ready")))
                    .then_some(id)
            }).expect("Accessible log preview button");
        let _ = frame(&mut app, &ctx, vec![egui::Event::AccessKitActionRequest(
            egui::accesskit::ActionRequest {
                action: egui::accesskit::Action::Click,
                target_node,
                target_tree: egui::accesskit::TreeId::ROOT,
                data: None,
            },
        )]);
        assert_eq!(app.logs.selected_entry, Some(1));
        assert_eq!(
            visible_text(app.logs.page.as_ref().unwrap(), &[1]),
            "2026-11-30 20:12:35,123 INFO local_ai_hub.scheduler Queue ready"
        );
    }

    #[test]
    fn compact_reader_exposes_navigation_search_and_full_multiline_content() {
        let mut app = app();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let _ = frame(&mut app, &ctx, vec![]);
        let output = frame(&mut app, &ctx, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for label in [
            "Source",
            "Search",
            "Latest",
            "Older",
            "Newer",
            "Follow",
            "Display options",
            "Copy visible",
            "Copy entry",
            "Export visible…",
            "Export includes displayed entries. Recognized credentials will be masked.",
        ] {
            assert!(labels.contains(&label), "Missing log control: {label}");
        }
        assert!(labels
            .iter()
            .any(|label| label.contains("Visible failure in compact reader\nTraceback")));
        assert!(labels
            .iter()
            .any(|label| label.contains("ValueError: needle")));
        fn painted_text(shape: &egui::Shape, clip: egui::Rect) -> bool {
            match shape {
                egui::Shape::Text(text) => {
                    text.galley
                        .text()
                        .contains("Visible failure in compact reader")
                        && clip.intersects(text.galley.rect.translate(text.pos.to_vec2()))
                }
                egui::Shape::Vec(shapes) => shapes.iter().any(|shape| painted_text(shape, clip)),
                _ => false,
            }
        }
        assert!(output
            .shapes
            .iter()
            .any(|shape| painted_text(&shape.shape, shape.clip_rect)));
        let display_options = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label().or_else(|| node.value()) == Some("Display options"))
                .then(|| node.bounds())
                .flatten()
            })
            .expect("display options disclosure");
        let position = egui::pos2(
            ((display_options.x0 + display_options.x1) / 2.0) as f32,
            ((display_options.y0 + display_options.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
                &mut app,
                &ctx,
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
        let expanded = frame(&mut app, &ctx, vec![]);
        let labels = expanded.platform_output.accesskit_update.unwrap().nodes;
        for label in ["Page size", "Wrap"] {
            assert!(
                labels.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some(label)
                }),
                "Missing display option: {label}"
            );
        }
    }

    #[test]
    fn error_log_picker_and_reader_expose_source_search_and_return_uia_names() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let mut app = app();
            app.locale = locale;
            app.logs.error_context = Some("scheduler queue · req-17".into());
            app.logs.sources = vec![Source {
                id: "hub_stderr".into(),
                label: "Hub stderr".into(),
                family: Some("Hub".into()),
                archived: false,
                available: true,
                size_bytes: Some(4096),
                modified_at: None,
                reason: None,
                recording_mode: None,
                file_recording_enabled: None,
            }];
            app.logs.sources_loaded = true;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let picker = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 650.0),
                    )),
                    ..Default::default()
                },
                |ui| app.error_log_picker(ui, &ctx, true),
            );
            let picker_nodes = picker.platform_output.accesskit_update.unwrap().nodes;
            assert!(picker_nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Hub stderr")
            }));

            app.logs.select_source("hub_stderr".into());
            let value = response(
                "hub_stderr",
                None,
                &["2026-11-30 20:12:34,123 ERROR local_ai_hub.scheduler Queue stalled"],
            );
            assert_eq!(read(&mut app.logs, 2, app.scope_id, value), Receipt::Page);
            let reader = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 650.0),
                    )),
                    ..Default::default()
                },
                |ui| app.log_workspace(ui, &ctx),
            );
            let nodes = reader.platform_output.accesskit_update.unwrap().nodes;
            let labels: Vec<_> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            for label in [
                "Hub stderr",
                translations::text(locale, "Search"),
                translations::text(locale, "Back to errors"),
            ] {
                assert!(labels.contains(&label), "Missing UIA label {label}: {labels:?}");
            }
            assert!(labels.contains(&"scheduler queue · req-17"));
        }
    }

    #[test]
    fn selected_log_source_stays_visible_when_catalog_drops_it() {
        let mut app = app();
        app.logs.sources.clear();
        app.logs.sources_loaded = true;
        app.logs.selected_source = "rotated-source".into();
        app.logs.page = None;
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let _ = frame(&mut app, &ctx, vec![]);
        let tree = frame(&mut app, &ctx, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.iter().any(|label| label.contains("rotated-source · unavailable")));
        assert!(labels.contains(&"No log page loaded"));
    }

    #[test]
    fn source_labels_wait_for_catalog_and_distinguish_incomplete_inventory() {
        let unavailable = Source {
            id: "hub".into(),
            label: "Hub".into(),
            family: None,
            archived: false,
            available: false,
            size_bytes: None,
            modified_at: None,
            reason: Some("Not created".into()),
            recording_mode: None,
            file_recording_enabled: None,
        };
        let locale = crate::settings::Locale::English;
        assert_eq!(
            source_display_label("hub", Some(&unavailable), false, false, locale),
            "Hub"
        );
        assert_eq!(
            source_display_label("hub", Some(&unavailable), true, true, locale),
            "Hub · not recorded"
        );
        assert_eq!(
            source_display_label("missing", None, true, false, locale),
            "missing · not listed"
        );
        assert_eq!(
            source_display_label("missing", None, true, true, locale),
            "missing · unavailable"
        );
    }

    #[test]
    fn full_window_keeps_multiple_complete_log_entries_visible_at_native_sizes() {
        for (size, minimum) in [
            (egui::vec2(1200.0, 760.0), 6),
            (egui::vec2(800.0, 600.0), 4),
        ] {
            let mut app = app();
            app.service = Some(true);
            let lines: Vec<_> = (0..30)
                .map(|index| format!("2026-11-30 20:12:{index:02},123 INFO local_ai_hub.scheduler Density sample {index:02} completed"))
                .collect();
            let value = response(
                "hub",
                None,
                &lines.iter().map(String::as_str).collect::<Vec<_>>(),
            );
            assert_eq!(
                read(&mut app.logs, 2, app.scope_id, value.clone()),
                Receipt::Page
            );
            app.snapshot = Some(value);
            app.snapshot_view = "Service health".into();
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let render = |app: &mut Desktop| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = render(&mut app);
            let output = render(&mut app);

            let visible: usize = output
                .shapes
                .iter()
                .map(|shape| count_visible(&shape.shape, shape.clip_rect, "Density sample"))
                .sum();
            assert!(
                output.shapes.iter().any(|shape| {
                    count_visible(&shape.shape, shape.clip_rect, "Density sample 29") > 0
                }),
                "Latest must show the newest entry at {size:?}"
            );
            assert!(
                visible >= minimum,
                "Only {visible} complete log entries at {size:?}; expected at least {minimum}"
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for label in ["Source", "Search", "Latest", "Older", "Follow", "Display options"] {
                let bounds = nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.label().or_else(|| node.value()) == Some(label))
                            .then(|| node.bounds())
                            .flatten()
                    })
                    .unwrap_or_else(|| panic!("Missing main control {label} at {size:?}"));
                assert!(
                    bounds.x0 >= 0.0
                        && bounds.x1 <= size.x as f64
                        && bounds.y0 >= 0.0
                        && bounds.y1 <= size.y as f64,
                    "Main control {label} outside {size:?}: {bounds:?}"
                );
            }
        }
    }

    #[test]
    fn real_search_input_filters_complete_entries_and_copy_uses_original_lines() {
        let mut app = app();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let _ = frame(&mut app, &ctx, vec![]);
        let _ = frame(
            &mut app,
            &ctx,
            vec![egui::Event::Key {
                key: egui::Key::F,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::COMMAND,
            }],
        );
        let output = frame(&mut app, &ctx, vec![egui::Event::Text("needle".into())]);
        assert_eq!(app.filter, "needle");
        let page = app.logs.page.as_ref().unwrap();
        let visible = visible_entries(page, &app.filter, app.logs.severity);
        assert_eq!(visible.len(), 1);
        let text = visible_text(page, &visible);
        assert!(text.starts_with("2026-11-30 20:12:34,123 ERROR local_ai_hub.worker"));
        assert!(text.ends_with("ValueError: needle"));
        assert!(!text.contains("Queue ready"));
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .find_map(|(_, node)| {
                (node.label() == Some("Copy visible"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("visible copy action");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let copied = frame(
            &mut app,
            &ctx,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        assert!(copied.platform_output.commands.iter().any(
            |command| matches!(command, egui::OutputCommand::CopyText(value) if value == &text)
        ));

        app.logs.severity = Some(Level::Error);
        let output = frame(&mut app, &ctx, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        let search_bounds = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label().or_else(|| node.value()) == Some("Search"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("search field stays visible beside Reset filters");
        let bounds = update
            .nodes
            .into_iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Reset filters")
                    && !node.is_disabled())
                .then(|| node.bounds())
                .flatten()
            })
            .expect("enabled reset action for active search and severity filters");
        assert!(
            bounds.x0 >= 0.0 && bounds.x1 <= 720.0 && bounds.y0 >= 0.0 && bounds.y1 <= 480.0,
            "Reset filters must stay inside the log workspace: {bounds:?}"
        );
        assert!(
            ((search_bounds.y0 + search_bounds.y1) / 2.0
                - (bounds.y0 + bounds.y1) / 2.0)
                .abs()
                <= 4.0,
            "Search and Reset filters should share one toolbar row: {search_bounds:?} {bounds:?}"
        );
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
                &mut app,
                &ctx,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert!(app.filter.is_empty());
        assert_eq!(app.logs.severity, None);
    }
}
