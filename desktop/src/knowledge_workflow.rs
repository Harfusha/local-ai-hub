//! Scoped, reviewed handoff state. Identifiers and receipts are never user input.
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    sync::atomic::{AtomicU64, Ordering},
    time::{SystemTime, UNIX_EPOCH},
};

#[path = "i18n/knowledge_workflow.rs"]
mod translations;

#[path = "knowledge_editor.rs"]
pub mod editor;

pub const TASKS_LABEL: &str = "Handoff tasks";
pub const RESUMED_TASK_LABEL: &str = "Handoff resumed task";

#[derive(Clone, Copy, Default, PartialEq)]
pub enum Section {
    #[default]
    Explore,
    Chat,
    Indexed,
    Handoffs,
    Records,
    Advanced,
}

#[derive(Clone, Debug)]
pub struct Choice {
    pub id: String,
    pub title: String,
    pub status: String,
    pub detail: Value,
}

/// Keep familiar titles; use a visible ordinal when distinct records share a label.
/// Ordinals avoid exposing internal identities in native and screen-reader labels.
pub fn choice_labels(choices: &[Choice], status_prefix: &str) -> Vec<String> {
    let labels: Vec<_> = choices
        .iter()
        .map(|choice| format!("{} · {status_prefix}{}", choice.title, choice.status))
        .collect();
    let mut ids_by_label: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    for (choice, label) in choices.iter().zip(&labels) {
        let ids = ids_by_label.entry(label).or_default();
        if !ids.contains(&choice.id.as_str()) {
            ids.push(&choice.id);
        }
    }
    choices
        .iter()
        .zip(&labels)
        .map(|(choice, label)| {
            let ids = &ids_by_label[label.as_str()];
            if ids.len() < 2 {
                return label.clone();
            }
            let ordinal = ids.iter().position(|id| *id == choice.id).unwrap_or(0) + 1;
            format!("{label} · option {ordinal} of {}", ids.len())
        })
        .collect()
}

#[derive(Clone, Debug)]
pub struct ExportPreview {
    pub task_id: String,
    pub handoff_id: String,
    pub revision: String,
    pub digest: String,
    pub operation_id: String,
    pub historical: bool,
    pub record: Value,
    pub applied: bool,
}

#[derive(Clone, Debug)]
pub struct ResumePreview {
    pub handoff_id: String,
    pub revision: String,
    pub digest: String,
    pub task_id: String,
    pub allowed: bool,
    pub detail: Value,
    pub applied: bool,
}

#[derive(Clone, Debug)]
pub struct Outcome {
    pub confirmed: bool,
    pub message: String,
    pub detail: Value,
}

// Graph pages may be shorter than the requested width. A predecessor comes
// only from an accepted, actually visited page in this view, never offset math.
const GRAPH_COMMANDS: [(&str, &str, &str, &str); 7] = [
    ("business logic sql graph", "sql graf obchodní logiky", "sql graf obchodni logiky", "sql_graph"),
    ("business logic python calls", "python volání obchodní logiky", "python volani obchodni logiky", "python_graph"),
    ("business logic javascript calls", "javascript volání obchodní logiky", "javascript volani obchodni logiky", "javascript_graph"),
    ("business logic csharp calls", "c# volání obchodní logiky", "c# volani obchodni logiky", "csharp_graph"),
    ("business logic rust calls", "rust volání obchodní logiky", "rust volani obchodni logiky", "rust_graph"),
    ("business logic go calls", "go volání obchodní logiky", "go volani obchodni logiky", "go_graph"),
    ("business logic php calls", "php volání obchodní logiky", "php volani obchodni logiky", "php_graph"),
];

#[derive(Clone, Debug, PartialEq, Eq)]
struct GraphTarget {
    kind: usize,
    offset: u64,
    revision: Option<String>,
    limit: i64,
}

impl GraphTarget {
    // This parser identifies already authorized Desktop graph navigation only;
    // the server remains the sole authority for public command admission.
    fn parse(query: &str, limit: i64) -> Option<Self> {
        if !(1..=8).contains(&limit) {
            return None;
        }
        let query = query.trim().to_lowercase();
        let (prefix, page) = query.split_once(" page ")
            .map_or((query.as_str(), None), |(prefix, page)| (prefix, Some(page)));
        let kind = GRAPH_COMMANDS.iter().position(|&(en, cs, ascii, _)| {
            prefix == en || prefix == cs || prefix == ascii
        })?;
        let (offset, revision) = if let Some(page) = page {
            let (offset, revision) = page.split_once(' ')?;
            if offset.is_empty() || offset.len() > 8 || !offset.bytes().all(|c| c.is_ascii_digit())
                || revision.len() != 64 || !revision.bytes().all(|c| c.is_ascii_hexdigit()) {
                return None;
            }
            (offset.parse().ok()?, Some(revision.to_owned()))
        } else {
            (0, None)
        };
        Some(Self { kind, offset, revision, limit })
    }

    fn query(&self) -> String {
        let prefix = GRAPH_COMMANDS[self.kind].0;
        self.revision.as_ref().map_or_else(
            || prefix.to_owned(),
            |revision| format!("{prefix} page {} {revision}", self.offset),
        )
    }

    fn at(&self, offset: u64) -> Self {
        Self { offset, ..self.clone() }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct GraphVisit {
    target: GraphTarget,
    count: u64,
    total: u64,
}

impl GraphVisit {
    fn from_draft(draft: &Value, request: &GraphTarget) -> Option<Self> {
        if draft["status"] != "source_candidates"
            || draft.get("generation_method").is_some_and(|value| value.as_str() != Some("source_candidates"))
            || draft["epistemic_class"] != "source_observation"
            || draft["freshness"] != "matching_sources" {
            return None;
        }
        // The raw producer can drop optional graph diagnostics when one large
        // claim needs room; if retained, they must match the requested kind.
        for (index, &(_, _, _, marker)) in GRAPH_COMMANDS.iter().enumerate() {
            if let Some(value) = draft.get(marker) {
                if index != request.kind || !value.is_object() {
                    return None;
                }
            }
        }
        let page = draft.get("claim_page")?;
        let revision = digest(&page["revision"], false)?;
        let offset = page["offset"].as_u64()?;
        let count = page["count"].as_u64()?;
        let total = page["total"].as_u64()?;
        let end = offset.checked_add(count)?;
        if offset != request.offset
            || request.revision.as_deref().is_some_and(|expected| expected != revision)
            || end > total || count > request.limit as u64
            || (draft.get("generation_method").is_none() && !(count == 0 && draft["response_truncated"] == true))
            || draft["relationships"].as_array()?.len() as u64 != count {
            return None;
        }
        let target = GraphTarget { revision: Some(revision.to_owned()), ..request.clone() };
        // The server's previous_query is deliberately NOT a predecessor
        // receipt. Only require its canonical graph namespace and revision.
        if offset > 0 {
            let previous = GraphTarget::parse(draft["previous_query"].as_str()?, request.limit)?;
            if previous.kind != target.kind || previous.revision != target.revision
                || previous.offset >= offset {
                return None;
            }
        } else if draft.get("previous_query").is_some() {
            return None;
        }
        let next = if count > 0 && end < total {
            if end > 99_999_999 {
                return None;
            }
            Some(target.at(end).query())
        } else {
            None
        };
        if draft.get("next_query").and_then(Value::as_str) != next.as_deref()
            || (next.is_none() && draft.get("next_query").is_some()) {
            return None;
        }
        Some(Self { target, count, total })
    }

    fn continues_to(&self, other: &Self) -> bool {
        self.target.kind == other.target.kind
            && self.target.revision == other.target.revision
            && self.total == other.total
            && self.count > 0
            && self.target.offset.checked_add(self.count) == Some(other.target.offset)
            && other.target.offset < self.total
    }
}

#[derive(Default)]
struct GraphHistory {
    view_id: Option<u64>,
    pending: Option<(u64, GraphTarget)>,
    current: Option<GraphVisit>,
    back: Vec<GraphVisit>,
}

impl GraphHistory {
    fn record(&mut self, view_id: u64, request_id: u64, target: Option<GraphTarget>) {
        if self.view_id != Some(view_id) || target.is_none() {
            *self = Self { view_id: Some(view_id), ..Self::default() };
        }
        self.pending = target.map(|target| (request_id, target));
    }

    fn observe(&mut self, view_id: u64, request_id: u64, body: &Value, successful: bool) {
        if self.view_id != Some(view_id)
            || self.pending.as_ref().map(|(id, _)| *id) != Some(request_id) {
            return;
        }
        let (_, target) = self.pending.take().expect("matching graph request");
        let visit = (successful && body["success"] == true
            && body["query_mode"] == "business_logic_overview"
            && body["records"].is_array())
            .then(|| GraphVisit::from_draft(&body["business_logic_draft"], &target))
            .flatten();
        let Some(visit) = visit else {
            self.current = None;
            self.back.clear();
            return;
        };
        if self.back.last() == Some(&visit) {
            self.back.pop();
        } else if let Some(previous) = self.current.as_ref().filter(|previous| previous.continues_to(&visit)) {
            // Keep at most 128 real page visits; beyond that, explicitly
            // restart instead of inventing an older predecessor.
            if self.back.len() >= 128 {
                self.back.remove(0);
            }
            self.back.push(previous.clone());
        } else if self.current.as_ref() != Some(&visit) {
            self.back.clear();
        }
        self.current = Some(visit);
    }

    fn previous(&self, view_id: u64, query: &str, draft: &Value) -> Option<(String, i64)> {
        if self.view_id != Some(view_id) || self.pending.is_some() {
            return None;
        }
        let current = self.current.as_ref()?;
        let request = GraphTarget::parse(query, current.target.limit)?;
        let observed = GraphVisit::from_draft(draft, &request)?;
        if &observed != current {
            return None;
        }
        let previous = self.back.last()?.clone();
        previous.continues_to(current).then(|| (previous.target.query(), previous.target.limit))
    }
}

/// A canonical first-page recovery for a graph cursor. This is a query
/// construction helper only; a fresh server request still authorizes it.
pub fn graph_restart_query(query: &str) -> Option<&'static str> {
    let target = GraphTarget::parse(query, 4)?;
    Some(GRAPH_COMMANDS[target.kind].0)
}

#[derive(Default)]
pub struct Workflow {
    pub locale: crate::settings::Locale,
    scope: Option<(u64, String)>,
    graph_history: GraphHistory,
    pub section: Section,
    pub editor: editor::Editor,
    pub search_result: Option<Value>,
    pub browse_error: Option<String>,
    pub chat_list: Option<Value>,
    pub chat_current: Option<Value>,
    pub chat_id: String,
    pub chat_draft: String,
    pub chat_follow_up: bool,
    pub chat_notice: Option<String>,
    pub test_task_id: String,
    pub test_command_id: String,
    pub test_receipt: Option<Value>,
    pub tasks: Vec<Choice>,
    pub handoffs: Vec<Choice>,
    pub tasks_loaded: bool,
    pub handoffs_loaded: bool,
    pub tasks_incomplete: bool,
    pub handoffs_incomplete: bool,
    pub task_query: String,
    pub task_offset: i64,
    pub task_back: Vec<i64>,
    pub task_next: Option<i64>,
    pub task_selection: Option<String>,
    pub handoff_selection: Option<String>,
    pub historical: bool,
    pub export_preview: Option<ExportPreview>,
    pub resume_preview: Option<ResumePreview>,
    pub export_outcome: Option<Outcome>,
    pub resume_outcome: Option<Outcome>,
    pub notice: Option<String>,
    pub preflight: Option<Value>,
    export_pending: Option<(String, bool)>,
    resume_pending: Option<String>,
    tasks_pending: Option<i64>,
    export_ids: BTreeMap<String, String>,
    resume_ids: BTreeMap<String, String>,
}

fn nonempty(value: &Value) -> Option<&str> {
    value.as_str().filter(|text| !text.trim().is_empty())
}

fn digest(value: &Value, allow_empty: bool) -> Option<&str> {
    value.as_str().filter(|text| {
        (allow_empty && text.is_empty())
            || (text.len() == 64
                && text
                    .bytes()
                    .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()))
    })
}

fn identifier(prefix: &str) -> String {
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    format!(
        "{prefix}-{nanos:x}-{:x}-{:x}",
        std::process::id(),
        COUNTER.fetch_add(1, Ordering::Relaxed)
    )
}

pub fn private_chat_id() -> String { identifier("chat") }
pub fn private_chat_operation_id() -> String { identifier("chat-op") }

/// CLI operator responses are wrapped; a report is never proof of success by itself.
fn report(value: &Value) -> (&Value, bool) {
    if value.get("report").is_some() {
        (
            &value["report"],
            value["success"] == true && value["exit_code"] == 0,
        )
    } else {
        (value, value["success"] == true)
    }
}

fn explanation(value: &Value, fallback: &str) -> String {
    nonempty(&value["error"])
        .or_else(|| nonempty(&value["detail"]))
        .or_else(|| nonempty(&value["message"]))
        .unwrap_or(fallback)
        .chars()
        .take(1000)
        .collect()
}

impl Workflow {
    pub fn ensure_scope(&mut self, scope_id: u64, root: &str) {
        if self
            .scope
            .as_ref()
            .is_none_or(|(scope, path)| *scope != scope_id || path != root)
        {
            *self = Self {
                scope: Some((scope_id, root.to_owned())),
                ..Self::default()
            };
        }
    }

    /// Record only at Desktop's actual accepted request-ID assignment.
    pub fn record_graph_request(&mut self, scope_id: u64, view_id: u64, root: &str,
                                request_id: u64, payload: &Value) {
        if payload["op"] != "operator_run" {
            return;
        }
        let args = &payload["args"];
        let name = args["name"].as_str();
        if !matches!(name, Some("Knowledge query" | "Knowledge catalog")) {
            return;
        }
        self.ensure_scope(scope_id, root);
        let target = if name == Some("Knowledge query") && args["root"].as_str() == Some(root) {
            let fields = &args["fields"];
            let limit = fields["limit"].as_str().and_then(|value| value.parse::<i64>().ok());
            let limit = if fields.get("limit").is_none() || fields["limit"] == "" { Some(4) } else { limit };
            fields["query"].as_str().zip(limit).and_then(|(query, limit)| GraphTarget::parse(query, limit))
        } else {
            None
        };
        self.graph_history.record(view_id, request_id, target);
    }

    /// The caller has already checked response request, scope and view.
    pub fn observe_graph_query(&mut self, scope_id: u64, view_id: u64, root: &str,
                               request_id: u64, value: &Value) {
        if self.scope.as_ref().is_none_or(|(scope, path)| *scope != scope_id || path != root) {
            return;
        }
        let (body, successful) = report(value);
        self.graph_history.observe(view_id, request_id, body, successful);
    }

    pub fn graph_previous(&self, scope_id: u64, view_id: u64, root: &str, query: &str,
                          draft: &Value) -> Option<(String, i64)> {
        if self.scope.as_ref().is_none_or(|(scope, path)| *scope != scope_id || path != root) {
            return None;
        }
        self.graph_history.previous(view_id, query, draft)
    }

    pub fn select_task(&mut self, id: &str) {
        if self.tasks.iter().any(|task| task.id == id) && self.task_selection.as_deref() != Some(id)
        {
            self.task_selection = Some(id.to_owned());
            self.export_preview = None;
            self.export_pending = None;
            self.export_outcome = None;
        }
    }

    pub fn select_handoff(&mut self, id: &str) {
        if self.handoffs.iter().any(|handoff| handoff.id == id)
            && self.handoff_selection.as_deref() != Some(id)
        {
            self.handoff_selection = Some(id.to_owned());
            self.resume_preview = None;
            self.resume_pending = None;
            self.resume_outcome = None;
        }
    }

    pub fn set_historical(&mut self, historical: bool) {
        if self.historical != historical {
            self.historical = historical;
            self.export_preview = None;
            self.export_pending = None;
        }
    }

    pub fn task_page(&mut self, root: &str, offset: i64) -> Value {
        self.tasks_pending = Some(offset);
        json!({"root": root, "offset": offset, "limit": 100, "status": "", "query": self.task_query,
            "include_counts": false})
    }

    pub fn begin_export_preview(&mut self) -> Option<Value> {
        let id = self.task_selection.as_ref()?;
        if !self.tasks.iter().any(|task| &task.id == id) {
            return None;
        }
        self.export_pending = Some((id.clone(), self.historical));
        self.export_preview = None;
        self.export_outcome = None;
        self.notice = None;
        Some(json!({"task-id": id, "include-historical-verification": self.historical}))
    }

    pub fn begin_resume_preview(&mut self) -> Option<Value> {
        let id = self.handoff_selection.as_ref()?;
        if !self.handoffs.iter().any(|handoff| &handoff.id == id) {
            return None;
        }
        self.resume_pending = Some(id.clone());
        self.resume_preview = None;
        self.resume_outcome = None;
        self.notice = None;
        Some(json!({"handoff-id": id}))
    }

    pub fn export_fields(&self) -> Option<Value> {
        let preview = self.export_preview.as_ref()?;
        if preview.applied
            || self.task_selection.as_deref() != Some(&preview.task_id)
            || self.historical != preview.historical
        {
            return None;
        }
        Some(
            json!({"task-id": preview.task_id, "expected-revision": preview.revision,
            "preview-digest": preview.digest, "operation-id": preview.operation_id,
            "include-historical-verification": preview.historical}),
        )
    }

    pub fn resume_fields(&self) -> Option<Value> {
        let preview = self.resume_preview.as_ref()?;
        if preview.applied
            || !preview.allowed
            || self.handoff_selection.as_deref() != Some(&preview.handoff_id)
        {
            return None;
        }
        Some(
            json!({"handoff-id": preview.handoff_id, "task-id": preview.task_id,
            "expected-revision": preview.revision, "preview-digest": preview.digest}),
        )
    }

    pub fn resumed_task_id(&self) -> Option<&str> {
        self.resume_preview
            .as_ref()
            .map(|preview| preview.task_id.as_str())
    }

    /// Called only after Desktop's request, scope, and view fences have accepted a response.
    pub fn observe(&mut self, scope_id: u64, root: &str, label: &str, value: &Value) {
        self.ensure_scope(scope_id, root);
        self.editor.observe(label, value);
        let (body, successful) = report(value);
        match label {
            "Inspect business test receipt" => {
                self.test_receipt = successful.then(|| body.clone());
            }
            "Private chat list" | "Private chat get" | "Private chat ask" | "Private chat delete" => {
                if !successful {
                    self.chat_notice = Some(explanation(body, "Private conversation unavailable"));
                } else {
                    self.chat_notice = None;
                    match label {
                        "Private chat list" => self.chat_list = Some(body["chats"].clone()),
                        "Private chat get" => {
                            self.chat_current = body.get("chat").filter(|v| v.is_object()).cloned();
                            self.chat_id = self.chat_current.as_ref()
                                .and_then(|chat| chat["id"].as_str()).unwrap_or_default().into();
                        }
                        "Private chat ask" => {
                            self.chat_current = body.get("chat").filter(|v| v.is_object()).cloned();
                            self.chat_draft.clear();
                            self.chat_list = None;
                        }
                        "Private chat delete" => {
                            self.chat_current = None;
                            self.chat_id.clear();
                            self.chat_list = None;
                        }
                        _ => {}
                    }
                }
            }
            "Knowledge query" => {
                if body["success"] == false || !body["records"].is_array() {
                    self.fail_browse(
                        nonempty(&body["error"]).or_else(|| nonempty(&body["message"])),
                    );
                } else {
                    self.browse_error = None;
                    self.editor.observe_search(body);
                    self.search_result = Some(body.clone());
                }
            }
            "Knowledge catalog" => {
                self.search_result = None;
                self.editor.clear_search();
                if body["success"] == false
                    || !body["records"].is_array()
                    || nonempty(&body["project_id"]).is_none()
                {
                    self.fail_browse(
                        nonempty(&body["error"]).or_else(|| nonempty(&body["message"])),
                    );
                } else {
                    self.browse_error = None;
                }
            }
            TASKS_LABEL => self.observe_tasks(body, successful),
            "List task handoffs" => {
                let Some(rows) = body["handoffs"].as_array() else {
                    self.notice = Some(explanation(
                        body,
                        translations::text(
                            self.locale,
                            "Handoffs could not be loaded. Refresh to try again.",
                        ),
                    ));
                    return;
                };
                // A bounded inventory can be incomplete and still contain useful reviewed choices.
                self.handoffs = rows
                    .iter()
                    .take(64)
                    .filter_map(|row| {
                        nonempty(&row["origin_task_id"])?;
                        digest(&row["revision"], false)?;
                        Some(Choice {
                            id: nonempty(&row["id"])?.to_owned(),
                            title: nonempty(&row["goal"])?.to_owned(),
                            status: nonempty(&row["historical_status"])
                                .unwrap_or("Unknown")
                                .to_owned(),
                            detail: row.clone(),
                        })
                    })
                    .collect();
                self.handoffs_loaded = true;
                self.handoffs_incomplete =
                    !successful || body["complete"] != true || self.handoffs.len() != rows.len();
                if self
                    .handoff_selection
                    .as_ref()
                    .is_some_and(|id| !self.handoffs.iter().any(|row| &row.id == id))
                {
                    self.handoff_selection = None;
                    self.resume_preview = None;
                }
                self.notice = None;
            }
            "Handoff preflight" => self.preflight = Some(body.clone()),
            "Handoff export preview" => self.observe_export(body, successful),
            "Handoff resume preview" => self.observe_resume(body, successful),
            "Handoff export apply" => {
                let confirmed = successful
                    && body["success"] == true
                    && self
                        .export_preview
                        .as_ref()
                        .is_some_and(|preview| body["handoff_id"] == preview.handoff_id);
                if let Some(preview) = &mut self.export_preview {
                    preview.applied = true;
                }
                self.export_outcome = Some(Outcome {
                    confirmed,
                    message: if confirmed {
                        translations::text(self.locale, "Handoff published. Refresh shared handoffs to see it in this checkout.")
                            .into()
                    } else {
                        explanation(body, translations::text(self.locale, "Publication was not confirmed. Refresh the inventory and preview the current task before retrying."))
                    },
                    detail: body.clone(),
                });
            }
            "Handoff resume apply" | RESUMED_TASK_LABEL => {
                let confirmed = successful
                    && body["success"] == true
                    && self
                        .resume_preview
                        .as_ref()
                        .is_some_and(|preview| body["task"]["task_id"] == preview.task_id);
                if let Some(preview) = &mut self.resume_preview {
                    preview.applied = true;
                }
                self.resume_outcome = Some(Outcome {
                    confirmed,
                    message: if confirmed && label == RESUMED_TASK_LABEL {
                        let mut message = translations::text(
                            self.locale,
                            "Created task checked in this repository.",
                        )
                        .to_owned();
                        if let Some(goal) = nonempty(&body["task"]["contract"]["goal"])
                            .or_else(|| nonempty(&body["task"]["goal"]))
                        {
                            message.push_str(&format!(
                                "\n{}: {goal}",
                                translations::text(self.locale, "Goal")
                            ));
                        }
                        let status = nonempty(&body["task"]["status"])
                            .map(|status| crate::views::task_state_label(self.locale, status))
                            .unwrap_or_else(|| {
                                translations::text(self.locale, "Not reported").into()
                            });
                        message.push_str(&format!(
                            "\n{}: {status}.",
                            translations::text(self.locale, "Current state")
                        ));
                        message
                    } else if confirmed {
                        translations::text(self.locale, "New task is ready. Its acceptance criteria must be verified in this checkout.").into()
                    } else if label == RESUMED_TASK_LABEL {
                        explanation(body, translations::text(self.locale, "The created task could not be confirmed. Its identity is retained; check again before retrying creation."))
                    } else {
                        explanation(body, translations::text(self.locale, "Task creation was not confirmed. Check the created task before retrying; its identity is retained."))
                    },
                    detail: body.clone(),
                });
            }
            _ => {}
        }
    }

    pub fn observe_error(&mut self, scope_id: u64, root: &str, label: &str, message: &str) {
        self.ensure_scope(scope_id, root);
        self.editor.observe_error(label, message);
        match label {
            "Knowledge query" | "Knowledge catalog" => self.fail_browse(Some(message)),
            "Handoff export apply" => {
                if let Some(preview) = &mut self.export_preview {
                    preview.applied = true;
                }
                self.export_outcome = Some(Outcome { confirmed: false,
                    message: translations::text(self.locale, "Publication outcome is unknown. Refresh shared handoffs before reviewing another attempt.").into(),
                    detail: json!({"error": message}), });
            }
            "Handoff resume apply" | RESUMED_TASK_LABEL => {
                if let Some(preview) = &mut self.resume_preview {
                    preview.applied = true;
                }
                self.resume_outcome = Some(Outcome {
                    confirmed: false,
                    message: if label == RESUMED_TASK_LABEL {
                        translations::text(self.locale, "The created task could not be checked. Its identity is retained; try the check again.").into()
                    } else {
                        translations::text(self.locale, "Task creation outcome is unknown. Check the created task; a retry keeps the same task identity.").into()
                    },
                    detail: json!({"error": message}),
                });
            }
            TASKS_LABEL
            | "List task handoffs"
            | "Handoff preflight"
            | "Handoff export preview"
            | "Handoff resume preview" => {
                self.notice = Some(message.chars().take(1000).collect());
                if label == "Handoff export preview" {
                    self.export_pending = None;
                    self.export_preview = None;
                }
                if label == "Handoff resume preview" {
                    self.resume_pending = None;
                    self.resume_preview = None;
                }
            }
            _ => {}
        }
    }

    fn fail_browse(&mut self, message: Option<&str>) {
        self.graph_history = GraphHistory::default();
        self.search_result = None;
        self.editor.clear_search();
        self.browse_error = Some(message.unwrap_or_default().chars().take(1000).collect());
    }

    fn observe_tasks(&mut self, body: &Value, successful: bool) {
        let expected_offset = self.tasks_pending.take();
        let Some(rows) = body["tasks"].as_array().filter(|_| {
            successful
                && body["success"] == true
                && expected_offset.is_some()
                && body["offset"].as_i64() == expected_offset
        }) else {
            self.notice = Some(explanation(
                body,
                translations::text(
                    self.locale,
                    "Tasks could not be loaded. Refresh to try again.",
                ),
            ));
            return;
        };
        self.tasks = rows
            .iter()
            .take(100)
            .filter_map(|row| {
                Some(Choice {
                    id: nonempty(&row["task_id"])?.to_owned(),
                    title: nonempty(&row["contract"]["goal"])
                        .or_else(|| nonempty(&row["goal"]))?
                        .to_owned(),
                    status: nonempty(&row["status"]).unwrap_or("Unknown").to_owned(),
                    detail: row.clone(),
                })
            })
            .collect();
        self.task_offset = expected_offset.unwrap_or_default();
        self.task_next = body["next_offset"]
            .as_i64()
            .filter(|next| body["has_more"] == true && *next > self.task_offset);
        self.tasks_incomplete = body["query_truncated"] == true
            || rows.len() != self.tasks.len()
            || (body["has_more"] == true && self.task_next.is_none());
        self.tasks_loaded = true;
        self.notice = None;
        if self
            .task_selection
            .as_ref()
            .is_some_and(|id| !self.tasks.iter().any(|row| &row.id == id))
        {
            self.task_selection = None;
            self.export_preview = None;
        }
    }

    fn observe_export(&mut self, body: &Value, successful: bool) {
        let Some((task_id, historical)) = self.export_pending.take() else {
            return;
        };
        if self.task_selection.as_deref() != Some(&task_id) || self.historical != historical {
            return;
        }
        let record = &body["record"];
        let correct_task = record["payload"]["origin_task_id"] == task_id
            || record["payload"]["previous_attempt"]["attempt_id"] == task_id;
        let valid =
            successful && body["preview"] == true && record["kind"] == "handoff" && correct_task;
        let parsed = digest(&body["expected_revision"], true)
            .zip(digest(&body["preview_digest"], false))
            .zip(nonempty(&record["id"]));
        let Some(((revision, digest), handoff_id)) = parsed.filter(|_| valid) else {
            self.notice = Some(explanation(
                body,
                translations::text(self.locale, "Export preview is unavailable or does not match the selected task. Preview again."),
            ));
            return;
        };
        let key = format!("{task_id}:{historical}:{revision}:{digest}");
        let operation_id = self
            .export_ids
            .entry(key)
            .or_insert_with(|| identifier("desktop-export"))
            .clone();
        self.export_preview = Some(ExportPreview {
            task_id,
            handoff_id: handoff_id.to_owned(),
            revision: revision.to_owned(),
            digest: digest.to_owned(),
            operation_id,
            historical,
            record: record.clone(),
            applied: false,
        });
    }

    fn observe_resume(&mut self, body: &Value, successful: bool) {
        let Some(handoff_id) = self.resume_pending.take() else {
            return;
        };
        if self.handoff_selection.as_deref() != Some(&handoff_id) {
            return;
        }
        let selected = self.handoffs.iter().find(|row| row.id == handoff_id);
        let correct_origin =
            selected.is_some_and(|row| body["origin_task_id"] == row.detail["origin_task_id"]);
        let parsed = digest(&body["revision"], false).zip(digest(&body["preview_digest"], false));
        // A dependency-blocked preview is useful to explain readiness, but cannot arm Apply.
        let Some((revision, digest)) = parsed.filter(|_| {
            body["preview"] == true
                && correct_origin
                && body["contract"].is_object()
                && body["resume_allowed"].is_boolean()
        }) else {
            self.notice = Some(explanation(body, translations::text(self.locale, "Resume preview is unavailable or does not match the selected handoff. Refresh and preview again.")));
            return;
        };
        let key = format!("{handoff_id}:{revision}");
        let task_id = self
            .resume_ids
            .entry(key)
            .or_insert_with(|| identifier("desktop-resume"))
            .clone();
        self.resume_preview = Some(ResumePreview {
            handoff_id,
            revision: revision.to_owned(),
            digest: digest.to_owned(),
            task_id,
            allowed: successful && body["resume_allowed"] == true,
            detail: body.clone(),
            applied: false,
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const HASH: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const OTHER_HASH: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";

    fn wrapped(value: Value, success: bool) -> Value {
        json!({"success": success, "exit_code": if success { 0 } else { 1 }, "report": value})
    }

    fn populated() -> Workflow {
        let mut state = Workflow::default();
        state.ensure_scope(3, "/project");
        state.task_page("/project", 0);
        state.observe(
            3,
            "/project",
            TASKS_LABEL,
            &json!({"success":true, "offset":0, "limit":100,
            "next_offset":2, "has_more":false, "tasks":[
                {"task_id":"task-a", "contract":{"goal":"First task"}, "status":"active"},
                {"task_id":"task-b", "contract":{"goal":"Second task"}, "status":"blocked"}]}),
        );
        state.observe(
            3,
            "/project",
            "List task handoffs",
            &wrapped(
                json!({"complete":true,
            "handoffs":[{"id":"handoff-a", "origin_task_id":"task-a", "revision":HASH,
                "goal":"First task", "historical_status":"active"}]}),
                true,
            ),
        );
        state.select_task("task-a");
        state.select_handoff("handoff-a");
        state
    }

    fn export() -> Value {
        wrapped(
            json!({"preview":true, "expected_revision":"", "preview_digest":HASH,
            "record":{"kind":"handoff", "id":"handoff-a", "payload":{"origin_task_id":"task-a"}}}),
            true,
        )
    }

    fn resume(allowed: bool) -> Value {
        wrapped(
            json!({"preview":true, "revision":HASH, "preview_digest":OTHER_HASH,
            "contract":{"goal":"First task"}, "origin_task_id":"task-a", "resume_allowed":allowed}),
            allowed,
        )
    }

    #[test]
    fn duplicate_choice_labels_use_non_identifying_ordinals() {
        let choice = |id: &str, title: &str, status: &str| Choice {
            id: id.into(),
            title: title.into(),
            status: status.into(),
            detail: json!({}),
        };
        let choices = vec![
            choice("task-A12345678", "Same goal", "active"),
            choice("task-B12345678", "Same goal", "active"),
            choice("task-blocked", "Same goal", "blocked"),
            choice("task-other", "Another goal", "active"),
        ];
        let labels = choice_labels(&choices, "");
        assert_eq!(
            labels,
            [
                "Same goal · active · option 1 of 2",
                "Same goal · active · option 2 of 2",
                "Same goal · blocked",
                "Another goal · active",
            ]
        );
        let reversed: Vec<_> = choices.iter().rev().cloned().collect();
        assert_eq!(
            choice_labels(&reversed, "")[2],
            "Same goal · active · option 1 of 2"
        );
        let historical = choice_labels(&choices, "previously ");
        assert_eq!(
            historical[0],
            "Same goal · previously active · option 1 of 2"
        );
        assert_eq!(
            historical[1],
            "Same goal · previously active · option 2 of 2"
        );
        assert_eq!(historical[2], "Same goal · previously blocked");

        // A full short identity must not force a longer identity to show the same suffix.
        let short = choice("12345678", "Same goal", "active");
        let long = choice("task-X12345678", "Same goal", "active");
        assert_eq!(
            choice_labels(&[short, long], ""),
            [
                "Same goal · active · option 1 of 2",
                "Same goal · active · option 2 of 2",
            ]
        );
        // Repeated inventory entries for one identity do not represent distinct choices.
        assert_eq!(
            choice_labels(&[choices[0].clone(), choices[0].clone()], ""),
            ["Same goal · active", "Same goal · active",]
        );
    }

    #[test]
    fn first_export_preserves_empty_create_revision_and_generates_stable_receipt() {
        let mut state = populated();
        state.begin_export_preview().unwrap();
        state.observe(3, "/project", "Handoff export preview", &export());
        let fields = state.export_fields().unwrap();
        assert_eq!(fields["expected-revision"], "");
        assert_eq!(fields["task-id"], "task-a");
        assert_eq!(fields["preview-digest"], HASH);
        assert!(fields["operation-id"]
            .as_str()
            .unwrap()
            .starts_with("desktop-export-"));
        state.begin_export_preview().unwrap();
        state.observe(3, "/project", "Handoff export preview", &export());
        assert_eq!(fields, state.export_fields().unwrap());
    }

    #[test]
    fn late_or_unrelated_preview_cannot_authorize_another_selection() {
        let mut state = populated();
        state.begin_export_preview().unwrap();
        state.select_task("task-b");
        state.observe(3, "/project", "Handoff export preview", &export());
        assert!(state.export_fields().is_none());
        state.begin_export_preview().unwrap();
        state.observe(3, "/project", "Handoff export preview", &export());
        assert!(state.export_fields().is_none());
    }

    #[test]
    fn changing_historical_content_invalidates_review() {
        let mut state = populated();
        state.begin_export_preview().unwrap();
        state.observe(3, "/project", "Handoff export preview", &export());
        state.set_historical(true);
        assert!(state.export_fields().is_none());
    }

    #[test]
    fn malformed_or_failed_preview_never_arms_a_write() {
        let mut state = populated();
        for value in [
            wrapped(export()["report"].clone(), false),
            wrapped(
                json!({"preview":true,"record":export()["report"]["record"],
                "preview_digest":HASH,"expected_revision":"stale"}),
                true,
            ),
        ] {
            state.begin_export_preview().unwrap();
            state.observe(3, "/project", "Handoff export preview", &value);
            assert!(state.export_fields().is_none());
        }
    }

    #[test]
    fn scopes_clear_records_selection_and_reviewed_receipts() {
        let mut state = populated();
        state.begin_export_preview().unwrap();
        state.observe(3, "/project", "Handoff export preview", &export());
        state.ensure_scope(3, "/project");
        assert!(state.export_fields().is_some());
        state.ensure_scope(4, "/other");
        assert!(state.export_fields().is_none());
        assert!(state.tasks.is_empty());
        assert!(state.handoffs.is_empty());
    }

    #[test]
    fn blocked_dependency_preview_is_readable_but_never_applies() {
        let mut state = populated();
        state.begin_resume_preview().unwrap();
        state.observe(3, "/project", "Handoff resume preview", &resume(false));
        assert!(state.resume_preview.is_some());
        assert!(state.resume_fields().is_none());
    }

    #[test]
    fn uncertain_resume_keeps_identity_and_requires_current_preview() {
        let mut state = populated();
        state.begin_resume_preview().unwrap();
        state.observe(3, "/project", "Handoff resume preview", &resume(true));
        let fields = state.resume_fields().unwrap();
        state.observe_error(
            3,
            "/project",
            "Handoff resume apply",
            "Transport interrupted",
        );
        assert!(state.resume_fields().is_none());
        assert!(!state.resume_outcome.as_ref().unwrap().confirmed);
        state.begin_resume_preview().unwrap();
        state.observe(3, "/project", "Handoff resume preview", &resume(true));
        assert_eq!(fields["task-id"], state.resume_fields().unwrap()["task-id"]);
    }

    #[test]
    fn only_exact_created_task_confirms_resume() {
        let mut state = populated();
        state.begin_resume_preview().unwrap();
        state.observe(3, "/project", "Handoff resume preview", &resume(true));
        let task_id = state.resumed_task_id().unwrap().to_owned();
        state.observe(
            3,
            "/project",
            "Handoff resume apply",
            &wrapped(
                json!({"success":true,
            "task":{"task_id":"another-task"}}),
                true,
            ),
        );
        assert!(!state.resume_outcome.as_ref().unwrap().confirmed);
        state.observe(
            3,
            "/project",
            RESUMED_TASK_LABEL,
            &json!({"success":true,"task":{"task_id":task_id}}),
        );
        assert!(state.resume_outcome.as_ref().unwrap().confirmed);
        assert!(state
            .resume_outcome
            .as_ref()
            .unwrap()
            .message
            .contains("Created task checked"));
        assert!(state
            .resume_outcome
            .as_ref()
            .unwrap()
            .message
            .contains("Current state: Not reported."));
        state.observe_error(3, "/project", RESUMED_TASK_LABEL, "Task read timed out");
        assert!(!state.resume_outcome.as_ref().unwrap().confirmed);
        assert!(state
            .resume_outcome
            .as_ref()
            .unwrap()
            .message
            .contains("could not be checked"));
        assert!(!state
            .resume_outcome
            .as_ref()
            .unwrap()
            .message
            .contains("Task creation outcome is unknown"));
        assert_eq!(state.resumed_task_id(), Some(task_id.as_str()));
    }

    #[test]
    fn resumed_task_summary_localizes_known_status() {
        let mut state = populated();
        state.locale = crate::settings::Locale::Czech;
        state.begin_resume_preview().unwrap();
        state.observe(3, "/project", "Handoff resume preview", &resume(true));
        let task_id = state.resumed_task_id().unwrap().to_owned();
        state.observe(
            3,
            "/project",
            RESUMED_TASK_LABEL,
            &json!({"success":true,"task":{"task_id":task_id,"status":"blocked"}}),
        );
        assert!(state
            .resume_outcome
            .as_ref()
            .unwrap()
            .message
            .contains("Aktuální stav: Blokováno."));
    }

    #[test]
    fn no_progress_task_pages_remain_explicitly_incomplete() {
        let mut state = populated();
        state.task_page("/project", 100);
        state.observe(
            3,
            "/project",
            TASKS_LABEL,
            &json!({"success":true, "offset":100,
            "tasks":[], "has_more":true,"next_offset":100}),
        );
        assert!(state.tasks_incomplete);
        assert!(state.task_next.is_none());
        assert!(state.task_selection.is_none());
    }

    #[test]
    fn generated_identifiers_are_unique_portable_and_bounded() {
        let first = identifier("desktop-resume");
        let second = identifier("desktop-resume");
        assert_ne!(first, second);
        assert!(first.len() <= 96);
        assert!(first
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-'));
    }
}

#[cfg(test)]
#[path = "knowledge_workflow_accessibility_tests.rs"]
mod accessibility_tests;

#[cfg(test)]
mod graph_history_tests {
    use super::*;

    const ROOT: &str = "/fixture-a";
    const PREFIX: &str = "business logic python calls";

    fn payload(query: &str, limit: i64, root: &str) -> Value {
        json!({"op":"operator_run","args":{"name":"Knowledge query","root":root,
            "fields":{"query":query,"limit":limit.to_string()},"confirmed":false}})
    }

    fn page(offset: u64, count: u64, total: u64, revision: &str) -> Value {
        let mut draft = json!({"status":"source_candidates","generation_method":"source_candidates",
            "epistemic_class":"source_observation","freshness":"matching_sources",
            "python_graph":{"scanned_files":1},"relationships":vec![json!({});count as usize],
            "claim_page":{"offset":offset,"count":count,"total":total,"revision":revision}});
        if offset > 0 {
            draft["previous_query"] = json!(format!("{PREFIX} page {} {revision}", offset.saturating_sub(count.max(1))));
        }
        if count > 0 && offset + count < total {
            draft["next_query"] = json!(format!("{PREFIX} page {} {revision}", offset + count));
        }
        json!({"success":true,"records":[],"query_mode":"business_logic_overview","business_logic_draft":draft})
    }

    fn accept(w: &mut Workflow, scope: u64, view: u64, root: &str, id: u64,
              query: &str, limit: i64, receipt: &Value) {
        w.record_graph_request(scope, view, root, id, &payload(query, limit, root));
        w.observe_graph_query(scope, view, root, id, receipt);
    }

    #[test]
    fn exact_graph_predecessor_uses_visited_offset_and_original_limit() {
        let mut w = Workflow::default();
        let rev = "a".repeat(64);
        let p0 = page(0, 3, 10, &rev);
        let p3 = page(3, 3, 10, &rev);
        let p6 = page(6, 2, 10, &rev);
        let q3 = format!("{PREFIX} page 3 {rev}");
        let q6 = format!("{PREFIX} page 6 {rev}");
        accept(&mut w, 1, 2, ROOT, 1, PREFIX, 8, &p0);
        accept(&mut w, 1, 2, ROOT, 2, &q3, 5, &p3);
        accept(&mut w, 1, 2, ROOT, 3, &q6, 2, &p6);
        // Current server count suggests offset 4; width V1 suggested 4 too.
        // But the actual preceding request began at 3 with limit 5.
        assert_eq!(p6["business_logic_draft"]["previous_query"], json!(format!("{PREFIX} page 4 {rev}")));
        let previous = w.graph_previous(1, 2, ROOT, &q6, &p6["business_logic_draft"]).unwrap();
        assert_eq!(previous, (q3.clone(), 5));
        accept(&mut w, 1, 2, ROOT, 4, &previous.0, previous.1, &p3);
        let previous = w.graph_previous(1, 2, ROOT, &q3, &p3["business_logic_draft"]).unwrap();
        assert_eq!(previous, (format!("{PREFIX} page 0 {rev}"), 8));
        accept(&mut w, 1, 2, ROOT, 5, &previous.0, previous.1, &p0);
        assert!(w.graph_previous(1, 2, ROOT, &previous.0, &p0["business_logic_draft"]).is_none());
    }

    #[test]
    fn manual_or_stale_graph_receipts_never_manufacture_history() {
        let mut w = Workflow::default();
        let rev = "b".repeat(64);
        let q3 = format!("{PREFIX} page 3 {rev}");
        let p0 = page(0, 3, 8, &rev);
        let p3 = page(3, 3, 8, &rev);
        accept(&mut w, 1, 2, ROOT, 1, &q3, 8, &p3);
        assert!(w.graph_previous(1, 2, ROOT, &q3, &p3["business_logic_draft"]).is_none());
        assert_eq!(graph_restart_query(&q3), Some(PREFIX));
        // A restarted first page establishes a new local visit.
        accept(&mut w, 1, 2, ROOT, 2, "Python volání obchodní logiky", 8, &p0);
        w.record_graph_request(1, 2, ROOT, 3, &payload(&q3, 8, ROOT));
        // Late IDs, other scopes and old views may not replace the pending visit.
        w.observe_graph_query(1, 2, ROOT, 2, &p0);
        w.observe_graph_query(2, 2, "/fixture-b", 3, &p3);
        w.observe_graph_query(1, 9, ROOT, 3, &p3);
        assert!(w.graph_previous(1, 2, ROOT, &q3, &p3["business_logic_draft"]).is_none());
        w.observe_graph_query(1, 2, ROOT, 3, &p3);
        assert_eq!(w.graph_previous(1, 2, ROOT, &q3, &p3["business_logic_draft"]),
                   Some((format!("{PREFIX} page 0 {rev}"), 8)));
        // A declined submission never calls record_graph_request: an unrelated
        // response with no matching pending request cannot replace history.
        w.observe_graph_query(1, 2, ROOT, 4, &p0);
        assert!(w.graph_previous(1, 2, ROOT, &q3, &p3["business_logic_draft"]).is_some());
        assert!(w.graph_previous(1, 9, ROOT, &q3, &p3["business_logic_draft"]).is_none());
        w.ensure_scope(2, "/fixture-b");
        w.ensure_scope(3, ROOT);
        w.observe_graph_query(1, 2, ROOT, 3, &p3);
        assert!(w.graph_previous(3, 2, ROOT, &q3, &p3["business_logic_draft"]).is_none());
    }

    #[test]
    fn graph_revision_drift_and_typed_receipt_mismatch_clear_navigation() {
        let mut w = Workflow::default();
        let rev = "c".repeat(64);
        let q3 = format!("{PREFIX} page 3 {rev}");
        let p0 = page(0, 3, 8, &rev);
        let p3 = page(3, 3, 8, &rev);
        accept(&mut w, 1, 2, ROOT, 1, PREFIX, 8, &p0);
        accept(&mut w, 1, 2, ROOT, 2, &q3, 8, &p3);
        let q6 = format!("{PREFIX} page 6 {rev}");
        for invalid in [
            page(6, 2, 8, &"d".repeat(64)),
            json!({"success":true,"records":[],"query_mode":"business_logic_overview",
                "business_logic_draft":{"status":"catalog_changed","restart_query":PREFIX}}),
            json!({"success":false,"records":[]}),
        ] {
            accept(&mut w, 1, 2, ROOT, 3, &q6, 8, &invalid);
            assert!(w.graph_previous(1, 2, ROOT, &q3, &p3["business_logic_draft"]).is_none());
            accept(&mut w, 1, 2, ROOT, 4, PREFIX, 8, &p0);
            accept(&mut w, 1, 2, ROOT, 5, &q3, 8, &p3);
        }
    }
}
