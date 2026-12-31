#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

mod activity_center;
mod contracts;
mod drafts;
mod execution;
mod feedback;
mod global_tasks;
mod global_scope;
mod global_operations;
#[cfg(test)]
mod global_visual_review;
mod architecture;
mod retrieval_review;
mod history;
mod i18n;
mod inspector;
mod inventory_prefetch;
mod knowledge_workflow;
mod log_workspace;
mod navigation;
mod observability;
mod observability_details;
mod plan_draft;
mod records;
mod refresh;
mod settings;
mod shell;
mod single_instance;
mod summary;
mod theme;
mod trace;
mod trace_workspace;
#[path = "i18n/main.rs"]
mod translations;
mod transport;
mod installed_verification;
mod tray;
mod views;
mod window;
mod window_geometry;
mod work_board;

use contracts::*;
use eframe::egui;
use inspector::{flatten, Row, MAX_ROWS};
use navigation::*;
use plan_draft::PlanDraft;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, VecDeque},
    path::PathBuf,
    sync::{mpsc, Arc, Mutex},
    thread,
    time::{Duration, Instant},
};
use transport::{Install, TransferProgress};

const PRICING_PROFILE_STORAGE_KEY: &str = "telemetry_pricing_profile";
const STARTUP_STORAGE_KEY: &str = "local-ai-hub.desktop.start-at-login";
const MAX_VIEW_CACHE_BYTES: usize = 8 * 1024 * 1024;

fn load_pricing_profile(storage: Option<&dyn eframe::Storage>) -> String {
    storage
        .and_then(|storage| storage.get_string(PRICING_PROFILE_STORAGE_KEY))
        .unwrap_or_default()
}

fn save_pricing_profile(storage: &mut dyn eframe::Storage, profile: &str) {
    storage.set_string(PRICING_PROFILE_STORAGE_KEY, profile.to_owned());
}

fn load_startup_preference(storage: Option<&dyn eframe::Storage>) -> bool {
    storage
        .and_then(|storage| storage.get_string(STARTUP_STORAGE_KEY))
        .as_deref()
        == Some("true")
}

fn save_startup_preference(storage: &mut dyn eframe::Storage, enabled: bool) {
    storage.set_string(STARTUP_STORAGE_KEY, enabled.to_string());
}

const MAINTENANCE: &[&str] = &[
    "Optimize databases",
    "Purge expired cache (7 days)",
    "Cleanup stale agent state",
    "Purge detailed traces",
    "Reset all statistics",
];
const MAINTENANCE_OPERATIONS: &[(&str, &str)] = &[
    ("Clean build/cache files", "Clean build/cache files"),
    (
        "Cleanup agent state and inspect ports",
        "Cleanup agent state and inspect ports",
    ),
    ("Optimize offline databases", "Optimize offline databases"),
];
const CLIENT_OPERATIONS: &[(&str, &str)] = &[
    ("Client status", "Client status"),
    ("Detect clients", "Detect client"),
    ("Preview instruction install", "Preview client instructions"),
    ("Install client instructions", "Inject client instructions"),
    ("Preview instruction removal", "Preview instruction removal"),
    ("Remove client instructions", "Remove client instructions"),
    ("Preview client configuration", "Preview client config"),
    ("Apply VS Code configuration", "Apply VS Code config"),
];
const AGENT_OPERATIONS: &[(&str, &str)] = &[
    ("Inspect agent storage", "Agent storage inventory"),
    ("Generate agent artifacts", "Generate agent artifacts"),
];
const KNOWLEDGE_QUERY_MAX_RESULTS: i64 = 8;
const KNOWLEDGE_OPERATIONS: &[&str] = &[
    "Knowledge catalog",
    "Private chat list",
        "Inspect business test receipt",
    "Private chat get",
    "Private chat ask",
    "Private chat delete",
    "Knowledge query",
    "Refresh project business logic",
    "Export project business logic",
    "Knowledge validate",
    "Knowledge audit",
    "Knowledge sync status",
    "Knowledge diff",
    "Knowledge impact",
    "Knowledge remediation preview",
    "Knowledge remediation apply",
    "Initialize knowledge",
    "Save knowledge record",
    "Review knowledge finding",
    "Knowledge batch preview",
    "Knowledge batch apply",
    "Knowledge batch recovery",
    "Rebuild knowledge projection",
    "List task handoffs",
    "Handoff preflight",
    "Handoff export preview",
    "Handoff export apply",
    "Handoff resume preview",
    "Handoff resume apply",
];
fn knowledge_preview_values<'a>(
    operation: &str,
    response: &'a Value,
) -> Option<(&'a str, Option<&'a str>)> {
    let response = if response.get("report").is_some() {
        if response["success"] != true || response["exit_code"].as_i64() != Some(0) {
            return None;
        }
        response.get("report")?
    } else {
        response
    };
    if !response["preview"].as_bool()? {
        return None;
    }
    if operation == "Handoff resume preview" && response["resume_allowed"] != true {
        return None;
    }
    let digest = response["preview_digest"].as_str()?.trim();
    if digest.is_empty() {
        return None;
    }
    let revision = match operation {
        "Knowledge batch preview" => None,
        "Handoff export preview" => Some(response["expected_revision"].as_str()?),
        "Handoff resume preview" => Some(response["revision"].as_str()?),
        _ => return None,
    };
    Some((digest, revision))
}
struct Pending {
    label: String,
    payload: Value,
}
#[derive(Clone)]
struct Completed {
    request_id: u64,
    scope_id: u64,
    view_id: u64,
    label: String,
    result: Result<Value, String>,
    probe: bool,
    live: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum OlderActivityPageState {
    More,
    Exhausted,
    Stalled,
    LocallyLimited,
}

fn older_activity_page_state(
    events: &[Value],
    oldest: Option<i64>,
    before: Option<i64>,
) -> OlderActivityPageState {
    if events.is_empty() {
        return OlderActivityPageState::Exhausted;
    }
    let Some(minimum_sequence) = events
        .iter()
        .filter_map(|event| event["seq"].as_i64())
        .min()
    else {
        return if before.is_some() {
            OlderActivityPageState::Stalled
        } else {
            OlderActivityPageState::More
        };
    };
    if oldest.is_some_and(|oldest| oldest >= minimum_sequence) {
        return OlderActivityPageState::Exhausted;
    }
    if before.is_some_and(|before| minimum_sequence >= before) {
        return OlderActivityPageState::Stalled;
    }
    OlderActivityPageState::More
}

fn older_activity_merged_page_state(
    page_state: OlderActivityPageState,
    previous_oldest: Option<i64>,
    retained_oldest: Option<i64>,
) -> OlderActivityPageState {
    if page_state == OlderActivityPageState::More
        && previous_oldest.is_some_and(|previous| {
            retained_oldest.map_or(true, |retained| retained >= previous)
        })
    {
        OlderActivityPageState::LocallyLimited
    } else {
        page_state
    }
}

fn should_preserve_live_record_detail(
    label: &str,
    current_view: &str,
    snapshot_view: &str,
    live: bool,
    mutating: bool,
    probe: bool,
    same_scope: bool,
    same_view: bool,
    has_record_detail: bool,
    response: &Value,
) -> bool {
    let requires_live_stream = matches!(label, "Activity" | "Agent event stream");
    if !matches!(label, "Activity" | "Agent event stream" | "Active requests")
        || current_view != label
        || snapshot_view != label
        || (requires_live_stream && !live)
        || mutating
        || probe
        || !same_scope
        || !same_view
        || !has_record_detail
        || response["success"] != true
        || response["permission_denied"] == true
        || response["authorized"] == false
        || response["permissions_available"] == false
        || response["telemetry_available"] == false
        || response["cursor_reset"] == true
        || response["replay_cursor_reset"] == true
    {
        return false;
    }
    let reset_control = response["controls"].as_array().is_some_and(|controls| {
        controls.iter().any(|control| {
            matches!(
                control["kind"].as_str(),
                Some("cursor_reset" | "replay_cursor_reset")
            )
        })
    });
    if reset_control {
        return false;
    }
    match label {
        "Activity" | "Agent event stream" => response["events"].is_array(),
        "Active requests" => records::records(label, response)
            .is_some_and(|table| table.present),
        _ => false,
    }
}

#[cfg(test)]
mod live_record_detail_tests {
    use super::should_preserve_live_record_detail;
    use serde_json::{json, Value};

    fn response(label: &str) -> Value {
        match label {
            "Activity" | "Agent event stream" => json!({"success":true,"events":[]}),
            "Active requests" => {
                json!({"success":true,"observability":{"active_requests":[]}})
            }
            _ => json!({"success":true}),
        }
    }

    fn preserve(label: &str, value: &Value) -> bool {
        should_preserve_live_record_detail(
            label,
            label,
            label,
            label != "Active requests",
            false,
            false,
            true,
            true,
            true,
            value,
        )
    }

    #[test]
    fn live_record_detail_survives_only_verified_same_view_reads() {
        for label in ["Activity", "Agent event stream", "Active requests"] {
            assert!(preserve(label, &response(label)), "valid {label} read");
        }

        assert!(!preserve("Requests", &response("Requests")));
        assert!(!should_preserve_live_record_detail(
            "Activity", "Agent event stream", "Activity", true, false, false, true, true, true,
            &response("Activity")
        ));
        assert!(!should_preserve_live_record_detail(
            "Activity", "Activity", "Other view", true, false, false, true, true, true,
            &response("Activity")
        ));
        assert!(!should_preserve_live_record_detail(
            "Activity", "Activity", "Activity", true, false, false, false, true, true,
            &response("Activity")
        ));
        assert!(!should_preserve_live_record_detail(
            "Activity", "Activity", "Activity", true, false, false, true, false, true,
            &response("Activity")
        ));
        assert!(!should_preserve_live_record_detail(
            "Activity", "Activity", "Activity", true, false, false, true, true, false,
            &response("Activity")
        ));

        for invalid in [
            json!({"success":false,"events":[]}),
            json!({"success":true}),
            json!({"success":true,"events":[],"telemetry_available":false}),
            json!({"success":true,"events":[],"authorized":false}),
            json!({"success":true,"events":[],"permission_denied":true}),
            json!({"success":true,"events":[],"permissions_available":false}),
            json!({"success":true,"events":[],"cursor_reset":true}),
            json!({"success":true,"events":[],"controls":[{"kind":"replay_cursor_reset"}]}),
        ] {
            assert!(!preserve("Activity", &invalid), "invalid response: {invalid}");
        }

        for (live, mutating, probe) in [(false, false, false), (true, true, false), (true, false, true)] {
            assert!(!should_preserve_live_record_detail(
                "Activity", "Activity", "Activity", live, mutating, probe, true, true, true,
                &response("Activity")
            ));
        }
    }
}

#[derive(Clone, Default)]
struct TaskFormState {
    goal: String,
    criteria: String,
    task_contract_revision: String,
    task_form_error: Option<String>,
    task_scope: String,
    task_non_goals: String,
    task_constraints: String,
    task_slo: String,
    task_session: String,
    task_risk: String,
    baseline: Option<Value>,
    lists: Option<drafts::TaskContractLists>,
}

#[derive(Clone)]
struct TaskSearchState {
    resume_editor: bool,
    offset: i64,
    back: Vec<i64>,
    limit: i64,
    status: String,
    query: String,
    history_cursor: i64,
}

#[derive(Clone)]
struct RequestHistoryPageAuthority {
    before: i64,
    limit: i64,
    search: String,
}

impl RequestHistoryPageAuthority {
    fn from_read_key(key: &str) -> Option<Self> {
        // The accepted operation key binds the actual adapter arguments;
        // the telemetry response itself does not echo the search.
        let args: Value = serde_json::from_str(key.strip_prefix("timeline_page:")?).ok()?;
        if args["event_type"] != "http" {
            return None;
        }
        let before = args["before"].as_i64().filter(|value| *value >= 0)?;
        let limit = args["limit"].as_i64().filter(|value| [50, 100, 250].contains(value))?;
        let search = args["search"].as_str().filter(|value| value.chars().count() <= 200)?;
        Some(Self { before, limit, search: search.to_owned() })
    }

    fn matches(&self, before: i64, limit: i64, search: &str) -> bool {
        self.before == before && self.limit == limit && self.search == search.trim()
    }
}

#[derive(Clone)]
struct TelemetryPageState {
    before: i64,
    back: Vec<i64>,
    limit: i64,
    request_history_authority: Option<RequestHistoryPageAuthority>,
}

#[derive(Clone)]
struct CachedView {
    snapshot: Option<Value>,
    inventory_loaded_at: Option<Instant>,
    response_error: Option<feedback::Failure>,
    snapshot_view: String,
    rows: Vec<Row>,
    visible: Vec<usize>,
    filter: String,
    detail: Option<usize>,
    record_detail: Option<Value>,
    raw_view: bool,
    reveal_trace: bool,
    live_telemetry_samples: Vec<summary::LiveTelemetrySample>,
    activity_after: i64,
    activity_events: Vec<Value>,
    activity_follow: bool,
    activity_older_exhausted: bool,
    activity_older_stalled: bool,
    activity_older_locally_limited: bool,
    activity_older_request_id: Option<u64>,
    activity_older_before: Option<i64>,
    activity_gap: Option<(i64, i64)>,
    activity_reset_from: Option<i64>,
    live_events: Vec<Value>,
    auto_live: bool,
    auto_log: bool,
    entity: String,
    reason: String,
    description: String,
    prompt: String,
    revision: String,
    settings_draft: settings::Draft,
    task_form: TaskFormState,
    task_search: Option<TaskSearchState>,
    telemetry_page: Option<TelemetryPageState>,
    plan_task: String,
    plan_execution_id: String,
    changes: views::changes::State,
    execution: views::execution::State,
    plan_draft: Option<PlanDraft>,
    status: String,
    status_locale: settings::Locale,
}

impl CachedView {
    fn estimated_bytes(&self) -> usize {
        fn json_bytes(value: &Value) -> usize {
            match value {
                Value::Null => 1,
                Value::Bool(_) | Value::Number(_) => 16,
                Value::String(text) => text.len(),
                Value::Array(values) => values.iter().map(json_bytes).sum(),
                Value::Object(values) => values
                    .iter()
                    .map(|(key, value)| key.len() + json_bytes(value))
                    .sum(),
            }
        }

        std::mem::size_of::<Self>()
            + self.snapshot.as_ref().map_or(0, json_bytes)
            + self
                .response_error
                .as_ref()
                .map_or(0, feedback::Failure::estimated_bytes)
            + self.record_detail.as_ref().map_or(0, json_bytes)
            + self.plan_task.len()
            + self.plan_execution_id.len()
            + self.changes.estimated_bytes()
            + self.execution.estimated_bytes()
            + self.plan_draft.as_ref().map_or(0, |draft| {
                serde_json::to_vec(&draft.original).map_or(0, |bytes| bytes.len())
                    + serde_json::to_vec(&draft.edited).map_or(0, |bytes| bytes.len())
            })
            + self.task_form.baseline.as_ref().map_or(0, json_bytes)
            + self.task_search.as_ref().map_or(0, |search| {
                search.query.len()
                    + search.status.len()
                    + search.back.len() * std::mem::size_of::<i64>()
            })
            + self
                .telemetry_page
                .as_ref()
                .map_or(0, |page| page.back.len() * std::mem::size_of::<i64>()
                    + page.request_history_authority.as_ref().map_or(0, |authority| authority.search.len()))
            + self.task_form.lists.as_ref().map_or(0, |lists| {
                json_bytes(&lists.observed_task)
                    + lists
                        .criteria
                        .iter()
                        .chain(&lists.non_goals)
                        .chain(&lists.constraints)
                        .map(String::len)
                        .sum::<usize>()
            })
            + [
                self.task_form.goal.as_str(),
                self.task_form.criteria.as_str(),
                self.task_form.task_contract_revision.as_str(),
                self.task_form.task_scope.as_str(),
                self.task_form.task_non_goals.as_str(),
                self.task_form.task_constraints.as_str(),
                self.task_form.task_slo.as_str(),
                self.task_form.task_session.as_str(),
                self.task_form.task_risk.as_str(),
            ]
            .iter()
            .map(|value| value.len())
            .sum::<usize>()
            + self
                .rows
                .iter()
                .map(|row| row.path.len() + row.value.len())
                .sum::<usize>()
            + self.visible.len() * std::mem::size_of::<usize>()
            + self
                .live_telemetry_samples
                .iter()
                .map(|sample| {
                    std::mem::size_of::<summary::LiveTelemetrySample>() + sample.scope.len()
                })
                .sum::<usize>()
            + self
                .activity_events
                .iter()
                .chain(&self.live_events)
                .map(json_bytes)
                .sum::<usize>()
            + [
                self.snapshot_view.as_str(),
                self.filter.as_str(),
                self.entity.as_str(),
                self.reason.as_str(),
                self.description.as_str(),
                self.prompt.as_str(),
                self.revision.as_str(),
                self.status.as_str(),
            ]
            .iter()
            .map(|value| value.len())
            .sum::<usize>()
    }
}
struct StoredVectorCoverageReceipt {
    scope_id: u64,
    request_id: u64,
    measurement: Value,
    // Preserve a prior verified measurement only within the same registry
    // owner. It does not become a successful result of a later failed read.
    last_verified: Option<(u64, Value)>,
}
struct RunningOperation {
    request_id: u64,
    scope_id: u64,
    key: String,
    conflict_scope: String,
    label: String,
    mutating: bool,
    lifecycle_restart: bool,
    receiver: mpsc::Receiver<Completed>,
}
fn request_operation_key(payload: &Value) -> (String, bool) {
    let operation = payload["op"].as_str().unwrap_or("unknown");
    let read = (operation == "operator_run" && payload["args"]["name"] == "Client status")
        || matches!(
        operation,
        "read"
            | "probe"
            | "event_stream"
            | "change_plan"
            | "execution_status"
            | "execution_plan"
            | "log_tail"
            | "log_sources"
            | "repair_priorities"
            | "swarm_page"
            | "swarm_detail"
            | "task_blackboard"
            | "daemon_status"
            | "timeline_page"
            | "activity_page"
            | "trace_page"
            | "trace_detail"
            | "trace_content"
            | "trace_metrics"
            | "task_page"
            | "architecture_graph"
            | "event_page"
            | "operator_catalog"
            | "memory_find"
            | "memory_get"
            | "task_gate"
            | "incident_record_preview"
            | "incident_list"
            | "incident_find"
            | "session_briefing"
            | "plans"
            | "plan_catalog"
            | "registered_operations"
            | "plan_board"
            | "plan_detail"
            | "plan_validate"
            | "worktrees"
            | "project_config"
            | "preprocess_vector_coverage"
            | "preprocess_business_progress"
            | "semaphores"
            | "update_status"
            | "vision_inspect"
            | "vision_artifact_list"
            | "recovery_journal_inventory"
            | "evaluation_report"
    ) || matches!(
        (operation, payload["args"]["action"].as_str()),
        ("task", Some("get"))
            | ("laya_curation", Some("list" | "get"))
            | ("async_job", Some("inventory" | "status" | "result"))
            | ("work_order", Some("inventory" | "status" | "get"))
            | ("instruction_manifest", Some("inspect"))
            | ("execution_knowledge_publication", Some("preview"))
    );
    let mutating = !read;
    let key = if operation == "change_transaction" && mutating {
        "mutation:git_transaction".into()
    } else if operation == "rag_route_action" && mutating {
        "mutation:rag_route_action".into()
    } else if operation == "task" && mutating {
        "mutation:agent_task".into()
    } else if operation.starts_with("execution_") && mutating {
        "mutation:execution".into()
    } else if mutating {
        format!("mutation:{operation}:{}", payload["args"]["action"])
    } else {
        format!("{operation}:{}", payload["args"])
    };
    (key, mutating)
}
fn operation_result_label(
    locale: settings::Locale,
    operation: Option<&str>,
    label: String,
) -> String {
    let operation = operation.or(match label.as_str() {
        "Trace content" => Some("trace_content"),
        "Vision captures" => Some("vision_artifact_list"),
        "Vision review" => Some("vision_review"),
        _ => None,
    });
    match operation {
        Some("laya_curation") => "Laya capture".into(),
        Some("trace_content") => translations::text(locale, "Trace content").into(),
        Some("preprocess_business_progress") => translations::text(locale, "Read cached business progress").into(),
        Some("vision_artifact_list") => translations::text(locale, "Vision captures").into(),
        Some("vision_review" | "vision_bundle_review") => {
            translations::text(locale, "Vision review").into()
        }
        Some("bundle_export") => "Export project".into(),
        Some("bundle_import") => "Import project".into(),
        Some("diagnostics_export") => "Export encrypted diagnostics".into(),
        None => match label.as_str() {
            "Operator catalog" => localized_view_label(locale, "Approved actions").into(),
            "Knowledge query" => translations::text(locale, "Knowledge query").into(),
            "Export project business logic" => translations::text(locale, "Export project business logic").into(),
            "Knowledge catalog" => translations::text(locale, "Knowledge catalog").into(),
            "Load the configured vision model" => {
                translations::text(locale, "Load the configured vision model").into()
            }
            knowledge_workflow::editor::PREVIEW => translations::text(locale, knowledge_workflow::editor::PREVIEW).into(),
            knowledge_workflow::editor::SAVE => translations::text(locale, knowledge_workflow::editor::SAVE).into(),
            knowledge_workflow::editor::RECOVER => translations::text(locale, knowledge_workflow::editor::RECOVER).into(),
            "Trace detail" => translations::text(locale, "Trace detail").into(),
            "Plans" => translations::text(locale, "Plans").into(),
            "Plan detail" => translations::text(locale, "Plan detail").into(),
            "Plan board" => translations::text(locale, "Plan board").into(),
            "Incident preview" => translations::text(locale, "Incident preview").into(),
            "Incident verification" => translations::text(locale, "Incident verification").into(),
            "Incidents" => translations::text(locale, "Incidents").into(),
            "Export project" => translations::text(locale, "Export project").into(),
            "Import project" => translations::text(locale, "Import project").into(),
            "Export encrypted diagnostics" => {
                translations::text(locale, "Export encrypted diagnostics").into()
            }
            _ => view_destination(&label)
                .map(|(page, view)| localized_view_label(locale, PAGES[page].1[view]).into())
                .unwrap_or(label),
        },
        _ => label,
    }
}

fn resident_vision_prepare_succeeded(operation_key: &str, value: &Value) -> bool {
    operation_key == "mutation:model_manage:prepare_resident_vision" && value["success"] == true
}

#[derive(Clone, Copy)]
enum GeneratedResponseStatus {
    DegradedHub,
    Failed,
    Completed,
    Received,
}

fn generated_response_status(
    locale: settings::Locale,
    label: &str,
    kind: GeneratedResponseStatus,
    display_capped: bool,
) -> String {
    let message = match kind {
        GeneratedResponseStatus::DegradedHub => {
            "degraded Hub state received — review the reported dependencies"
        }
        GeneratedResponseStatus::Failed => "operation failed — inspect details",
        GeneratedResponseStatus::Completed => "operation completed",
        GeneratedResponseStatus::Received => "response received",
    };
    let label = if matches!(kind, GeneratedResponseStatus::Completed) {
        "Load the configured vision model"
    } else {
        label
    };
    format!(
        "{}: {}{}",
        operation_result_label(locale, None, label.to_owned()),
        translations::text(locale, message),
        if display_capped {
            translations::text(locale, " (display capped)")
        } else {
            ""
        }
    )
}

fn relocalize_cached_response_status(
    status: &str,
    source_locale: settings::Locale,
    locale: settings::Locale,
    view: &str,
) -> Option<String> {
    if source_locale == locale {
        return None;
    }
    let response_labels = [
        Some(view),
        (view == "Trace index").then_some("Trace detail"),
        Some("Load the configured vision model"),
    ];
    for response_label in response_labels.into_iter().flatten() {
        for kind in [
            GeneratedResponseStatus::DegradedHub,
            GeneratedResponseStatus::Failed,
            GeneratedResponseStatus::Completed,
            GeneratedResponseStatus::Received,
        ] {
            for display_capped in [false, true] {
                if status
                    == generated_response_status(
                        source_locale,
                        response_label,
                        kind,
                        display_capped,
                    )
                {
                    return Some(generated_response_status(
                        locale,
                        response_label,
                        kind,
                        display_capped,
                    ));
                }
            }
        }
    }
    None
}

fn workspace_page_request(mut request: Value, offset: usize, query: &str) -> Value {
    request["args"]["limit"] = json!(100);
    request["args"]["offset"] = json!(offset);
    request["args"]["query"] = json!(query);
    request
}

fn identity_mismatch_status(locale: settings::Locale, label: &str) -> String {
    let label = operation_result_label(locale, None, label.to_owned());
    format!(
        "{label} {}",
        translations::text(locale, "response could not be matched; outcome unknown.")
    )
}

fn retained_result_status(
    locale: settings::Locale,
    label: &str,
    outcome: &str,
    previous_scope: bool,
) -> String {
    let label = operation_result_label(locale, None, label.to_owned());
    let outcome = match outcome {
        "has unknown outcome" => translations::text(locale, "has unknown outcome"),
        "completed successfully" => translations::text(locale, "completed successfully"),
        "returned a failure" => translations::text(locale, "returned a failure"),
        "returned a response" => translations::text(locale, "returned a response"),
        "failed" => translations::text(locale, "failed"),
        dynamic => dynamic,
    };
    if previous_scope {
        format!(
            "{label} {outcome} {}",
            translations::text(locale, "for a previous repository scope; result retained.")
        )
    } else {
        format!(
            "{label} {outcome} {}",
            translations::text(locale, "for a previous view; result retained.")
        )
    }
}

fn result_outcome_unknown(result: &Result<Value, String>) -> bool {
    match result {
        Ok(value) => value["outcome_unknown"] == true || value["error_type"] == "outcome_unknown",
        Err(error) => error.to_ascii_lowercase().contains("outcome unknown"),
    }
}

struct Desktop {
    install: Install,
    page: usize,
    view: usize,
    repo: String,
    project_config_revision: String,
    project_config_baseline: Option<Value>,
    project_config_exclude_paths: String,
    project_config_force_include_paths: String,
    project_config_model_profile: String,
    project_config_skip_phases: [bool; 3],
    project_config_text_extensions: String,
    project_config_binary_extensions: String,
    project_config_max_file_size_enabled: bool,
    project_config_max_file_size_bytes: u64,
    project_config_entry_points: String,
    project_config_pinned_context: String,
    project_status_filter: String,
    project_sort: String,
    project_group_worktrees: bool,
    project_page: usize,
    workspace_availability_filter: String,
    workspace_page_offset: usize,
    active_requests_offset: usize,
    active_requests_follow: bool,
    entity: String,
    reason: String,
    prompt: String,
    benchmark_operation: String,
    benchmark_model: String,
    benchmark_prompt: String,
    benchmark_template: String,
    benchmark_compare_prompt: String,
    benchmark_num_tokens: i64,
    benchmark_context_tokens: i64,
    benchmark_suite_name: String,
    prompt_eval_variables: String,
    evaluation_days: i64,
    evaluation_task_id: String,
    evaluation_cohort: String,
    evaluation_quality_pass: Option<bool>,
    evaluation_test_pass: Option<bool>,
    evaluation_duration_ms: i64,
    mode: String,
    start_at_login: bool,
    pending_start_at_login: Option<bool>,
    appearance: settings::Appearance,
    locale: settings::Locale,
    shell: shell::State,
    history: history::History,
    drafts: drafts::State,
    knowledge_workflow: knowledge_workflow::Workflow,
    settings_draft: settings::Draft,
    metrics_period: String,
    log_lines: i64,
    auto_log: bool,
    last_log: Instant,
    goal: String,
    criteria: String,
    task_contract_revision: String,
    task_form_error: Option<String>,
    task_form_baseline: Option<Value>,
    task_contract_lists: Option<drafts::TaskContractLists>,
    memory_key: String,
    memory_value: String,
    memory_scope: String,
    memory_kind: String,
    memory_scope_id: String,
    memory_record_id: String,
    memory_query: String,
    memory_search_key: String,
    memory_status: String,
    memory_limit: i64,
    lease_owner: String,
    release_worktree_id: String,
    task_scope: String,
    task_non_goals: String,
    task_constraints: String,
    task_slo: String,
    task_session: String,
    task_risk: String,
    incident_status: String,
    incident_query: String,
    incident_limit: i64,
    incident_operation_class: String,
    incident_error_class: String,
    incident_message: String,
    incident_root_cause: String,
    incident_verified_fix: String,
    incident_resolved: bool,
    incident_confidence: f64,
    plan_title: String,
    revision: String,
    plan_task: String,
    plan_execution_id: String,
    changes: views::changes::State,
    execution: views::execution::State,
    plan_draft: Option<PlanDraft>,
    // A verified alternative to a dirty draft, never restored from view history.
    plan_observed_draft: Option<PlanDraft>,
    parked_plan_drafts: VecDeque<PlanDraft>,
    description: String,
    archive_path: String,
    archive_index_observation: Option<(Instant, Value)>,
    pending_archive_result_auto_open: Option<(u64, u64, u64)>,
    semaphore: String,
    capacity: i64,
    semaphore_ttl_seconds: i64,
    semaphore_timeout: i64,
    trace_cursor: i64,
    trace_workspace: trace_workspace::State,
    logs: log_workspace::State,
    insights: observability_details::State,
    trace_offset: i64,
    trace_kind: String,
    trace_state: String,
    trace_query: String,
    trace_sort: String,
    trace_action: String,
    trace_request_id: String,
    trace_min_ms: i64,
    request_status: String,
    request_action: String,
    request_fields: records::RequestFields,
    request_period: String,
    request_sort: String,
    request_desc: bool,
    trace_before: i64,
    trace_content_field: String,
    trace_content_offset: i64,
    task_offset: i64,
    task_back: Vec<i64>,
    task_limit: i64,
    task_status: String,
    task_query: String,
    task_target: String,
    history_cursor: i64,
    telemetry_before: i64,
    telemetry_page_back: Vec<i64>,
    telemetry_limit: i64,
    request_history_page_authority: Option<RequestHistoryPageAuthority>,
    selected_pricing_profile: String,
    work_order_offset: i64,
    work_order_limit: i64,
    work_order_status: String,
    work_order_sort: String,
    work_order_descending: bool,
    async_job_offset: i64,
    async_job_limit: i64,
    async_job_state: String,
    async_job_action: String,
    async_job_since_seconds: i64,
    async_job_sort: String,
    async_job_descending: bool,
    recovery_journal_offset: i64,
    recovery_journal_limit: i64,
    recovery_journal_state: String,
    recovery_journal_action: String,
    recovery_journal_since_seconds: i64,
    endpoint_scope: String,
    endpoint_type: String,
    endpoint_sort: String,
    endpoint_desc: bool,
    activity_after: i64,
    recent_activity_period: String,
    activity_events: Vec<Value>,
    activity_follow: bool,
    activity_paused_through: Option<u64>,
    activity_older_exhausted: bool,
    activity_older_stalled: bool,
    activity_older_locally_limited: bool,
    activity_older_request_id: Option<u64>,
    activity_older_before: Option<i64>,
    activity_gap: Option<(i64, i64)>,
    activity_reset_from: Option<i64>,
    stream_id: String,
    event_cursor: i64,
    event_kind_filter: String,
    event_severity_filter: String,
    event_source_filter: String,
    live_events: Vec<Value>,
    auto_live: bool,
    last_live: Instant,
    plan_status: String,
    plan_query: String,
    plan_lifecycle: String,
    plan_limit: i64,
    plan_offset: i64,
    global_plan_registry_revision: Option<String>,
    global_plan_item_offset: i64,
    global_plan_item_revision: Option<String>,
    global_operation_offset: i64,
    global_operation_kind: String,
    global_operation_revision: Option<String>,
    global_operation_scope: Option<(i64, Option<i64>, String)>,
    plan_page_offsets: Vec<i64>,
    plan_request_query: String,
    plan_request_lifecycle: String,
    plan_request_limit: i64,
    board_plan_filter: String,
    board_compact: bool,
    board_filter: work_board::Filter,
    vision_path: String,
    vision_local: bool,
    vision_pixels: Option<Value>,
    vision_texture: Option<egui::TextureHandle>,
    vision_selected_bundle: Option<Value>,
    vision_page_cursor: Option<Value>,
    vision_cursor_back: Vec<Option<Value>>,
    filter: String,
    operator_catalog: Vec<Value>,
    operator_operation: String,
    operator_values: BTreeMap<String, Value>,
    client_name: String,
    install_agent_artifacts: bool,
    compression_model: String,
    compression_all_agents: bool,
    compression_staging_dir: String,
    knowledge_query: String,
    knowledge_base: String,
    knowledge_head: String,
    knowledge_paths: String,
    knowledge_finding: String,
    knowledge_subject: String,
    knowledge_reason: String,
    knowledge_task_id: String,
    knowledge_project_id: String,
    knowledge_mode: String,
    knowledge_record_file: String,
    knowledge_revision: String,
    knowledge_decision: String,
    knowledge_init_operation_id: String,
    knowledge_save_operation_id: String,
    knowledge_review_operation_id: String,
    knowledge_batch_operation_id: String,
    knowledge_preview_digest: String,
    knowledge_limit: i64,
    rows: Vec<Row>,
    snapshot: Option<Value>,
    resident_vision_prepare_result: Option<Value>,
    project_vector_coverage: BTreeMap<String, StoredVectorCoverageReceipt>,
    // Explicit, per-root cached business reads; never a primary inventory result.
    project_business_progress: BTreeMap<String, (u64, u64, u64, Option<Value>)>,
    response_error: Option<feedback::Failure>,
    snapshot_view: String,
    live_telemetry_samples: Vec<summary::LiveTelemetrySample>,
    raw_view: bool,
    reveal_trace: bool,
    record_detail: Option<Value>,
    visible: Vec<usize>,
    detail: Option<usize>,
    pending: Option<Pending>,
    busy: Option<String>,
    operations: Vec<RunningOperation>,
    #[cfg(test)]
    test_transport: Option<BTreeMap<u64, mpsc::Sender<Completed>>>,
    deferred_read_refresh: Option<refresh::DeferredReadRefresh>,
    background_results: BTreeMap<u64, Completed>,
    next_request_id: u64,
    scope_id: u64,
    view_id: u64,
    view_cache: VecDeque<(u64, String, CachedView)>,
    inventory_prefetch: inventory_prefetch::State,
    global_tasks: global_tasks::State,
    architecture: architecture::State,
    retrieval_review: retrieval_review::State,
    inventory_loaded_at: Option<Instant>,
    evicted_views: VecDeque<(u64, String)>,
    operation_views: BTreeMap<u64, u64>,
    latest_view_read: Option<(u64, u64, u64)>,
    status: String,
    transfer_progress: Arc<Mutex<BTreeMap<u64, TransferProgress>>>,
    service: Option<bool>,
    probe_failed: bool,
    health_probe_failures: u8,
    last_probe: Instant,
    auto_probe: bool,
    window_wake_health_check_due: bool,
    reconnect_refresh_due: bool,
    installation_open: bool,
    installation_prompted: bool,
    installation_error: Option<String>,
    root_input: String,
    python_input: String,
    config_input: String,
    tray: Option<tray::Runtime>,
    tray_status_warning: bool,
    hide_on_first_paint: bool,
    window_geometry: window_geometry::Recovery,
}
impl Desktop {
    #[cfg(test)]
    fn ready_for_test() -> Self {
        let mut app = Self::new();
        app.installation_open = false;
        app.installation_prompted = false;
        app.auto_probe = false;
        app.test_transport = Some(BTreeMap::new());
        app
    }

    fn new() -> Self {
        let install = Install::from_env();
        let installation_error = install.root_error();
        let installation_open = installation_error.is_some();
        Self {
            root_input: install.root.to_string_lossy().into_owned(),
            python_input: install.python.to_string_lossy().into_owned(),
            config_input: install
                .config
                .as_ref()
                .map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_default(),
            install,
            page: 0,
            view: 0,
            repo: String::new(),
            project_config_revision: String::new(),
            project_config_baseline: None,
            project_config_exclude_paths: String::new(),
            project_config_force_include_paths: String::new(),
            project_config_model_profile: "balanced".into(),
            project_config_skip_phases: [false; 3],
            project_config_text_extensions: String::new(),
            project_config_binary_extensions: String::new(),
            project_config_max_file_size_enabled: false,
            project_config_max_file_size_bytes: 1_048_576,
            project_config_entry_points: String::new(),
            project_config_pinned_context: String::new(),
            project_status_filter: "all".into(),
            project_sort: "priority".into(),
            project_group_worktrees: true,
            project_page: 0,
            workspace_availability_filter: String::new(),
            workspace_page_offset: 0,
            active_requests_offset: 0,
            active_requests_follow: true,
            entity: String::new(),
            reason: String::new(),
            prompt: String::new(),
            benchmark_operation: "Hardware benchmark".into(),
            benchmark_model: String::new(),
            benchmark_prompt: String::new(),
            benchmark_template: String::new(),
            benchmark_compare_prompt: String::new(),
            benchmark_num_tokens: 40,
            benchmark_context_tokens: 8192,
            benchmark_suite_name: "default".into(),
            prompt_eval_variables: "{}".into(),
            evaluation_days: 30,
            evaluation_task_id: String::new(),
            evaluation_cohort: "hub_on".into(),
            evaluation_quality_pass: None,
            evaluation_test_pass: None,
            evaluation_duration_ms: 0,
            mode: "active".into(),
            start_at_login: false,
            pending_start_at_login: None,
            appearance: settings::Appearance::System,
            locale: settings::Locale::English,
            shell: shell::State::default(),
            history: history::History::default(),
            drafts: drafts::State::default(),
            knowledge_workflow: knowledge_workflow::Workflow::default(),
            settings_draft: settings::Draft::default(),
            metrics_period: "process".into(),
            log_lines: 250,
            auto_log: false,
            last_log: Instant::now(),
            goal: String::new(),
            criteria: String::new(),
            task_contract_revision: String::new(),
            task_form_error: None,
            task_form_baseline: None,
            task_contract_lists: None,
            memory_key: String::new(),
            memory_value: String::new(),
            memory_scope: "repository".into(),
            memory_kind: "fact".into(),
            memory_scope_id: String::new(),
            memory_record_id: String::new(),
            memory_query: String::new(),
            memory_search_key: String::new(),
            memory_status: String::new(),
            memory_limit: 100,
            lease_owner: String::new(),
            release_worktree_id: String::new(),
            task_scope: "task".into(),
            task_non_goals: String::new(),
            task_constraints: String::new(),
            task_slo: String::new(),
            task_session: String::new(),
            task_risk: "normal".into(),
            incident_status: String::new(),
            incident_query: String::new(),
            incident_limit: 100,
            incident_operation_class: "command".into(),
            incident_error_class: String::new(),
            incident_message: String::new(),
            incident_root_cause: String::new(),
            incident_verified_fix: String::new(),
            incident_resolved: false,
            incident_confidence: 1.0,
            plan_title: String::new(),
            revision: String::new(),
            plan_task: String::new(),
            plan_execution_id: String::new(),
            changes: views::changes::State::default(),
            execution: views::execution::State::default(),
            plan_draft: None,
            plan_observed_draft: None,
            parked_plan_drafts: VecDeque::new(),
            description: String::new(),
            archive_path: String::new(),
            archive_index_observation: None,
            pending_archive_result_auto_open: None,
            semaphore: String::new(),
            capacity: 1,
            semaphore_ttl_seconds: 300,
            semaphore_timeout: 0,
            trace_cursor: 0,
            trace_workspace: trace_workspace::State::default(),
            logs: log_workspace::State::default(),
            insights: observability_details::State::default(),
            trace_offset: 0,
            trace_kind: String::new(),
            trace_state: String::new(),
            trace_query: String::new(),
            trace_sort: "newest".into(),
            trace_action: String::new(),
            trace_request_id: String::new(),
            trace_min_ms: 0,
            request_status: "all".into(),
            request_action: String::new(),
            request_fields: records::RequestFields::default(),
            request_period: String::new(),
            request_sort: "created_at".into(),
            request_desc: true,
            trace_before: 0,
            trace_content_field: "request".into(),
            trace_content_offset: 0,
            task_offset: 0,
            task_back: Vec::new(),
            task_limit: inventory_prefetch::FIRST_TASK_PAGE,
            task_status: String::new(),
            task_query: String::new(),
            task_target: "active".into(),
            history_cursor: 0,
            telemetry_before: 0,
            telemetry_page_back: Vec::new(),
            telemetry_limit: 100,
            request_history_page_authority: None,
            selected_pricing_profile: String::new(),
            work_order_offset: 0,
            work_order_limit: 50,
            work_order_status: String::new(),
            work_order_sort: "created_at".into(),
            work_order_descending: true,
            async_job_offset: 0,
            async_job_limit: 50,
            async_job_state: String::new(),
            async_job_action: String::new(),
            async_job_since_seconds: 0,
            async_job_sort: "created_at".into(),
            async_job_descending: true,
            recovery_journal_offset: 0,
            recovery_journal_limit: 50,
            recovery_journal_state: String::new(),
            recovery_journal_action: String::new(),
            recovery_journal_since_seconds: 0,
            endpoint_scope: "all".into(),
            endpoint_type: "all".into(),
            endpoint_sort: "calls".into(),
            endpoint_desc: true,
            activity_after: 0,
            recent_activity_period: "all".into(),
            activity_events: Vec::new(),
            activity_follow: false,
            activity_paused_through: None,
            activity_older_exhausted: false,
            activity_older_stalled: false,
            activity_older_locally_limited: false,
            activity_older_request_id: None,
            activity_older_before: None,
            activity_gap: None,
            activity_reset_from: None,
            stream_id: String::new(),
            event_cursor: 0,
            event_kind_filter: String::new(),
            event_severity_filter: String::new(),
            event_source_filter: String::new(),
            live_events: Vec::new(),
            auto_live: false,
            last_live: Instant::now(),
            plan_status: String::new(),
            plan_query: String::new(),
            plan_lifecycle: String::new(),
            plan_limit: 100,
            plan_offset: 0,
            global_plan_registry_revision: None,
            global_plan_item_offset: 0,
            global_plan_item_revision: None,
            global_operation_offset: 0,
            global_operation_kind: String::new(),
            global_operation_revision: None,
            global_operation_scope: None,
            plan_page_offsets: vec![0],
            plan_request_query: String::new(),
            plan_request_lifecycle: String::new(),
            plan_request_limit: 100,
            board_plan_filter: String::new(),
            board_compact: true,
            board_filter: work_board::Filter::default(),
            vision_path: String::new(),
            vision_local: false,
            vision_pixels: None,
            vision_texture: None,
            vision_selected_bundle: None,
            vision_page_cursor: None,
            vision_cursor_back: Vec::new(),
            filter: String::new(),
            operator_catalog: Vec::new(),
            operator_operation: String::new(),
            operator_values: BTreeMap::new(),
            client_name: String::new(),
            install_agent_artifacts: false,
            compression_model: String::new(),
            compression_all_agents: false,
            compression_staging_dir: String::new(),
            knowledge_query: String::new(),
            knowledge_base: String::new(),
            knowledge_head: String::new(),
            knowledge_paths: String::new(),
            knowledge_finding: String::new(),
            knowledge_subject: String::new(),
            knowledge_reason: String::new(),
            knowledge_task_id: String::new(),
            knowledge_project_id: String::new(),
            knowledge_mode: "shared".into(),
            knowledge_record_file: String::new(),
            knowledge_revision: String::new(),
            knowledge_decision: "confirmed_issue".into(),
            knowledge_init_operation_id: String::new(),
            knowledge_save_operation_id: String::new(),
            knowledge_review_operation_id: String::new(),
            knowledge_batch_operation_id: String::new(),
            knowledge_preview_digest: String::new(),
            knowledge_limit: KNOWLEDGE_QUERY_MAX_RESULTS,
            rows: Vec::new(),
            snapshot: None,
            resident_vision_prepare_result: None,
            project_vector_coverage: BTreeMap::new(),
            project_business_progress: BTreeMap::new(),
            response_error: None,
            snapshot_view: String::new(),
            live_telemetry_samples: Vec::new(),
            raw_view: false,
            reveal_trace: false,
            record_detail: None,
            visible: Vec::new(),
            detail: None,
            pending: None,
            busy: None,
            operations: Vec::new(),
            #[cfg(test)]
            test_transport: None,
            deferred_read_refresh: None,
            background_results: BTreeMap::new(),
            next_request_id: 0,
            scope_id: 0,
            view_id: 0,
            view_cache: VecDeque::new(),
            inventory_prefetch: inventory_prefetch::State::default(),
            global_tasks: global_tasks::State::default(),
            architecture: architecture::State::default(),
            retrieval_review: retrieval_review::State::default(),
            inventory_loaded_at: None,
            evicted_views: VecDeque::new(),
            operation_views: BTreeMap::new(),
            latest_view_read: None,
            status: if installation_open {
                translations::text(
                    settings::Locale::English,
                    "Hub installation not found. Choose a trusted Hub folder and retry.",
                )
                .into()
            } else {
                translations::text(
                    settings::Locale::English,
                    "Desktop ready. Check the Hub installation and service.",
                )
                .into()
            },
            transfer_progress: Arc::new(Mutex::new(BTreeMap::new())),
            service: None,
            probe_failed: false,
            health_probe_failures: 0,
            last_probe: Instant::now() - Duration::from_secs(30),
            auto_probe: true,
            window_wake_health_check_due: false,
            reconnect_refresh_due: false,
            installation_open,
            installation_prompted: installation_open,
            installation_error,
            tray: None,
            tray_status_warning: false,
            hide_on_first_paint: false,
            window_geometry: window_geometry::Recovery::default(),
        }
    }

    fn report_tray_startup_error(&mut self, error: &str) {
        self.drafts.tray_unavailable_close_warning = true;
        self.status = format!(
            "{} · {} {error}",
            self.status,
            translations::text(self.locale, "Tray unavailable:")
        );
    }

    fn from_creation_context(cc: &eframe::CreationContext<'_>, start_in_tray: bool) -> Self {
        let mut desktop = Self::new();
        desktop.prepare_creation_start();
        theme::install(&cc.egui_ctx);
        install_native_window_shortcuts(&cc.egui_ctx);
        desktop.shell = shell::State::load(cc.storage);
        desktop.selected_pricing_profile = load_pricing_profile(cc.storage);
        desktop.start_at_login = load_startup_preference(cc.storage);
        desktop.appearance = settings::Appearance::from_preference(
            cc.egui_ctx.options(|options| options.theme_preference),
        );
        desktop.locale = settings::Locale::load(cc.storage);
        cc.egui_ctx.set_theme(desktop.appearance.preference());
        match tray::Runtime::new(&cc.egui_ctx, desktop.locale, desktop.install.clone()) {
            Ok(runtime) => {
                desktop.tray_status_warning = runtime.startup_warning().is_some();
                desktop.tray = Some(runtime);
                desktop.hide_on_first_paint = start_in_tray;
            }
            Err(error) => {
                desktop.report_tray_startup_error(&error);
                if start_in_tray {
                    cc.egui_ctx
                        .send_viewport_cmd(egui::ViewportCommand::Visible(true));
                    cc.egui_ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
                }
            }
        }
        desktop.read_after_navigation(&cc.egui_ctx);
        desktop
    }

    fn prepare_creation_start(&mut self) {
        (self.page, self.view) = view_destination("Overview").expect("Overview view");
        self.inventory_prefetch.enable();
        // The initial Overview read is itself the first liveness check.
        // Delay the periodic Overview refresh so it cannot duplicate startup.
        self.last_probe = Instant::now();
    }

    fn restore_main_window(&mut self, ctx: &egui::Context) {
        self.hide_on_first_paint = false;
        tray::show_main_window(ctx);
        if self.auto_probe && self.service == Some(false) {
            self.window_wake_health_check_due = true;
        }
    }

    fn record_health_result(&mut self, online: Option<bool>) {
        self.health_probe_failures = if online == Some(true) {
            0
        } else {
            self.health_probe_failures.saturating_add(1).min(4)
        };
    }

    fn confirm_overview_connection(&mut self, value: &Value) {
        let online = value["hub_online"].as_bool();
        if let Some(online) = online {
            self.service = Some(online);
        }
        self.record_health_result(online);
        self.probe_failed = false;
    }

    fn confirm_probe_connection(&mut self, value: &Value) {
        if self.service == Some(false) && value["online"] == true {
            self.invalidate_inventory_reads();
            self.reconnect_refresh_due = true;
        }
        self.service = value["online"].as_bool();
        self.record_health_result(self.service);
    }

    fn current(&self) -> &'static str {
        PAGES[self.page].1[self.view]
    }
    fn is_task_result(&self) -> bool {
        matches!(self.current(), "Tasks" | "Run history")
            && matches!(
                self.snapshot_view.as_str(),
                "Inspect task contract" | "Run events" | "Completion gate"
            )
    }

    fn current_read_is_pending(&self) -> bool {
        self.inventory_prefetch_pending()
            || self.latest_view_read.is_some_and(|(scope, view, request)| {
                scope == self.scope_id
                    && view == self.view_id
                    && self
                        .operations
                        .iter()
                        .any(|operation| operation.request_id == request)
            })
    }

    fn sync_busy(&mut self) {
        self.busy = match self.operations.as_slice() {
            [] => None,
            [operation] => Some(operation.label.clone()),
            operations => Some(format!(
                "{} {}",
                operations.len(),
                translations::text(
                    self.locale,
                    if operations.len() == 1 {
                        "operation"
                    } else {
                        "operations"
                    }
                )
            )),
        };
    }
    fn cache_current_view(&mut self) -> bool {
        self.dismiss_revealed_archive_password();
        let key = (self.scope_id, self.current().to_owned());
        self.view_cache
            .retain(|(scope_id, view, _)| (*scope_id, view.as_str()) != (key.0, key.1.as_str()));
        self.evicted_views
            .retain(|(scope_id, view)| (*scope_id, view.as_str()) != (key.0, key.1.as_str()));
        self.view_cache.push_back((
            key.0,
            key.1.clone(),
            CachedView {
                snapshot: self.snapshot.clone(),
                inventory_loaded_at: self.inventory_loaded_at,
                response_error: self.response_error.clone(),
                snapshot_view: self.snapshot_view.clone(),
                rows: self.rows.clone(),
                visible: self.visible.clone(),
                filter: self.filter.clone(),
                detail: self.detail,
                record_detail: self.record_detail.clone(),
                raw_view: self.raw_view,
                reveal_trace: self.reveal_trace,
                live_telemetry_samples: self.live_telemetry_samples.clone(),
                activity_after: self.activity_after,
                activity_events: self.activity_events.clone(),
                activity_follow: self.activity_follow,
                activity_older_exhausted: self.activity_older_exhausted,
                activity_older_stalled: self.activity_older_stalled,
                activity_older_locally_limited: self.activity_older_locally_limited,
                activity_older_request_id: self.activity_older_request_id,
                activity_older_before: self.activity_older_before,
                activity_gap: self.activity_gap,
                activity_reset_from: self.activity_reset_from,
                live_events: self.live_events.clone(),
                auto_live: self.auto_live,
                auto_log: self.auto_log,
                entity: self.entity.clone(),
                reason: self.reason.clone(),
                description: self.description.clone(),
                prompt: self.prompt.clone(),
                revision: self.revision.clone(),
                settings_draft: self.settings_draft.clone(),
                task_form: self.current_task_form(),
                task_search: matches!(self.current(), "Tasks" | "Run history").then(|| {
                    TaskSearchState {
                        resume_editor: self.current() == "Tasks"
                            && self.shell.expanded_actions
                            && self.task_form_dirty(),
                        offset: self.task_offset,
                        back: self.task_back.clone(),
                        limit: self.task_limit,
                        status: self.task_status.clone(),
                        query: self.task_query.clone(),
                        history_cursor: self.history_cursor,
                    }
                }),
                telemetry_page: matches!(self.current(), "Requests" | "Telemetry history").then(
                    || TelemetryPageState {
                        before: self.telemetry_before,
                        back: self.telemetry_page_back.clone(),
                        limit: self.telemetry_limit,
                        request_history_authority: self.request_history_page_authority.clone(),
                    },
                ),
                plan_task: self.plan_task.clone(),
                plan_execution_id: self.plan_execution_id.clone(),
                changes: self.changes.clone(),
                execution: self.execution.clone(),
                plan_draft: self.plan_draft.clone(),
                status: self.status.clone(),
                status_locale: self.locale,
            },
        ));
        self.trim_view_cache(MAX_VIEW_CACHE_BYTES);
        if self
            .view_cache
            .iter()
            .map(|(_, _, cached)| cached.estimated_bytes())
            .sum::<usize>()
            > MAX_VIEW_CACHE_BYTES
        {
            self.view_cache
                .retain(|(scope, view, _)| *scope != key.0 || view != &key.1);
            self.status = translations::text(self.locale, "Save or discard a draft before leaving this view; retained drafts have reached the session memory limit.").into();
            return false;
        }
        true
    }
    fn trim_view_cache(&mut self, max_bytes: usize) {
        let max_views = PAGES.iter().map(|(_, views)| views.len()).sum::<usize>();
        while self.view_cache.len() > max_views
            || self
                .view_cache
                .iter()
                .map(|(_, _, cached)| cached.estimated_bytes())
                .sum::<usize>()
                > max_bytes
        {
            let Some(index) = self
                .view_cache
                .iter()
                .position(|(_, view, cached)| !cached.has_draft(view))
            else {
                break;
            };
            let (scope_id, view, _) = self.view_cache.remove(index).expect("cache entry exists");
            self.evicted_views.push_back((scope_id, view));
            while self.evicted_views.len() > max_views {
                self.evicted_views.pop_front();
            }
        }
    }
    fn restore_view(&mut self, page: usize, view: usize) {
        self.clear_response();
        // Technical data belongs to its cached view. A new destination starts in its workspace.
        self.raw_view = false;
        self.filter.clear();
        self.entity.clear();
        self.reason.clear();
        self.description.clear();
        self.prompt.clear();
        self.revision.clear();
        self.settings_draft = settings::Draft::default();
        self.plan_task.clear();
        self.plan_execution_id.clear();
        self.changes = views::changes::State::default();
        self.execution = views::execution::State::default();
        self.plan_draft = None;
        self.plan_observed_draft = None;
        self.goal.clear();
        self.criteria.clear();
        self.task_contract_revision.clear();
        self.task_form_error = None;
        self.task_form_baseline = None;
        self.task_contract_lists = None;
        self.task_scope = "task".into();
        self.task_non_goals.clear();
        self.task_constraints.clear();
        self.task_slo.clear();
        self.task_session.clear();
        self.task_risk = "normal".into();
        let target = PAGES[page].1[view];
        if target == "Projects" {
            self.filter = self.history.project_list_filter.take().unwrap_or_default();
        }
        if matches!(target, "Tasks" | "Run history") {
            self.task_offset = 0;
            self.task_back.clear();
            // Start both inventories with one small page. Cached views restore
            // the user's page size and cursor below.
        self.task_limit = inventory_prefetch::FIRST_TASK_PAGE;
            self.task_status.clear();
            self.task_query.clear();
            self.history_cursor = 0;
        }
        if matches!(target, "Requests" | "Telemetry history") {
            self.reset_telemetry_paging();
            self.telemetry_limit = 100;
        }
        let Some(index) = self
            .view_cache
            .iter()
            .position(|(scope_id, name, _)| *scope_id == self.scope_id && name == target)
        else {
            if self
                .evicted_views
                .iter()
                .any(|(scope_id, name)| *scope_id == self.scope_id && name == target)
            {
                self.status = translations::text(
                    self.locale,
                    "The saved response for {target} was evicted to stay within the local cache limit. Refresh to load it again.",
                )
                .replace("{target}", target);
            }
            return;
        };
        let (_, _, cached) = self
            .view_cache
            .remove(index)
            .expect("cached view index exists");
        self.evicted_views
            .retain(|(scope_id, name)| *scope_id != self.scope_id || name != target);
        self.snapshot = cached.snapshot;
        self.inventory_loaded_at = cached.inventory_loaded_at;
        self.response_error = cached.response_error;
        self.snapshot_view = cached.snapshot_view;
        self.rows = cached.rows;
        self.visible = cached.visible;
        self.filter = cached.filter;
        self.detail = cached.detail;
        self.record_detail = cached.record_detail;
        self.raw_view = cached.raw_view;
        self.reveal_trace = cached.reveal_trace;
        self.live_telemetry_samples = cached.live_telemetry_samples;
        self.activity_after = cached.activity_after;
        self.activity_events = cached.activity_events;
        self.activity_follow = cached.activity_follow;
        self.activity_older_exhausted = cached.activity_older_exhausted;
        self.activity_older_stalled = cached.activity_older_stalled;
        self.activity_older_locally_limited = cached.activity_older_locally_limited;
        self.activity_older_request_id = cached.activity_older_request_id;
        self.activity_older_before = cached.activity_older_before;
        self.activity_gap = cached.activity_gap;
        self.activity_reset_from = cached.activity_reset_from;
        self.live_events = cached.live_events;
        self.auto_live = cached.auto_live;
        self.auto_log = cached.auto_log;
        self.entity = cached.entity;
        self.reason = cached.reason;
        self.description = cached.description;
        self.prompt = cached.prompt;
        self.revision = cached.revision;
        self.settings_draft = cached.settings_draft;
        self.goal = cached.task_form.goal;
        self.criteria = cached.task_form.criteria;
        self.task_contract_revision = cached.task_form.task_contract_revision;
        self.task_form_error = cached.task_form.task_form_error;
        self.task_scope = cached.task_form.task_scope;
        self.task_non_goals = cached.task_form.task_non_goals;
        self.task_constraints = cached.task_form.task_constraints;
        self.task_slo = cached.task_form.task_slo;
        self.task_session = cached.task_form.task_session;
        self.task_risk = cached.task_form.task_risk;
        self.task_form_baseline = cached.task_form.baseline;
        self.task_contract_lists = cached.task_form.lists;
        if let Some(search) = cached.task_search {
            if target == "Tasks" && search.resume_editor && self.task_form_dirty() {
                self.shell.open_plan_editor = true;
                self.shell.expanded_actions = true;
            }
            self.task_offset = search.offset;
            self.task_back = search.back;
            self.task_limit = search.limit;
            self.task_status = search.status;
            self.task_query = search.query;
            self.history_cursor = search.history_cursor;
        }
        if let Some(page) = cached.telemetry_page {
            self.telemetry_before = page.before;
            self.telemetry_page_back = page.back;
            self.telemetry_limit = page.limit;
            self.request_history_page_authority = page.request_history_authority;
        }
        self.plan_task = cached.plan_task;
        self.plan_execution_id = cached.plan_execution_id;
        self.changes = cached.changes;
        self.execution = cached.execution;
        self.plan_draft = cached.plan_draft;
        self.plan_observed_draft = None;
        self.status = relocalize_cached_response_status(
            &cached.status,
            cached.status_locale,
            self.locale,
            target,
        )
        .unwrap_or(cached.status);
        // A log cursor addresses an accepted reader session. Reload on return
        // instead of displaying a generic cached response as that session.
        if target == "Service health" {
            self.snapshot = None;
            self.snapshot_view.clear();
            self.auto_log = false;
        }
    }
    fn retain_background_result(&mut self, mut result: Completed) {
        if result.label == "Export encrypted diagnostics" {
            if let Some(fields) = result.result.as_mut().ok().and_then(Value::as_object_mut) {
                fields.remove("archive_password");
            }
        }
        self.background_results.insert(result.request_id, result);
        while self.background_results.len() > 32 {
            if let Some(oldest) = self.background_results.keys().next().copied() {
                self.background_results.remove(&oldest);
            }
        }
    }
    fn submit(&mut self, ctx: &egui::Context, label: String, payload: Value) {
        // The reviewed technical form and direct workspace reader share the
        // same bounded content receipt; captured text never becomes generic rows.
        let label = operation_result_label(self.locale, payload["op"].as_str(), label);
        if self.pending.is_some() || self.installation_open {
            self.deferred_read_refresh = None;
            return;
        }
        let (key, mutating) = request_operation_key(&payload);
        let conflict_scope = payload["args"]["root"]
            .as_str()
            .unwrap_or(&self.repo)
            .to_owned();
        if self.operation_conflicts_in_scope(&key, mutating, &conflict_scope) {
            if self.queue_read_refresh(&key, &label, &payload) {
                self.status =
                    translations::text(self.locale, "Refresh queued after the current read.")
                        .into();
            } else {
                self.deferred_read_refresh = None;
                let label = operation_result_label(self.locale, None, label.clone());
                self.status = format!(
                    "{label} {}",
                    translations::text(self.locale, "already running in this view.")
                );
            }
            return;
        }
        // A new explicit operation supersedes any older queued read intent.
        if mutating
            && !matches!(
                payload["op"].as_str(),
                Some("bundle_export" | "diagnostics_export")
            )
        {
            self.archive_index_observation = None;
        }
        if inventory_prefetch::changes_registered_projects(&key) {
            self.invalidate_project_registry();
        } else if mutating {
            self.invalidate_inventory_reads();
        }
        if payload["op"] != "probe" {
            self.deferred_read_refresh = None;
        }
        let probe = payload["op"] == "probe";
        let live = payload["op"] == "event_stream"
            || (payload["op"] == "read" && payload["args"]["view"] == "Activity");
        if payload["op"] == "lifecycle" {
            self.last_probe = Instant::now() - Duration::from_secs(30);
        }
        self.next_request_id = self.next_request_id.wrapping_add(1);
        let request_id = self.next_request_id;
        self.remember_draft_submission(request_id, &payload);
        let scope_id = self.scope_id;
        let view_id = self.view_id;
        self.knowledge_workflow.record_graph_request(scope_id, view_id, &self.repo, request_id, &payload);
        let trace_content_read = payload["op"] == "trace_content";
        if trace_content_read {
            self.trace_workspace
                .prepare_content_request(scope_id, &payload);
            self.shell.expanded_actions = false;
        }
        // Filters and page cursors can change without navigation. A later
        // read owns the primary result area even if an earlier read finishes
        // last. Auxiliary reads populate independent state and must not
        // supersede the selected page.
        if !mutating
            && !trace_content_read
            && !matches!(
                payload["op"].as_str(),
                Some("probe" | "log_sources" | "operator_catalog" | "preprocess_vector_coverage" | "preprocess_business_progress")
            )
        {
            self.latest_view_read = Some((scope_id, view_id, request_id));
        }
        self.trace_workspace
            .record_request(request_id, scope_id, &payload);
        if trace_content_read {
            self.trace_workspace
                .record_content_request(request_id, scope_id, &payload);
        }
        self.logs.record_request(request_id, scope_id, &payload);
        self.operation_views.insert(request_id, view_id);
        let install = self.install.clone();
        let progress = Arc::clone(&self.transfer_progress);
        let progress_ctx = ctx.clone();
        let (tx, rx) = mpsc::channel();
        self.operations.push(RunningOperation {
            request_id,
            scope_id,
            key,
            conflict_scope,
            label: label.clone(),
            mutating,
            lifecycle_restart: payload["op"] == "lifecycle"
                && payload["args"]["action"] == "restart",
            receiver: rx,
        });
        self.sync_busy();
        #[cfg(test)]
        if let Some(senders) = self.test_transport.as_mut() {
            ui_visual_review::observe_test_request(&payload);
            // Keep the request pending until the test supplies a receipt.
            senders.insert(request_id, tx);
            return;
        }
        let ctx = ctx.clone();
        thread::spawn(move || {
            let result = install.call(&payload, |update| {
                if let Ok(mut progress) = progress.lock() {
                    progress.insert(request_id, update);
                }
                progress_ctx.request_repaint();
            });
            let _ = tx.send(Completed {
                request_id,
                scope_id,
                view_id,
                label,
                result,
                probe,
                live,
            });
            ctx.request_repaint();
        });
    }
    fn confirm(&mut self, label: &str, payload: Value) {
        if !self.can_edit_context() {
            return;
        }
        let (key, mutating) = request_operation_key(&payload);
        let conflict_scope = payload["args"]["root"]
            .as_str()
            .unwrap_or(&self.repo)
            .to_owned();
        if self.operation_conflicts_in_scope(&key, mutating, &conflict_scope) {
            let label = operation_result_label(self.locale, None, label.to_owned());
            self.status = format!(
                "{label} {}",
                translations::text(
                    self.locale,
                    "conflicts with an operation already running in this view."
                )
            );
            return;
        }
        self.pending = Some(Pending {
            label: label.to_owned(),
            payload,
        });
        self.deferred_read_refresh = None;
    }
    fn run_operator_operation(&mut self, ctx: &egui::Context, name: &str, fields: Value) {
        let Some(operation) = self
            .operator_catalog
            .iter()
            .find(|operation| operation["name"] == name)
        else {
            self.status = format!(
                "{} {name}",
                translations::text(self.locale, "Operator operation unavailable:")
            );
            return;
        };
        if operation["requires_root"] == true && self.repo.trim().is_empty() {
            self.status = translations::text(
                self.locale,
                "Select a repository root before running this operation.",
            )
            .into();
            return;
        }
        let confirmed = operation["requires_confirmation"] == true;
        let root = operator_scope_root(name, &self.repo, &fields);
        let payload = operator_request(name, root, fields, confirmed);
        if confirmed {
            self.confirm(name, payload);
        } else {
            self.submit(ctx, name.into(), payload);
        }
    }
    fn refilter(&mut self) {
        let needle = self.filter.to_lowercase();
        self.visible = self
            .rows
            .iter()
            .enumerate()
            .filter_map(|(i, row)| {
                (needle.is_empty()
                    || row.path.to_lowercase().contains(&needle)
                    || row.value.to_lowercase().contains(&needle))
                .then_some(i)
            })
            .collect();
    }
    fn receive(&mut self) {
        let mut ready = None;
        for (index, operation) in self.operations.iter().enumerate() {
            match operation.receiver.try_recv() {
                Ok(done) => {
                    ready = Some((index, done));
                    break;
                }
                Err(mpsc::TryRecvError::Disconnected) => {
                    ready = Some((
                        index,
                        Completed {
                            request_id: operation.request_id,
                            scope_id: operation.scope_id,
                            view_id: self
                                .operation_views
                                .get(&operation.request_id)
                                .copied()
                                .unwrap_or(self.view_id),
                            label: operation.label.clone(),
                            result: Err("outcome unknown: worker disconnected".into()),
                            probe: false,
                            live: false,
                        },
                    ));
                    break;
                }
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        let Some((index, mut done)) = ready else { return };
        // Even a late or rejected inspection must not deposit pixels in
        // activity history, raw results, search, or the copyable receipt.
        let local_preview = if done.label == "Image inspection" {
            done.result.as_mut().ok()
                .and_then(Value::as_object_mut)
                .and_then(|fields| fields.remove("local_preview"))
        } else {
            None
        };
        let operation = self.operations.remove(index);
        if inventory_prefetch::changes_registered_projects(&operation.key) {
            self.invalidate_project_registry();
        }
        let trace_read = self.trace_workspace.take_request(operation.request_id);
        let trace_content_read = self
            .trace_workspace
            .take_content_request(operation.request_id);
        let log_read = self.logs.take_request(operation.request_id);
        let operation_view_id = self
            .operation_views
            .remove(&operation.request_id)
            .unwrap_or(done.view_id);
        self.sync_busy();
        if let Ok(mut progress) = self.transfer_progress.lock() {
            progress.remove(&operation.request_id);
        }
        self.finish_deferred_read_refresh(&operation, &done, operation_view_id);
        if done.request_id != operation.request_id
            || done.scope_id != operation.scope_id
            || done.view_id != operation_view_id
        {
            if log_read.is_some()
                && operation.scope_id == self.scope_id
                && operation_view_id == self.view_id
            {
                self.auto_log = false;
            }
            let label = operation.label.clone();
            let unknown = Completed {
                request_id: operation.request_id,
                scope_id: operation.scope_id,
                view_id: operation_view_id,
                label: label.clone(),
                result: Err("outcome unknown: response identity mismatch".into()),
                probe: false,
                live: false,
            };
            self.retain_background_result(unknown);
            if operation.key == "mutation:rag_route_action" && operation.scope_id == self.scope_id
                && operation_view_id == self.view_id && self.snapshot_view == "Project config" {
                if let Some(snapshot) = self.snapshot.as_mut().filter(|v| v["root"].as_str() == Some(operation.conflict_scope.as_str())) {
                    snapshot["rag_route_project"] = json!({"root":operation.conflict_scope,"available":false});
                }
            }
            self.status = identity_mismatch_status(self.locale, &label);
            return;
        }
        if operation.key == "mutation:model_manage:prepare_resident_vision" {
            let result = match &done.result {
                Ok(value) => value.clone(),
                Err(error) => json!({
                    "success": false,
                    "error": error,
                    "outcome_unknown": true,
                }),
            };
            let should_refresh = result["success"] == true
                || result["load_attempted"] == true
                || result["outcome_unknown"] == true;
            self.resident_vision_prepare_result = Some(result);
            self.response_error = None;
            self.status.clear();
            if should_refresh
                && operation.scope_id == self.scope_id
                && operation_view_id == self.view_id
                && self.current() == "Resident inventory"
            {
                self.invalidate_inventory_reads();
                self.reconnect_refresh_due = true;
            }
            self.retain_background_result(done);
            return;
        }
        if operation.key.starts_with("preprocess_business_progress:") {
            if operation.scope_id == self.scope_id && operation_view_id == self.view_id {
                let root = &operation.conflict_scope;
                let receipt = done.result.as_ref().ok().and_then(|value| {
                    let mut value = value.clone();
                    self.fence_project_registry_read("Projects", operation.request_id, &mut value);
                    if value["success"] != true || value["root"].as_str() != Some(root.as_str())
                        || value["outcome_unknown"] == true || value["snapshot_stale"] == true
                        || value["registry_invalidated"] == true {
                        return None;
                    }
                    value.get("business_logic_progress").cloned()
                });
                if self.project_business_progress.len() >= 100 && !self.project_business_progress.contains_key(root) {
                    if let Some(old) = self.project_business_progress.keys().next().cloned() {
                        self.project_business_progress.remove(&old);
                    }
                }
                self.project_business_progress.insert(root.clone(),
                    (operation.scope_id, operation_view_id, operation.request_id, receipt));
            }
            return;
        }
        if operation.key.starts_with("preprocess_vector_coverage:") {
            if operation.scope_id == self.scope_id && operation_view_id == self.view_id {
                let root = &operation.conflict_scope;
                let measurement = done.result.as_ref().ok().and_then(|value| {
                    let mut value = value.clone();
                    self.fence_project_registry_read("Projects", operation.request_id, &mut value);
                    if value["success"] != true || value["outcome_unknown"] == true
                        || value["snapshot_stale"] == true || value["registry_invalidated"] == true {
                        return None;
                    }
                    let rows = value["projects"].as_array()?;
                    if rows.len() != 1 || rows[0]["root"].as_str() != Some(root.as_str()) {
                        return None;
                    }
                    let p = &rows[0];
                    if p["rag_vector_coverage_scope"] != "workspace"
                        || p["rag_vector_coverage_state"] != "measured"
                        || !p["rag_vector_chunks"].as_u64()
                            .zip(p["rag_empty_vector_chunks"].as_u64())
                            .zip(p["rag_chunks"].as_u64())
                            .is_some_and(|((vectors, empty), chunks)| vectors.checked_add(empty) == Some(chunks)) {
                        return None;
                    }
                    Some(json!({"state":"measured","vectors":p["rag_vector_chunks"],
                        "empty":p["rag_empty_vector_chunks"]}))
                }).unwrap_or_else(|| json!({"state":"unknown"}));
                let last_verified = if measurement["state"] == "measured" {
                    Some((operation.request_id, measurement.clone()))
                } else {
                    self.project_vector_coverage.get(root)
                        .filter(|receipt| receipt.scope_id == operation.scope_id)
                        .and_then(|receipt| receipt.last_verified.as_ref())
                        .and_then(|(request, previous)| {
                            let mut fence = json!({});
                            self.fence_project_registry_read("Projects", *request, &mut fence);
                            (fence["registry_invalidated"] != true).then(|| (*request, previous.clone()))
                        })
                };
                if self.project_vector_coverage.len() >= 100 && !self.project_vector_coverage.contains_key(root) {
                    if let Some(old) = self.project_vector_coverage.keys().next().cloned() {
                        self.project_vector_coverage.remove(&old);
                    }
                }
                self.project_vector_coverage.insert(root.clone(), StoredVectorCoverageReceipt {
                    scope_id: operation.scope_id, request_id: operation.request_id,
                    measurement, last_verified,
                });
            }
            return;
        }
        if crate::tray::should_refresh_after_action(&operation.key, &done.result) {
            if let Some(tray) = &self.tray {
                tray.request_refresh();
            }
        }
        if done.label == "Startup preference" {
            self.pending_start_at_login = None;
            match done.result {
                Ok(value) if value["success"] == true && value["enabled"].is_boolean() => {
                    self.start_at_login = value["enabled"].as_bool().unwrap_or(false);
                    self.status =
                        translations::text(self.locale, "Startup preference updated.").into();
                }
                Ok(value) => {
                    self.status = value["error"]
                        .as_str()
                        .unwrap_or("Startup preference was not confirmed.")
                        .to_owned();
                }
                Err(error) => {
                    self.status = format!("Startup preference outcome is unknown: {error}")
                }
            }
            return;
        }
        if done.scope_id != self.scope_id {
            let outcome = match &done.result {
                result if result_outcome_unknown(result) => "has unknown outcome",
                Ok(value) if value["success"] == true => "completed successfully",
                Ok(value) if value["success"] == false => "returned a failure",
                Ok(_) => "returned a response",
                Err(_) => "failed",
            };
            self.status = retained_result_status(self.locale, &done.label, outcome, true);
            self.retain_background_result(done);
            return;
        }
        if operation.mutating && !inventory_prefetch::changes_registered_projects(&operation.key) {
            self.invalidate_inventory_reads();
        }
        if self.current() == "Projects"
            && inventory_prefetch::changes_registered_projects(&operation.key)
            && !result_outcome_unknown(&done.result)
            && done
                .result
                .as_ref()
                .is_ok_and(|value| value["success"] == true)
        {
            self.status = format!(
                "{}: {}",
                done.label,
                translations::text(self.locale, "completed successfully"),
            );
            self.defer_project_registry_refresh();
            self.retain_background_result(done);
            return;
        }
        let settings_reset = operation.key.starts_with("mutation:config_reset:");
        let settings_outcome = (settings_reset
            || operation.key.starts_with("mutation:settings_batch:"))
        .then(|| settings::write_disposition(&done.result));
        let plan_selection = self.plan_submission_matches_selection(operation.request_id);
        if !done.probe
            && (settings_outcome.is_none()
                || settings_outcome == Some(settings::WriteDisposition::Applied))
        {
            self.finish_draft_submission(
                operation.request_id,
                done.result.as_ref().unwrap_or(&json!({"success":false})),
            );
        }
        if !done.probe && settings_reset
            && settings_outcome == Some(settings::WriteDisposition::Applied)
        {
            if let Ok(value) = &done.result {
                if self.current() == "Settings" {
                    self.settings_draft.observe_reset_agent_assets(value);
                }
                // A reset may finish after navigation. Record only the same Hub
                // scope's Settings draft, not unrelated views or a later scope.
                for (scope, view, cached) in &mut self.view_cache {
                    if *scope == self.scope_id && view.as_str() == "Settings" {
                        cached.settings_draft.observe_reset_agent_assets(value);
                    }
                }
            }
        }
        if !done.probe && (done.view_id != self.view_id || plan_selection == Some(false)) {
            let outcome = match &done.result {
                result if result_outcome_unknown(result) => "has unknown outcome",
                Ok(value) if value["success"] == true => "completed successfully",
                Ok(value) if value["success"] == false => "returned a failure",
                Ok(_) => "returned a response",
                Err(_) => "failed",
            };
            self.status = retained_result_status(self.locale, &done.label, outcome, false);
            self.retain_background_result(done);
            return;
        }
        if operation.key == "mutation:rag_route_action" && self.current() == "Project config" {
            // Preserve the unrelated TOML draft and only replace the scoped
            // route observation with readback from this exact operation.
            let root = operation.conflict_scope.as_str();
            if self.snapshot_view == "Project config" {
                if let Some(snapshot) = self.snapshot.as_mut().filter(|v| v["root"].as_str() == Some(root)) {
                    let observed = done.result.as_ref().ok().filter(|v| v["success"] == true
                        && v["root"].as_str() == Some(root) && v["rag_route_project"]["root"].as_str() == Some(root));
                    snapshot["rag_route_project"] = observed.map(|v| v["rag_route_project"].clone())
                        .unwrap_or_else(|| json!({"root":root,"available":false}));
                    if let Some(devices) = observed.and_then(|v| v.get("rag_route_devices")) {
                        snapshot["rag_route_devices"] = devices.clone();
                    }
                }
            }
            let outcome = match &done.result {
                result if result_outcome_unknown(result) => "has unknown outcome",
                Ok(value) if value["success"] == true => "completed successfully",
                _ => "failed",
            };
            self.response_error = done.result.as_ref().err().map(|error| feedback::Failure::new(&done.label, error));
            self.status = retained_result_status(self.locale, &done.label, outcome, false);
            self.retain_background_result(done);
            return;
        }
        if operation.label == "Trace content" {
            let receipt = trace_content_read.as_ref().map_or(
                trace_workspace::ContentReceipt::Rejected,
                |read| {
                    self.trace_workspace.observe_content(
                        read,
                        self.scope_id,
                        &self.entity,
                        &done.result,
                    )
                },
            );
            match receipt {
                trace_workspace::ContentReceipt::Loaded => {
                    self.status = translations::text(
                        self.locale,
                        "Retained trace content loaded. Live trace selection is unchanged.",
                    )
                    .into();
                }
                trace_workspace::ContentReceipt::Failed => {
                    self.status = translations::text(self.locale, "Retained content could not be loaded. The selected trace and last readable page are kept.").into();
                }
                trace_workspace::ContentReceipt::Rejected => {
                    self.retain_background_result(done);
                    self.status = translations::text(self.locale, "Retained content response kept in history because its trace or page changed.").into();
                }
            }
            return;
        }
        // A live read can finish after the user has stopped following. Keep the
        // receipt but do not change the displayed history or its resume cursor.
        if done.live && done.label == "Activity" && !operation.mutating
            && self.activity_paused_through.is_some_and(|id| done.request_id <= id)
            && self.activity_older_request_id != Some(done.request_id)
        {
            self.retain_background_result(done);
            return;
        }
        if !operation.mutating
            && !done.probe
            && !operation.key.starts_with("log_sources:")
            && !operation.key.starts_with("operator_catalog:")
            && self.latest_view_read.is_some_and(|(scope, view, request)| {
                scope == done.scope_id && view == done.view_id && request > done.request_id
            })
        {
            // Preserve a receipt for inspection without replacing a newer
            // response, clearing its error, or advancing its cursor.
            self.retain_background_result(done);
            return;
        }
        if let Some(read) = &log_read {
            match self.logs.observe(read, self.scope_id, &done.result) {
                log_workspace::Receipt::Sources => {
                    self.status = translations::text(self.locale, "Log sources loaded.").into();
                    return;
                }
                log_workspace::Receipt::Rejected => {
                    self.retain_background_result(done);
                    self.status = translations::text(
                        self.locale,
                        "Log response retained because its source or page changed.",
                    )
                    .into();
                    return;
                }
                log_workspace::Receipt::Failed => {
                    self.auto_log = false;
                    if self.logs.telemetry_required() {
                        self.snapshot = None;
                        self.snapshot_view.clear();
                        self.rows.clear();
                        self.visible.clear();
                        self.detail = None;
                        self.record_detail = None;
                    }
                    if let Err(error) = &done.result {
                        if error.starts_with("Hub installation not found.") {
                            self.report_missing_install(error);
                            return;
                        }
                        if error.contains("Hub is not reachable") {
                            self.service = Some(false);
                        }
                    }
                    self.response_error = None;
                    self.status = translations::text(self.locale, "Log request failed.").into();
                    return;
                }
                log_workspace::Receipt::Page => {}
            }
        }
        if done.label == "Trace detail" {
            let matches_selection = trace_read.as_ref().is_some_and(|read| {
                read.trace_id == self.entity
                    && read.scope_id == self.scope_id
                    && done.result.as_ref().map_or(true, |value| {
                        value["session"]["trace_id"].as_str() == Some(read.trace_id.as_str())
                    })
            });
            if !matches_selection {
                if trace_read.as_ref().is_some_and(|read| {
                    read.trace_id == self.entity && read.scope_id == self.scope_id
                }) {
                    self.trace_workspace.record_error(translations::text(self.locale, "The response did not identify the selected trace. Refresh it to load matching data."));
                }
                self.retain_background_result(done);
                self.status = translations::text(self.locale, "Trace response retained because the selected trace changed or its identity could not be matched.").into();
                return;
            }
            if let Err(error) = &done.result {
                self.trace_workspace.record_error(error);
                self.status = translations::text(self.locale, "Trace refresh failed. Live updates are paused; the last recorded content is still available.").into();
                return;
            }
        }
        self.pending_archive_result_auto_open = None;
        if operation.key.starts_with("plan_catalog:") {
            self.accept_plan_catalog(&done.label, done.result);
            return;
        }
        if done.label == "Plan detail" || operation.mutating {
            self.plan_observed_draft = None;
        }
        if done.label == "Teacher queue" {
            let result = done.result.as_ref().ok().cloned()
                .unwrap_or_else(|| json!({"success": false, "outcome_unknown": true}));
            if self.current() == "Overview" && self.snapshot_view == "Overview" {
                if let Some(snapshot) = self.snapshot.as_mut().filter(|v| v.is_object()) {
                    if result["success"] == true && result["jobs"].is_array() {
                        snapshot["teacher_queue_page"] = result;
                        snapshot.as_object_mut().unwrap().remove("teacher_queue_result");
                    } else {
                        snapshot.as_object_mut().unwrap().remove("teacher_queue_page");
                        snapshot["teacher_queue_result"] = result;
                    }
                }
            }
            self.retain_background_result(done);
            return;
        }
        match done.result {
            Ok(value) if done.probe => {
                self.confirm_probe_connection(&value);
                self.probe_failed = false;
                self.configure_inventory_watch(&value);
                self.installation_error = None;
                self.status = translations::text(self.locale, "Hub connection checked.").into();
                self.last_probe = Instant::now();
            }
            Err(error) if done.probe => {
                self.probe_failed = true;
                self.record_health_result(None);
                if error.starts_with("Hub installation not found.") {
                    self.report_missing_install(&error);
                } else {
                    self.service = None;
                    self.status = format!(
                        "{}{error}",
                        translations::text(self.locale, "Status check: ")
                    );
                }
                self.last_probe = Instant::now();
            }
            Ok(mut value) => {
                let keep_live_record_detail = should_preserve_live_record_detail(
                    &done.label,
                    self.current(),
                    &self.snapshot_view,
                    done.live,
                    operation.mutating,
                    done.probe,
                    operation.scope_id == done.scope_id && done.scope_id == self.scope_id,
                    operation.label == done.label
                        && done.view_id == operation_view_id
                        && operation_view_id == self.view_id,
                    self.record_detail.is_some(),
                    &value,
                );
                if done.label == "Image inspection" && self.current() == "Vision review"
                    && self.vision_local && value["success"] == true
                    && value["file"].as_str() == Some(self.vision_path.trim())
                {
                    self.vision_texture = None;
                    self.vision_pixels = local_preview;
                }
                self.fence_project_registry_read(&done.label, done.request_id, &mut value);
                self.response_error = None;
                if done.label == "Trace detail" {
                    if let Some(read) = trace_read.as_ref() {
                        self.trace_workspace.observe(read, &value);
                    }
                }
                if done.label == "Knowledge query" {
                    self.knowledge_workflow.observe_graph_query(self.scope_id, self.view_id, &self.repo, done.request_id, &value);
                }
                self.knowledge_workflow
                    .observe(self.scope_id, &self.repo, &done.label, &value);
                // Detail reads enrich the selected record without replacing its
                // inventory/board. The exact observed revision fences editing.
                if done.label == "Plan detail"
                    && matches!(self.current(), "Plans" | "Plan board")
                    && self.snapshot_view == self.current()
                    && value["success"] == true
                    && value["plan"]["id"].as_str() == Some(self.entity.as_str())
                {
                    self.observe_plan_detail(&value);
                    let mut record = if self.plan_task.is_empty() {
                        value["plan"].clone()
                    } else {
                        value["plan"]["tasks"][&self.plan_task].clone()
                    };
                    if let Some(fields) = record.as_object_mut() {
                        fields.insert("plan_id".into(), json!(self.entity));
                        if !self.plan_task.is_empty() {
                            fields.insert("task_id".into(), json!(self.plan_task));
                        }
                    }
                    self.record_detail = Some(record);
                    self.status = translations::text(
                        self.locale,
                        "Plan details loaded. Select Edit details to change the reviewed fields.",
                    )
                    .into();
                    return;
                }

                if done.label == "Overview" {
                    self.confirm_overview_connection(&value);
                    summary::observe_live_telemetry(&mut self.live_telemetry_samples, &value);
                }
                if done.label == "Runtime health" {
                    let online = value["hub_online"].as_bool();
                    if let Some(online) = online {
                        self.service = Some(online);
                    }
                    self.record_health_result(online);
                }
                if done.label == "Project config" {
                    self.observe_project_settings(&value);
                }
                if done.label == "Service health" {
                    self.last_log = Instant::now();
                }
                if done.live {
                    self.last_live = Instant::now();
                    if done.label == "Activity" {
                        if self.activity_older_request_id == Some(done.request_id) {
                            self.activity_older_request_id = None;
                            let requested_before = self.activity_older_before.take();
                            if value["success"] != false {
                                if let Some(events) = value["events"].as_array() {
                                    let previous_oldest = self
                                        .activity_events
                                        .iter()
                                        .filter_map(|event| event["seq"].as_i64())
                                        .min();
                                    let page_state = older_activity_page_state(
                                        events,
                                        value["oldest"].as_i64(),
                                        requested_before,
                                    );
                                    records::merge_events(&mut self.activity_events, events, 500);
                                    self.activity_gap = records::remaining_activity_gap(
                                        self.activity_gap,
                                        &self.activity_events,
                                    );
                                    let retained_oldest = self
                                        .activity_events
                                        .iter()
                                        .filter_map(|event| event["seq"].as_i64())
                                        .min();
                                    let page_state = older_activity_merged_page_state(
                                        page_state,
                                        previous_oldest,
                                        retained_oldest,
                                    );
                                    match page_state {
                                        OlderActivityPageState::More => {
                                            self.activity_older_exhausted = false;
                                            self.activity_older_stalled = false;
                                            self.activity_older_locally_limited = false;
                                        }
                                        OlderActivityPageState::Exhausted => {
                                            self.activity_older_exhausted = true;
                                            self.activity_older_stalled = false;
                                            self.activity_older_locally_limited = false;
                                        }
                                        OlderActivityPageState::Stalled => {
                                            self.activity_older_exhausted = false;
                                            self.activity_older_stalled = true;
                                            self.activity_older_locally_limited = false;
                                        }
                                        OlderActivityPageState::LocallyLimited => {
                                            self.activity_older_exhausted = false;
                                            self.activity_older_stalled = false;
                                            self.activity_older_locally_limited = true;
                                        }
                                    }
                                }
                            }
                            value["events"] = Value::Array(self.activity_events.clone());
                            value["desktop_event_buffer_limit"] = json!(500);
                            value["activity_older_exhausted"] = json!(self.activity_older_exhausted);
                        } else {
                            let requested_after = self.activity_after;
                            let cursor = value["cursor"].as_i64().unwrap_or(requested_after);
                            let oldest = value["oldest"].as_i64().unwrap_or(cursor);
                            if cursor < requested_after {
                                self.activity_reset_from = Some(requested_after);
                                self.activity_gap = None;
                                self.activity_events.clear();
                                self.activity_older_exhausted = false;
                                self.activity_older_stalled = false;
                                self.activity_older_locally_limited = false;
                            } else if let Some(gap) = records::live_event_gap(
                                requested_after,
                                oldest,
                                value["events"][0]["seq"].as_i64(),
                            ) {
                                self.activity_gap = Some(gap);
                            }
                            if let Some(events) = value["events"].as_array() {
                                records::merge_events(&mut self.activity_events, events, 500);
                                if requested_after == 0 {
                                    self.activity_older_exhausted = older_activity_page_state(
                                        events,
                                        value["oldest"].as_i64(),
                                        None,
                                    ) == OlderActivityPageState::Exhausted;
                                    self.activity_older_stalled = false;
                                    self.activity_older_locally_limited = false;
                                }
                            }
                            self.activity_after = cursor;
                            value["events"] = Value::Array(self.activity_events.clone());
                            value["desktop_event_buffer_limit"] = json!(500);
                            value["activity_older_exhausted"] = json!(self.activity_older_exhausted);
                        }
                    } else {
                        if value["controls"].as_array().is_some_and(|controls| {
                            controls.iter().any(|c| {
                                matches!(
                                    c["kind"].as_str(),
                                    Some("cursor_reset" | "replay_cursor_reset")
                                )
                            })
                        }) {
                            self.live_events.clear();
                        }
                        if let Some(events) = value["events"].as_array() {
                            records::merge_events(&mut self.live_events, events, 500);
                        }
                        value["events"] = Value::Array(self.live_events.clone());
                        value["desktop_event_buffer_limit"] = json!(500);
                    }
                }
                if self.execution.reject_changed_page(
                    &done.label,
                    &self.snapshot_view,
                    self.snapshot.as_ref(),
                    &value,
                ) {
                    self.snapshot = None;
                    self.snapshot_view.clear();
                    self.rows.clear();
                    self.visible.clear();
                    self.status = if done.label == "Plan execution" {
                        translations::text(
                            self.locale,
                            "Plan changed while paging. Refresh to restart at the first page.",
                        )
                        .into()
                    } else {
                        translations::text(
                            self.locale,
                            "Work changed while paging. Refresh to restart at the first page.",
                        )
                        .into()
                    };
                    return;
                }
                self.rows.clear();
                self.reveal_trace = false;
                self.detail = None;
                if !keep_live_record_detail {
                    self.record_detail = None;
                }
                if done.label == "Instruction review" {
                    let valid = value["success"] == true
                        && value["action"] == "inspect"
                        && value["manifest_sha256"].as_str().is_some_and(|d| {
                            d.len() == 64 && d.bytes().all(|b| b.is_ascii_hexdigit())
                        })
                        && value["manifest"].as_str().is_some_and(|p| !p.is_empty());
                    if valid {
                        self.entity = value["manifest"].as_str().unwrap().to_owned();
                        self.revision = value["manifest_sha256"].as_str().unwrap().to_owned();
                    } else {
                        self.revision.clear();
                    }
                }
                if matches!(
                    done.label.as_str(),
                    "Apply reviewed instructions" | "Restore original instructions"
                ) {
                    self.revision.clear();
                }
                if done.label == "Plan detail" {
                    self.observe_plan_detail(&value);
                }
                if matches!(
                    done.label.as_str(),
                    "Add plan task"
                        | "Delete plan task"
                        | "Move plan task"
                        | "Archive plan"
                        | "Bind execution task"
                ) || (plan_selection.is_none()
                    && matches!(done.label.as_str(), "Update plan" | "Edit plan task"))
                {
                    if value["success"] == true
                        && self
                            .plan_draft
                            .as_ref()
                            .is_some_and(|draft| draft.patch().is_empty())
                    {
                        self.plan_draft = None;
                    }
                    // A rejected write keeps the user's edits, but requires
                    // a fresh read before another revision-bound submission.
                    self.revision.clear();
                }
                if done.label == "Settings" {
                    self.settings_draft = settings::Draft::merge_observed(
                        std::mem::take(&mut self.settings_draft),
                        settings::Draft::from_response(&value),
                    );
                }
                if settings_outcome == Some(settings::WriteDisposition::NeedsReload)
                    || (settings_outcome == Some(settings::WriteDisposition::Applied)
                        && settings_reset)
                {
                    self.settings_draft.invalidate();
                }
                if matches!(done.label.as_str(), "Run events" | "Trace index") {
                    value = trace::sanitize(&value);
                }
                if done.label == "Trace content" {
                    // Do not flatten arbitrary stored text into searchable or copyable rows.
                    self.rows.clear();
                } else if done.label == "Export encrypted diagnostics" {
                    // Keep the password only in the explicit receipt, never
                    // in the generic search/filter/copy field projection.
                    let mut receipt = value.clone();
                    if let Some(fields) = receipt.as_object_mut() {
                        fields.remove("archive_password");
                    }
                    flatten(&receipt, "", 0, &mut self.rows);
                } else if done.label == "Trace detail"
                    || done.label == "Trace index"
                    || done.label == "Trace metrics"
                {
                    flatten(&trace::sanitize(&value), "", 0, &mut self.rows);
                } else {
                    flatten(&value, "", 0, &mut self.rows);
                }
                if done.label == "Operator catalog" {
                    self.operator_catalog =
                        value["operations"].as_array().cloned().unwrap_or_default();
                }
                if let Some((digest, _revision)) = knowledge_preview_values(&done.label, &value) {
                    self.knowledge_preview_digest = digest.into();
                }
                if done.label == "Agent event stream" {
                    if let Some(cursor) = value["next_seq"].as_i64() {
                        self.event_cursor = cursor;
                    }
                }
                self.changes.observe(&done.label, &value);
                self.execution.observe(&done.label, &value);
                if done.label == "Project and diagnostics archives" {
                    self.archive_index_observation = Some((Instant::now(), value.clone()));
                }
                let auto_open_archive = views::should_auto_open_archive_receipt(
                    &done.label,
                    self.current(),
                    done.scope_id == self.scope_id,
                    done.view_id == self.view_id,
                    !self.raw_view,
                    &value,
                );
                let resident_vision_prepared =
                    resident_vision_prepare_succeeded(&operation.key, &value);
                self.snapshot = Some(value);
                if resident_vision_prepared {
                    self.snapshot_view = "Resident inventory".to_owned();
                    self.invalidate_inventory_reads();
                } else {
                    self.snapshot_view = views::execution::result_view(&done.label).to_owned();
                }
                self.request_history_page_authority = if self.snapshot_view == "Requests"
                    && self.snapshot.as_ref().is_some_and(|snapshot| snapshot["success"] == true
                        && snapshot["timeline"].is_array() && snapshot["has_more"].is_boolean())
                {
                    RequestHistoryPageAuthority::from_read_key(&operation.key)
                } else {
                    None
                };
                if auto_open_archive {
                    self.pending_archive_result_auto_open = Some((
                        done.scope_id,
                        done.view_id,
                        done.request_id,
                    ));
                }
                self.inventory_loaded_at = self.snapshot.as_ref().and_then(|value| {
                    inventory_prefetch::valid_inventory(&self.snapshot_view, value)
                        .then(Instant::now)
                });
                self.refilter();
                let status_kind = if matches!(done.label.as_str(), "Overview" | "Runtime health")
                    && self
                        .snapshot
                        .as_ref()
                        .is_some_and(|v| v["hub_online"] == true && v["degraded"] == true)
                {
                    GeneratedResponseStatus::DegradedHub
                } else if self
                    .snapshot
                    .as_ref()
                    .is_some_and(|v| v["success"] == false)
                {
                    GeneratedResponseStatus::Failed
                } else if resident_vision_prepared {
                    GeneratedResponseStatus::Completed
                } else {
                    GeneratedResponseStatus::Received
                };
                self.status = generated_response_status(
                    self.locale,
                    &done.label,
                    status_kind,
                    self.rows.len() >= MAX_ROWS,
                );
                if done.label == "Inspect task contract"
                    && self
                        .snapshot
                        .as_ref()
                        .is_some_and(|value| value["success"] == true)
                {
                    let task = self
                        .snapshot
                        .as_ref()
                        .and_then(|value| value.get("task"))
                        .cloned();
                    let loaded = task.is_some_and(|task| self.load_task_contract(&task));
                    if loaded {
                        self.status = format!(
                            "{} {}",
                            translations::text(self.locale, "Task contract loaded at revision"),
                            self.task_contract_revision,
                        );
                    } else if self.task_form_dirty() {
                        self.status = translations::text(self.locale, "Task details received. Your unsaved draft was kept; save or discard it before loading another revision.").into();
                    }
                }
            }
            Err(error) => {
                if !operation.mutating && matches!(done.label.as_str(), "Overview" | "Runtime health") {
                    self.record_health_result(None);
                    self.last_probe = Instant::now();
                }
                if error.starts_with("Hub installation not found.") {
                    self.report_missing_install(&error);
                    return;
                }
                self.knowledge_workflow.observe_error(
                    self.scope_id,
                    &self.repo,
                    &done.label,
                    &error,
                );
                if error.contains("Hub is not reachable") {
                    self.service = Some(false);
                } else if done.label == "Overview" {
                    self.service = None;
                }
                if !operation.mutating
                    && done.label == self.current()
                    && self.snapshot_view == done.label
                    && self.snapshot.as_ref().is_some_and(|value| {
                        inventory_prefetch::valid_inventory(&done.label, value)
                    })
                {
                    self.inventory_loaded_at = None;
                    self.status = translations::text(
                        self.locale,
                        "Refresh failed. Showing previously loaded data.",
                    )
                    .into();
                    self.response_error = Some(feedback::Failure::new(&done.label, &error));
                    return;
                }
                // A failed load/mutation must not leave a previously
                // successful snapshot looking current or enable another
                // write against its stale plan revision.
                let keep_task_section = self.is_task_result() && self.snapshot_view == done.label;
                self.clear_response();
                if keep_task_section {
                    self.snapshot_view.clone_from(&done.label);
                }
                if done.label == "Overview" {
                    self.live_telemetry_samples.clear();
                }
                // Keep the user's draft; clearing its observed revision disables writes.
                self.revision.clear();
                self.settings_draft.invalidate();
                if done.live {
                    self.last_live = Instant::now();
                }
                let failure = feedback::Failure::new(&done.label, &error);
                self.status = failure.status_for(self.locale);
                self.response_error = Some(failure);
            }
        }
    }
    fn lifecycle(&mut self, ctx: &egui::Context, action: &str) {
        let data = request("lifecycle", json!({"action": action, "confirmed": true}));
        if action == "start" {
            self.submit(
                ctx,
                translations::text(self.locale, "Start Hub").into(),
                data,
            );
        } else {
            let action_label = match action {
                "restart" => translations::text(self.locale, "Restart Hub"),
                "stop" => translations::text(self.locale, "Stop Hub"),
                _ => action,
            };
            self.confirm(
                &format!(
                    "{action_label} ({})",
                    translations::text(self.locale, "may interrupt active work")
                ),
                data,
            );
        }
    }
    fn clear_response(&mut self) {
        self.trace_workspace.leave();
        self.logs.leave();
        self.response_error = None;
        self.deferred_read_refresh = None;
        self.rows.clear();
        self.visible.clear();
        self.detail = None;
        self.record_detail = None;
        self.snapshot = None;
        self.request_history_page_authority = None;
        self.archive_index_observation = None;
        self.inventory_loaded_at = None;
        self.snapshot_view.clear();
        self.reveal_trace = false;
        self.activity_after = 0;
        self.activity_events.clear();
        self.activity_follow = false;
        self.activity_older_exhausted = false;
        self.activity_older_stalled = false;
        self.activity_older_locally_limited = false;
        self.activity_older_request_id = None;
        self.activity_older_before = None;
        self.activity_gap = None;
        self.activity_reset_from = None;
        self.live_events.clear();
        self.auto_live = false;
        self.auto_log = false;
    }
    // A root or installation switch invalidates all scope-bound selection and
    // continuation state, not just the visible rows.
    fn reset_scope(&mut self) {
        self.raw_view = false;
        self.reset_request_filters();
        self.scope_id = self.scope_id.wrapping_add(1);
        self.plan_observed_draft = None;
        self.active_requests_offset = 0;
        self.view_id = self.view_id.wrapping_add(1);
        self.probe_failed = false;
        self.history = history::History::default();
        self.shell.expanded_actions = false;
        self.shell.open_plan_editor = false;
        self.view_cache.clear();
        self.inventory_prefetch.reset_scope();
        self.global_tasks.sync(None);
        self.architecture.sync(None);
        self.evicted_views.clear();
        self.drafts = drafts::State::default();
        self.shell.drafts_open = false;
        self.settings_draft = settings::Draft::default();
        self.knowledge_workflow = knowledge_workflow::Workflow::default();
        self.insights = observability_details::State::default();
        self.project_config_baseline = None;
        self.project_config_revision.clear();
        self.project_config_exclude_paths.clear();
        self.project_config_force_include_paths.clear();
        self.project_config_model_profile = "balanced".into();
        self.project_config_skip_phases = [false; 3];
        self.project_config_text_extensions.clear();
        self.project_config_binary_extensions.clear();
        self.project_config_max_file_size_enabled = false;
        self.project_config_max_file_size_bytes = 1_048_576;
        self.project_config_entry_points.clear();
        self.project_config_pinned_context.clear();
        self.clear_response();
        self.pending = None;
        self.entity.clear();
        self.revision.clear();
        self.plan_task.clear();
        self.plan_draft = None;
        self.parked_plan_drafts.clear();
        self.plan_title.clear();
        self.plan_query.clear();
        self.plan_lifecycle.clear();
        self.plan_offset = 0;
        self.global_plan_registry_revision = None;
        self.global_plan_item_offset = 0;
        self.global_plan_item_revision = None;
        self.global_operation_offset = 0;
        self.global_operation_kind.clear();
        self.global_operation_revision = None;
        self.global_operation_scope = None;
        self.plan_page_offsets = vec![0];
        self.plan_request_query.clear();
        self.plan_request_lifecycle.clear();
        self.plan_request_limit = self.plan_limit;
        self.board_plan_filter.clear();
        self.board_filter = work_board::Filter::default();
        self.description.clear();
        self.memory_scope_id.clear();
        self.memory_record_id.clear();
        self.memory_key.clear();
        self.memory_value.clear();
        self.memory_scope = "repository".into();
        self.memory_kind = "fact".into();
        self.memory_limit = 100;
        self.memory_query.clear();
        self.memory_search_key.clear();
        self.memory_status.clear();
        self.goal.clear();
        self.criteria.clear();
        self.task_contract_revision.clear();
        self.task_form_baseline = None;
        self.task_contract_lists = None;
        self.task_scope = "task".into();
        self.task_risk = "normal".into();
        self.task_non_goals.clear();
        self.task_constraints.clear();
        self.task_slo.clear();
        self.task_session.clear();
        self.plan_execution_id.clear();
        self.changes = views::changes::State::default();
        self.execution = views::execution::State::default();
        self.reason.clear();
        self.prompt.clear();
        self.benchmark_model.clear();
        self.benchmark_prompt.clear();
        self.benchmark_template.clear();
        self.benchmark_compare_prompt.clear();
        self.benchmark_num_tokens = 40;
        self.benchmark_context_tokens = 8192;
        self.benchmark_suite_name = "default".into();
        self.prompt_eval_variables = "{}".into();
        self.evaluation_days = 30;
        self.evaluation_task_id.clear();
        self.evaluation_cohort = "hub_on".into();
        self.evaluation_quality_pass = None;
        self.evaluation_test_pass = None;
        self.evaluation_duration_ms = 0;
        self.incident_status.clear();
        self.incident_query.clear();
        self.incident_operation_class = "command".into();
        self.incident_error_class.clear();
        self.incident_message.clear();
        self.incident_root_cause.clear();
        self.incident_verified_fix.clear();
        self.incident_resolved = false;
        self.incident_confidence = 1.0;
        self.vision_path.clear();
        self.vision_local = false;
        self.vision_pixels = None;
        self.vision_texture = None;
        self.vision_selected_bundle = None;
        self.vision_page_cursor = None;
        self.vision_cursor_back.clear();
        self.archive_path.clear();
        self.semaphore.clear();
        self.lease_owner.clear();
        self.release_worktree_id.clear();
        self.stream_id.clear();
        self.task_offset = 0;
        self.task_back.clear();
        self.task_status.clear();
        self.task_query.clear();
        self.history_cursor = 0;
        self.reset_telemetry_paging();
        self.work_order_offset = 0;
        self.work_order_status.clear();
        self.work_order_sort = "created_at".into();
        self.work_order_descending = true;
        self.reset_async_job_filters();
        self.event_cursor = 0;
        self.trace_cursor = 0;
        self.trace_before = 0;
        self.trace_offset = 0;
        self.trace_request_id.clear();
        self.trace_content_offset = 0;
        self.client_name.clear();
        self.install_agent_artifacts = false;
        self.compression_model.clear();
        self.compression_all_agents = false;
        self.compression_staging_dir.clear();
        self.knowledge_query.clear();
        self.knowledge_base.clear();
        self.knowledge_head.clear();
        self.knowledge_paths.clear();
        self.knowledge_finding.clear();
        self.knowledge_subject.clear();
        self.knowledge_reason.clear();
        self.knowledge_task_id.clear();
        self.knowledge_project_id.clear();
        self.knowledge_mode = "shared".into();
        self.knowledge_record_file.clear();
        self.knowledge_revision.clear();
        self.knowledge_decision = "confirmed_issue".into();
        self.knowledge_init_operation_id.clear();
        self.knowledge_save_operation_id.clear();
        self.knowledge_review_operation_id.clear();
        self.knowledge_batch_operation_id.clear();
        self.knowledge_preview_digest.clear();
        self.knowledge_limit = KNOWLEDGE_QUERY_MAX_RESULTS;
        self.filter.clear();
    }
    // Switching selected records must not silently throw away an edited plan.
    // Park bounded drafts in memory only, fenced by the repository scope.
    fn observe_plan_detail(&mut self, value: &Value) {
        let current = value["success"] == true
            && value["plan"]["id"].as_str() == Some(self.entity.as_str())
            && value["stale"] != true
            && value["outcome_unknown"] != true
            && value["snapshot_stale"] != true
            && value["degraded"] != true
            && value["in_progress"] != true
            && value["terminal"] != false;
        self.revision = if current {
            value["file_revision"].as_str().unwrap_or_default().into()
        } else {
            String::new()
        };
        let observed = current
            .then(|| PlanDraft::from_response(value, &self.entity, &self.plan_task))
            .flatten();
        self.plan_observed_draft = observed
            .as_ref()
            .filter(|next| {
                self.plan_draft.as_ref().is_some_and(|draft| {
                    draft.plan_id == next.plan_id
                        && draft.task_id == next.task_id
                        && draft.revision != next.revision
                        && !draft.patch().is_empty()
                })
            })
            .cloned();
        self.plan_draft = PlanDraft::merge_observed(self.plan_draft.take(), observed);
    }

    fn select_plan_target(&mut self, plan_id: &str, task_id: &str, revision: &str) -> bool {
        if self.entity != plan_id || self.plan_task != task_id {
            self.plan_observed_draft = None;
            self.plan_status.clear();
        }
        let same = self
            .plan_draft
            .as_ref()
            .is_some_and(|draft| draft.plan_id == plan_id && draft.task_id == task_id);
        if !same {
            if let Some(draft) = self
                .plan_draft
                .as_ref()
                .filter(|draft| !draft.patch().is_empty())
            {
                let bytes = |draft: &PlanDraft| {
                    serde_json::to_vec(&draft.edited).map_or(0, |bytes| bytes.len())
                        + serde_json::to_vec(&draft.original).map_or(0, |bytes| bytes.len())
                };
                let retained: usize = self.parked_plan_drafts.iter().map(bytes).sum();
                if self.parked_plan_drafts.len() >= 32 || retained + bytes(draft) > 4 * 1024 * 1024
                {
                    self.status = translations::text(self.locale, "Save or restore a plan draft before opening another; the draft memory limit has been reached.").into();
                    return false;
                }
                self.parked_plan_drafts.retain(|saved| {
                    saved.plan_id != draft.plan_id || saved.task_id != draft.task_id
                });
                self.parked_plan_drafts.push_back(draft.clone());
            }
            self.plan_draft = self
                .parked_plan_drafts
                .iter()
                .position(|draft| draft.plan_id == plan_id && draft.task_id == task_id)
                .and_then(|index| self.parked_plan_drafts.remove(index));
        }
        self.entity = plan_id.into();
        self.plan_task = task_id.into();
        self.revision = revision.into();
        self.plan_title.clear();
        self.description.clear();
        true
    }
    fn load_task_contract(&mut self, task: &Value) -> bool {
        if self.task_form_dirty() {
            return false;
        }
        if task["task_id"].as_str() != Some(self.entity.as_str()) {
            return false;
        }
        let Some((form, description)) = TaskFormState::from_observed(task) else {
            return false;
        };
        self.apply_task_form(form, description);
        true
    }
    fn navigate(&mut self, page: usize, view: usize) -> bool {
        self.navigate_to(page, view, true)
    }
    fn navigate_to(&mut self, page: usize, view: usize, record_history: bool) -> bool {
        if !self.can_navigate() {
            return false;
        }
        if self.page == page && self.view == view {
            return true;
        }
        if self.retrieval_review.dirty() {
            self.status = translations::text(self.locale, "Save or discard the review before leaving.").into();
            return false;
        }
        let source_view = self.current().to_owned();
        let clear_request_detail_on_return = matches!(source_view.as_str(), "Requests" | "Active requests")
            && PAGES.get(page)
                .and_then(|(_, views)| views.get(view))
                .is_some_and(|target| matches!(*target, "Trace index" | "Service health"));
        if !self.cache_current_view() {
            return false;
        }
        if clear_request_detail_on_return {
            if let Some((_, _, cached)) = self.view_cache.iter_mut().rev().find(|(scope_id, name, _)| {
                *scope_id == self.scope_id && name == &source_view
            }) {
                // Linked traces/logs should return to the exact request row,
                // not reopen the cached request detail and bypass row focus.
                cached.record_detail = None;
            }
        }
        if record_history {
            self.history.record((self.page, self.view), (page, view));
        }
        self.drafts.created_plan = None;
        self.drafts.created_plan_task = None;
        self.shell.expanded_actions = false;
        self.shell.open_plan_editor = false;
        self.deferred_read_refresh = None;
        self.view_id = self.view_id.wrapping_add(1);
        self.page = page;
        self.view = view;
        self.restore_view(page, view);
        true
    }
    fn open_project(&mut self, ctx: &egui::Context, root: String) {
        self.open_project_view(ctx, root, "Project config");
    }
    fn open_project_view(&mut self, ctx: &egui::Context, root: String, target: &str) {
        if !self.can_navigate() {
            return;
        }
        let (page, view) = view_destination(target).expect("native project target exists");
        let target = PAGES[page].1[view];
        if root == self.repo {
            self.open_destination(ctx, page, view);
        } else {
            self.request_workspace_transition(
                ctx,
                drafts::Transition::Project {
                    root,
                    destination: Some(target),
                },
            );
        }
    }
    fn open_linked_trace(&mut self, ctx: &egui::Context, id: String) -> bool {
        if !self.can_navigate() {
            return false;
        }
        let (page, view) = view_destination("Trace index").expect("Trace index view");
        if !self.navigate(page, view) {
            return false;
        }
        self.entity = id;
        self.trace_cursor = 0;
        self.trace_before = 0;
        self.trace_content_offset = 0;
        self.trace_offset = 0;
        self.filter.clear();
        self.submit(
            ctx,
            "Trace detail".into(),
            request(
                "trace_detail",
                json!({"id": self.entity, "after": 0, "before": 0}),
            ),
        );
        true
    }
    fn open_linked_trace_content(&mut self, id: String, field: &'static str) -> bool {
        if !self.can_edit_context()
            || id.trim().is_empty()
            || !matches!(field, "request" | "output")
        {
            return false;
        }
        let (page, view) = view_destination("Trace index").expect("Trace index view");
        if !self.navigate(page, view) {
            return false;
        }
        self.entity = id;
        self.trace_cursor = 0;
        self.trace_before = 0;
        self.trace_content_field = field.into();
        self.trace_content_offset = 0;
        self.trace_offset = 0;
        self.filter.clear();
        let label = if field == "request" {
            "Read locally retained task input"
        } else {
            "Read locally retained task output"
        };
        self.confirm(
            label,
            request(
                "trace_content",
                json!({"id": self.entity, "field": field, "offset": 0, "confirmed": true}),
            ),
        );
        true
    }
    fn open_request_trace_search(&mut self, ctx: &egui::Context, request_id: String) -> bool {
        if !self.can_navigate() || request_id.trim().is_empty() {
            return false;
        }
        let Some((page, view)) = view_destination("Trace index") else {
            return false;
        };
        if !self.navigate(page, view) {
            return false;
        }
        // An exact record link must not inherit filters from an unrelated
        // trace search. Keep the request identity as the sole server filter.
        self.trace_request_id = request_id;
        self.trace_kind.clear();
        self.trace_state.clear();
        self.trace_action.clear();
        self.trace_query.clear();
        self.trace_min_ms = 0;
        self.trace_offset = 0;
        self.trace_sort = "newest".into();
        self.trace_cursor = 0;
        self.trace_before = 0;
        self.trace_content_offset = 0;
        self.entity.clear();
        self.filter.clear();
        self.clear_response();
        self.refresh(ctx);
        true
    }
    fn select_failed_request_history(&mut self) {
        self.request_fields = records::RequestFields::default();
        self.filter.clear();
        self.request_status = "failed".into();
        self.request_action.clear();
        self.request_period.clear();
        self.request_sort = "created_at".into();
        self.request_desc = true;
        self.reset_telemetry_paging();
    }
    fn reset_telemetry_paging(&mut self) {
        self.telemetry_before = 0;
        self.telemetry_page_back.clear();
    }
    fn telemetry_page_older(&mut self, cursor: i64) {
        self.telemetry_page_back.push(self.telemetry_before);
        self.telemetry_before = cursor;
    }
    fn telemetry_page_newer(&mut self) -> bool {
        let Some(cursor) = self.telemetry_page_back.pop() else {
            return false;
        };
        self.telemetry_before = cursor;
        true
    }
    fn reset_request_filters(&mut self) {
        self.request_fields = records::RequestFields::default();
        self.filter.clear();
        self.request_status = "all".into();
        self.request_action.clear();
        self.request_period.clear();
        self.request_sort = "created_at".into();
        self.request_desc = true;
        self.reset_telemetry_paging();
    }
    fn reset_work_order_filters(&mut self) {
        self.work_order_status.clear();
        self.work_order_limit = 50;
        self.work_order_offset = 0;
        self.work_order_sort = "created_at".into();
        self.work_order_descending = true;
    }
    fn reset_async_job_filters(&mut self) {
        self.async_job_offset = 0;
        self.async_job_limit = 50;
        self.async_job_state.clear();
        self.async_job_action.clear();
        self.async_job_since_seconds = 0;
        self.async_job_sort = "created_at".into();
        self.async_job_descending = true;
    }
    fn open_failed_request_history(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Requests").expect("request history view exists");
        if !self.navigate(page, view) {
            return;
        }
        self.select_failed_request_history();
        self.clear_response();
        self.refresh(ctx);
    }
    fn can_edit_context(&self) -> bool {
        self.pending.is_none() && !self.installation_open && self.drafts.pending.is_none()
    }
    fn report_missing_install(&mut self, details: &str) {
        self.installation_error = Some(details.to_owned());
        self.status = translations::text(
            self.locale,
            "Hub installation not found. Choose a trusted Hub folder and retry.",
        )
        .into();
        self.service = None;
        self.clear_response();
        self.response_error = None;
        if !self.installation_prompted && self.can_edit_context() {
            self.installation_open = true;
            self.installation_prompted = true;
        }
    }
    fn operation_conflicts(&self, key: &str) -> bool {
        key == "mutation" && self.operations.iter().any(|operation| operation.mutating)
    }
    fn operation_conflicts_in_scope(
        &self,
        key: &str,
        mutating: bool,
        conflict_scope: &str,
    ) -> bool {
        self.operations.iter().any(|operation| {
            operation.key == key
                && if mutating {
                    operation.mutating && operation.conflict_scope == conflict_scope
                } else {
                    operation.scope_id == self.scope_id
                }
        })
    }
    fn can_navigate(&self) -> bool {
        self.pending.is_none() && !self.installation_open && self.drafts.pending.is_none()
    }
    fn memory_args(&self, op: &str) -> Value {
        let mut args = json!({"root": self.repo, "scope": self.memory_scope});
        let field = match self.memory_scope.as_str() {
            "task" => Some("task_id"),
            "session" => Some("session_id"),
            "clone" => Some("clone_id"),
            "worktree" => Some("worktree_id"),
            "branch" => Some("branch"),
            _ => None,
        };
        if let Some(field) = field {
            args[field] = json!(self.memory_scope_id);
        }
        match op {
            "memory_find" => {
                args["query"] = json!(self.memory_query);
                args["key"] = json!(self.memory_search_key);
                args["status"] = json!(self.memory_status);
                args["limit"] = json!(self.memory_limit);
            }
            "memory_get" | "memory_quarantine" => {
                args["record_id"] = json!(self.memory_record_id);
                if op == "memory_quarantine" {
                    args["reason"] = json!(self.reason);
                    args["confirmed"] = json!(true);
                }
            }
            "memory_record" => {
                args["key"] = json!(self.memory_key);
                args["value"] = json!(self.memory_value);
                args["kind"] = json!(self.memory_kind);
                args["confirmed"] = json!(true);
            }
            "memory_delete" => {
                args["record_id"] = json!(self.memory_record_id);
                args["confirmed"] = json!(true);
            }
            _ => {}
        }
        args
    }
    fn async_job_inventory_request(&self) -> Value {
        request(
            "async_job",
            json!({
                "action":"inventory", "root":self.repo, "state":self.async_job_state,
                "job_action":self.async_job_action, "since_seconds":self.async_job_since_seconds,
                "limit":self.async_job_limit, "offset":self.async_job_offset,
                "sort":self.async_job_sort, "descending":self.async_job_descending,
            }),
        )
    }
    fn recovery_journal_inventory_request(&self) -> Value {
        request(
            "recovery_journal_inventory",
            json!({
                "limit": self.recovery_journal_limit, "offset": self.recovery_journal_offset,
                "state": self.recovery_journal_state, "journal_action": self.recovery_journal_action,
                "since_seconds": self.recovery_journal_since_seconds,
                "sort": "updated_at", "descending": true,
            }),
        )
    }
    fn refresh(&mut self, ctx: &egui::Context) {
        if self.refresh_selected_trace(ctx) {
            return;
        }
        let view = self.current();
        if view == "Architecture connections" {
            self.refresh_architecture(ctx);
            return;
        }
        if global_scope::plan_view(view) && self.repo.trim().is_empty() {
            self.refresh_plan_catalog(ctx);
            return;
        }
        if global_operations::kind(view).is_some() && self.repo.trim().is_empty() {
            self.refresh_global_operations_first_page(ctx);
            return;
        }
        if global_tasks::catalog_view(view) && self.repo.trim().is_empty() {
            self.refresh_global_tasks(ctx);
            return;
        }
        if view == "Agent event stream" && self.stream_id.trim().is_empty() {
            self.status =
                translations::text(self.locale, "Enter a task stream to load its events.").into();
            return;
        }
        if matches!(
            view,
            "Repair priorities" | "Agent swarms" | "Task blackboard" | "Managed processes"
        ) {
            if needs_repository(view) && self.repo.trim().is_empty() {
                self.status = translations::text(
                    self.locale,
                    "Select a repository to inspect its diagnostic data.",
                )
                .into();
                return;
            }
            if let Some(payload) = self.insight_request() {
                self.submit(ctx, view.into(), payload);
            } else {
                self.status = translations::text(
                    self.locale,
                    "Select a registered task to inspect its data.",
                )
                .into();
            }
            return;
        }
        if view == "Work orders" && self.repo.trim().is_empty() {
            self.status = translations::text(
                self.locale,
                "Select a repository root to list its work orders.",
            )
            .into();
            return;
        }
        if view == "Work Center" && self.entity.trim().is_empty() {
            self.status = translations::text(
                self.locale,
                "Select an Agent OS task ID before loading the Work Center.",
            )
            .into();
            return;
        }
        if view == "Plan execution" && self.plan_execution_id.trim().is_empty() {
            self.status = translations::text(
                self.locale,
                "Select a repository plan ID before loading execution.",
            )
            .into();
            return;
        }
        let data = match view {
            "Projects" | "Search workspaces" | "Tasks" | "Run history" | "Updates" => {
                self.inventory_request(view, false).payload
            }
            "Service health" if self.logs.choosing_source() => {
                self.submit(ctx, "Log sources".into(), log_workspace::State::sources_request());
                return;
            }
            "Service health" => {
                if !self.logs.sources_loaded() {
                    self.submit(
                        ctx,
                        "Log sources".into(),
                        log_workspace::State::sources_request(),
                    );
                }
                self.logs.tail_request(self.log_lines)
            }
            "Diagnostics" => request("doctor", json!({})),
            "Memory" => request("memory_find", self.memory_args("memory_find")),
            "Incidents" => request(
                "incident_list",
                json!({"root": self.repo, "status": self.incident_status, "limit": self.incident_limit}),
            ),
            "Plans" => {
                self.plan_request_query.clone_from(&self.plan_query);
                self.plan_request_lifecycle.clone_from(&self.plan_lifecycle);
                self.plan_request_limit = self.plan_limit;
                request(
                    "plans",
                    json!({"root": self.repo, "query": self.plan_query, "lifecycle": self.plan_lifecycle,
                        "limit": self.plan_limit, "offset": self.plan_offset}),
                )
            }
            "Plan board" => request(
                "plan_board",
                json!({"root": self.repo, "id": self.board_plan_filter, "query": self.plan_query}),
            ),
            "Session briefing" => request("session_briefing", json!({"root": self.repo})),
            "Changes & commits" => self.changes.request(&self.repo, &self.entity),
            "Work Center" => self.execution.request(view, &self.repo, &self.entity),
            "Plan execution" => self
                .execution
                .request(view, &self.repo, &self.plan_execution_id),
            "Project and diagnostics archives" => {
                if self.repo.trim().is_empty() {
                    self.status = translations::text(self.locale, "Choose a project to inspect its export contents, or export diagnostics below.").into();
                    return;
                }
                request("read", json!({"view": view, "root": self.repo}))
            }
            "Telemetry history" => request(
                "timeline_page",
                json!({"before": self.telemetry_before, "limit": self.telemetry_limit}),
            ),
            "Requests" => request(
                "timeline_page",
                json!({"before": self.telemetry_before, "limit": self.telemetry_limit, "event_type":"http", "search": self.filter.trim()}),
            ),
            "Recovery journal" => self.recovery_journal_inventory_request(),
            "Async jobs" => self.async_job_inventory_request(),
            "Work orders" => work_order_inventory_request(
                &self.repo,
                &self.work_order_status,
                self.work_order_limit,
                self.work_order_offset,
                &self.work_order_sort,
                self.work_order_descending,
            ),
            "Client integrations"
            | "Agent setup"
            | "Agent storage"
            | "Approved actions"
            | "Maintenance"
            | "Knowledge" => {
                self.submit(
                    ctx,
                    "Operator catalog".into(),
                    request("operator_catalog", json!({})),
                );
                return;
            }
            "Instruction compression" => {
                if self.entity.trim().is_empty() {
                    self.status =
                        translations::text(self.locale, "Select a staged manifest first.").into();
                    return;
                }
                self.revision.clear();
                self.submit(
                    ctx,
                    "Instruction review".into(),
                    request(
                        "instruction_manifest",
                        json!({"root":self.repo, "manifest":self.entity, "staging_dir":self.compression_staging_dir, "action":"inspect"}),
                    ),
                );
                return;
            }
            "Trace index" => request(
                "trace_page",
                json!({"offset": self.trace_offset, "kind": self.trace_kind, "state": self.trace_state, "action": self.trace_action, "request_id": self.trace_request_id, "min_duration_ms": self.trace_min_ms, "query": self.trace_query}),
            ),
            "Agent event stream" => request(
                "event_page",
                json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor}),
            ),
            "Activity" => self.current_read_request(),
            "Vision review" if self.vision_local => {
                if !self.vision_path.trim().is_empty() {
                    self.inspect_vision_file(ctx);
                }
                return;
            }
            "Vision review" => {
                let mut args = json!({});
                if let Some(cursor) = &self.vision_page_cursor {
                    args["cursor"] = cursor.clone();
                }
                self.vision_selected_bundle = None;
                self.submit(ctx, "Vision captures".into(), request("vision_artifact_list", args));
                return;
            }
            _ => self.current_read_request(),
        };
        if !self.adopt_inventory_prefetch(&data) {
            if view == "Requests" {
                self.submit_request_history_refresh(ctx, data);
            } else {
                self.submit(ctx, view.into(), data);
            }
        }
    }
}

#[cfg(test)]
mod workspace_paging_tests {
    use super::workspace_page_request;
    use crate::contracts::view_request;

    #[test]
    fn desktop_workspace_read_requests_a_bounded_stable_page() {
        let request = workspace_page_request(view_request("Search workspaces", "", ""), 200, "scan");

        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["view"], "Search workspaces");
        assert_eq!(request["args"]["limit"], 100);
        assert_eq!(request["args"]["offset"], 200);
        assert_eq!(request["args"]["query"], "scan");
    }
}
#[cfg(test)]
pub(crate) fn run_ui_frame(
    context: &egui::Context,
    input: egui::RawInput,
    mut render: impl FnMut(&mut egui::Ui),
) -> egui::FullOutput {
    let mut output = context.run_ui(input, |ui| render(ui));
    output.textures_delta.clear();
    output
}

fn install_native_window_shortcuts(ctx: &egui::Context) {
    // Winit's default macOS application menu has no Minimize item. Handle
    // Command-M before a focused text editor can consume the window shortcut.
    ctx.on_begin_pass(
        "native_window_shortcuts",
        Arc::new(|ui| {
            if ui.ctx().os() != egui::os::OperatingSystem::Mac {
                return;
            }
            let minimize = ui.input_mut(|input| {
                if !input.focused {
                    return false;
                }
                let mut minimize = false;
                input.events.retain(|event| {
                    let consumed = matches!(event, egui::Event::Key {
                        key: egui::Key::M, pressed: true, modifiers, ..
                    } if modifiers.matches_exact(egui::Modifiers::MAC_CMD));
                    minimize |= consumed;
                    !consumed
                });
                minimize
            });
            if minimize {
                ui.ctx()
                    .send_viewport_cmd(egui::ViewportCommand::Minimized(true));
            }
        }),
    );
}

fn native_options(window_visible: bool) -> eframe::NativeOptions {
    let persistence_path = std::env::var_os("LOCAL_AI_DESKTOP_STORAGE_PATH").map(|path| {
        let path = PathBuf::from(path);
        if !path.is_absolute() {
            eprintln!("LOCAL_AI_DESKTOP_STORAGE_PATH must be an absolute path.");
            std::process::exit(2);
        }
        path
    });
    eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_visible(window_visible)
            .with_inner_size(window_geometry::DEFAULT_SIZE)
            .with_min_inner_size(window_geometry::MIN_SIZE),
        renderer: eframe::Renderer::Glow,
        persistence_path,
        ..Default::default()
    }
}

fn run_desktop() -> Result<(), Box<dyn std::error::Error>> {
    let start_in_tray = !initial_window_visible(std::env::args_os().skip(1));
    let options = native_options(!start_in_tray);
    let mut instance_name = "local-ai-hub-desktop".to_owned();
    if let Some(path) = &options.persistence_path {
        use std::{
            collections::hash_map::DefaultHasher,
            hash::{Hash, Hasher},
        };

        // Isolated desktop checks must open their own window beside the installed app.
        let mut hasher = DefaultHasher::new();
        path.hash(&mut hasher);
        instance_name.push_str(&format!("-{:016x}", hasher.finish()));
    }
    let Some(instance) = single_instance::SingleInstance::acquire(&instance_name)? else {
        return Ok(());
    };
    eframe::run_native(
        "Local AI Hub",
        options,
        Box::new(move |cc| {
            instance.start_restore_listener(cc.egui_ctx.clone())?;
            Ok(Box::new(Desktop::from_creation_context(cc, start_in_tray)))
        }),
    )?;
    Ok(())
}

fn main() {
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--verify-installed")) {
        std::process::exit(installed_verification::run(std::env::args_os().skip(2)));
    }
    if let Err(error) = run_desktop() {
        let message = format!(
            "Local AI Hub could not start / Local AI Hub se nepodařilo spustit.\n\n{error}"
        );
        eprintln!("{message}");
        let _ = rfd::MessageDialog::new()
            .set_level(rfd::MessageLevel::Error)
            .set_title("Local AI Hub")
            .set_description(&message)
            .show();
        std::process::exit(1);
    }
}

fn initial_window_visible(args: impl IntoIterator<Item = std::ffi::OsString>) -> bool {
    !args
        .into_iter()
        .any(|arg| arg == std::ffi::OsStr::new("--tray"))
}

#[cfg(test)]
mod tray_startup_tests {
    use super::{initial_window_visible, Desktop};
    use std::ffi::OsString;

    #[test]
    fn creation_opens_overview_without_starting_a_service_or_duplicate_probe() {
        let mut desktop = Desktop::new();
        desktop.prepare_creation_start();

        assert_eq!(desktop.current(), "Overview");
        assert!(desktop.last_probe.elapsed() < std::time::Duration::from_secs(30));
        assert!(desktop.operations.is_empty());
        assert!(desktop.pending.is_none());
        assert_eq!(desktop.service, None);
    }

    #[test]
    fn confirmed_overview_preserves_explicit_offline_and_clears_probe_failure() {
        let mut desktop = Desktop::new();
        desktop.service = Some(true);
        desktop.probe_failed = true;

        desktop.confirm_overview_connection(&serde_json::json!({"hub_online":false}));

        assert_eq!(desktop.service, Some(false));
        assert!(!desktop.probe_failed);
    }

    #[test]
    fn reconnect_invalidates_inventory_once() {
        let mut desktop = Desktop::new();
        desktop.service = Some(false);
        desktop.inventory_loaded_at = Some(std::time::Instant::now());
        desktop.confirm_probe_connection(&serde_json::json!({"online":true}));
        assert_eq!(desktop.service, Some(true));
        assert!(desktop.inventory_loaded_at.is_none());
        assert!(desktop.reconnect_refresh_due);
        desktop.reconnect_refresh_due = false;
        desktop.confirm_probe_connection(&serde_json::json!({"online":true}));
        assert!(!desktop.reconnect_refresh_due);
    }

    #[test]
    fn scope_reset_clears_failed_probe_state_for_installation_change() {
        let mut desktop = Desktop::new();
        desktop.probe_failed = true;

        desktop.reset_scope();

        assert!(!desktop.probe_failed);
    }

    #[test]
    fn autostart_tray_argument_keeps_the_initial_window_hidden() {
        assert!(!initial_window_visible([OsString::from("--tray")]));
        assert!(initial_window_visible([OsString::from("--window")]));
    }

    #[test]
    fn tray_startup_failure_enables_the_persistent_close_warning() {
        let mut desktop = Desktop::new();

        desktop.report_tray_startup_error("fixture tray error");

        assert!(desktop.drafts.tray_unavailable_close_warning);
        assert!(desktop.status.contains("Tray unavailable:"));
        assert!(desktop.status.contains("fixture tray error"));
    }
}

#[cfg(test)]
mod read_order_tests;
#[cfg(test)]
mod request_history_tests;
#[cfg(test)]
mod tests;
#[cfg(test)]
mod ui_layout_audit;
#[cfg(test)]
mod ui_visual_review;
#[cfg(test)]
mod tray_tests;
#[cfg(test)]
mod bounded_adapter_tests {
    use super::*;

    #[test]
    fn plan_detail_keeps_edits_and_only_offers_a_verified_matching_revision() {
        let mut app = Desktop::new();
        app.entity = "p".into();
        app.plan_task = "t".into();
        let mut detail = json!({"success":true,"file_revision":"r1",
            "plan":{"id":"p","tasks":{"t":{"title":"First","description":"Example"}}}});
        app.observe_plan_detail(&detail);
        app.plan_draft.as_mut().unwrap().edited.insert("title".into(), json!("Mine"));
        app.observe_plan_detail(&detail);
        assert!(app.plan_observed_draft.is_none());
        detail["file_revision"] = json!("r2");
        detail["plan"]["tasks"]["t"]["title"] = json!("Theirs");
        for key in ["stale", "snapshot_stale", "outcome_unknown", "degraded", "in_progress"] {
            app.observe_plan_detail(&detail);
            assert_eq!(app.plan_observed_draft.as_ref().unwrap().edited["title"], "Theirs");
            let mut invalid = detail.clone();
            invalid[key] = json!(true);
            app.observe_plan_detail(&invalid);
            assert!(app.plan_observed_draft.is_none());
            assert_eq!(app.plan_draft.as_ref().unwrap().edited["title"], "Mine");
        }
        detail["plan"]["tasks"] = json!({});
        app.observe_plan_detail(&detail);
        assert!(app.plan_observed_draft.is_none());
        assert_eq!(app.plan_draft.as_ref().unwrap().revision, "r1");
    }

    #[test]
    fn adapter_deadlines_cover_longest_allowed_operations_without_unbounded_probes() {
        assert_eq!(
            transport::adapter_timeout(&request("probe", json!({}))),
            Duration::from_secs(15)
        );
        for op in ["lifecycle", "operator_run", "compare", "bundle_export"] {
            assert_eq!(
                transport::adapter_timeout(&request(op, json!({}))),
                Duration::from_secs(900)
            );
        }
        assert!(
            transport::adapter_timeout(&request("plan_bind_task", json!({})))
                > Duration::from_secs(240)
        );
        // These are the actual HTTP budgets in the Python bridge. The IPC
        // watchdog must leave time for startup, health checks and the receipt.
        for (op, args, http_budget) in [
            ("change_plan", json!({"mode":"semantic"}), 1800),
            ("benchmark_run", json!({}), 900),
            ("eval_suite", json!({}), 900),
            ("eval_drift", json!({}), 900),
            ("evaluation_report", json!({}), 120),
            ("evaluation_record", json!({}), 120),
            ("prompt_eval", json!({}), 60),
            ("semaphore_acquire", json!({"timeout":600}), 630),
        ] {
            assert!(
                transport::adapter_timeout(&request(op, args)) > Duration::from_secs(http_budget),
                "{op} must outlive its valid bridge request"
            );
        }
        assert_eq!(
            transport::adapter_timeout(&request("change_plan", json!({"mode":"summary"}))),
            Duration::from_secs(300),
        );
        assert_eq!(
            transport::adapter_timeout(&request("semaphore_acquire", json!({"timeout":u64::MAX}))),
            Duration::from_secs(660),
        );
    }

    // The test executable acts as a deliberately nonresponsive child; no
    // shell, Python dependency, or platform-specific sleep executable.
    #[test]
    fn adapter_fixture_child() {
        if std::env::var_os("LAH_TEST_HUNG_ADAPTER").is_some() {
            thread::sleep(Duration::from_secs(10));
        }
    }

    #[test]
    fn adapter_deadline_reaps_unresponsive_child_even_if_stdin_is_blocked() {
        let mut command = std::process::Command::new(std::env::current_exe().unwrap());
        command
            .args([
                "--exact",
                "bounded_adapter_tests::adapter_fixture_child",
                "--nocapture",
            ])
            .env("LAH_TEST_HUNG_ADAPTER", "1");
        let started = Instant::now();
        let error = transport::adapter_exchange(
            &mut command,
            vec![b'x'; 65_536],
            Duration::from_millis(250),
            |_| {},
        )
        .expect_err("unresponsive child must not succeed");
        assert!(error.contains("deadline exceeded"), "{error}");
        assert!(
            started.elapsed() < Duration::from_secs(5),
            "watchdog did not return promptly"
        );
    }

    #[test]
    fn oversized_output_is_drained_with_bounded_retention() {
        let bytes = vec![b'x'; 100_000];
        let mut cursor = std::io::Cursor::new(&bytes);
        let (retained, overflow) = transport::read_bounded(&mut cursor, 1024).unwrap();
        assert_eq!(retained.len(), 1024);
        assert!(overflow);
        assert_eq!(cursor.position(), bytes.len() as u64);
    }

    #[test]
    fn exact_limit_and_empty_response_are_not_overflow() {
        assert_eq!(
            transport::read_bounded(&b"abc"[..], 3).unwrap(),
            (b"abc".to_vec(), false)
        );
        assert_eq!(
            transport::read_bounded(&b""[..], 0).unwrap(),
            (Vec::new(), false)
        );
        assert_eq!(
            transport::read_bounded(&b"x"[..], 0).unwrap(),
            (Vec::new(), true)
        );
    }

    #[test]
    fn transfer_progress_accepts_only_bounded_upload_and_download_receipts() {
        assert_eq!(
            transport::parse_transfer_progress(
                br#"LOCAL_AI_PROGRESS {"direction":"upload","completed":5,"total":10}"#
            ),
            Some(TransferProgress {
                direction: "upload",
                completed: 5,
                total: 10,
            })
        );
        assert!(transport::parse_transfer_progress(
            br#"LOCAL_AI_PROGRESS {"direction":"delete","completed":1,"total":2}"#
        )
        .is_none());
        assert!(transport::parse_transfer_progress(
            br#"LOCAL_AI_PROGRESS {"direction":"download","completed":3,"total":2}"#
        )
        .is_none());
        assert_eq!(
            TransferProgress {
                direction: "download",
                completed: 11,
                total: 10,
            }
            .fraction(),
            1.0
        );
    }
}

#[cfg(test)]
mod async_status_tests {
    use super::*;

    #[test]
    fn resident_vision_prepare_completion_uses_stable_operation_identity() {
        let key = "mutation:model_manage:prepare_resident_vision";
        assert!(resident_vision_prepare_succeeded(
            key,
            &serde_json::json!({"success":true}),
        ));
        assert!(!resident_vision_prepare_succeeded(
            key,
            &serde_json::json!({"success":false}),
        ));
        assert!(!resident_vision_prepare_succeeded(
            "operation:model_manage:prepare_resident_vision",
            &serde_json::json!({"success":true}),
        ));
    }

    #[test]
    fn completed_vision_status_relocalizes_in_both_directions() {
        for (source, target) in [
            (settings::Locale::English, settings::Locale::Czech),
            (settings::Locale::Czech, settings::Locale::English),
        ] {
            for display_capped in [false, true] {
                let source_label = translations::text(source, "Load the configured vision model");
                let status = generated_response_status(
                    source,
                    source_label,
                    GeneratedResponseStatus::Completed,
                    display_capped,
                );
                assert_eq!(
                    relocalize_cached_response_status(&status, source, target, "Model inventory",),
                    Some(generated_response_status(
                        target,
                        "Load the configured vision model",
                        GeneratedResponseStatus::Completed,
                        display_capped,
                    )),
                );
            }
        }
    }

    #[test]
    fn failed_cached_status_relocalizes_in_both_directions_and_rejects_unrelated_text() {
        for (source, target) in [
            (settings::Locale::English, settings::Locale::Czech),
            (settings::Locale::Czech, settings::Locale::English),
        ] {
            for display_capped in [false, true] {
                let status = generated_response_status(
                    source,
                    "Trace index",
                    GeneratedResponseStatus::Failed,
                    display_capped,
                );
                assert_eq!(
                    relocalize_cached_response_status(&status, source, target, "Trace index",),
                    Some(generated_response_status(
                        target,
                        "Trace index",
                        GeneratedResponseStatus::Failed,
                        display_capped,
                    )),
                );
            }
        }
        assert_eq!(
            relocalize_cached_response_status(
                "unrelated status text",
                settings::Locale::English,
                settings::Locale::Czech,
                "Trace index",
            ),
            None,
        );
    }

    #[test]
    fn restored_trace_index_relocalizes_only_exact_cached_trace_detail_status() {
        let english_detail = generated_response_status(
            settings::Locale::English,
            "Trace detail",
            GeneratedResponseStatus::Received,
            false,
        );
        let expected_detail = generated_response_status(
            settings::Locale::Czech,
            "Trace detail",
            GeneratedResponseStatus::Received,
            false,
        );
        assert_eq!(
            relocalize_cached_response_status(
                &english_detail,
                settings::Locale::English,
                settings::Locale::Czech,
                "Trace index",
            ),
            Some(expected_detail),
        );

        let english_index = generated_response_status(
            settings::Locale::English,
            "Trace index",
            GeneratedResponseStatus::Received,
            false,
        );
        assert_eq!(
            relocalize_cached_response_status(
                &english_index,
                settings::Locale::English,
                settings::Locale::Czech,
                "Trace index",
            ),
            Some(generated_response_status(
                settings::Locale::Czech,
                "Trace index",
                GeneratedResponseStatus::Received,
                false,
            )),
        );
        assert_eq!(
            relocalize_cached_response_status(
                &english_detail,
                settings::Locale::English,
                settings::Locale::Czech,
                "Projects",
            ),
            None,
        );
        assert_eq!(
            relocalize_cached_response_status(
                "Arbitrary cached English status",
                settings::Locale::English,
                settings::Locale::Czech,
                "Trace index",
            ),
            None,
        );
    }

    #[test]
    fn reset_agent_assets_receipt_is_visible_only_in_its_own_settings_scope() {
        for mode in ["current", "background", "other_scope", "malformed"] {
            let mut app = Desktop::ready_for_test();
            let (page, settings_view) = view_destination("Settings").unwrap();
            assert!(app.navigate(page, settings_view));
            let scope = app.scope_id;
            let issued_view = app.view_id;
            app.settings_draft = settings::Draft::from_response(&json!({
                "success":true,"config":{"hardware":{"profile":"high"}},
                "settings_provenance":{"revision":"a".repeat(64),"entries":[]}
            }));
            if matches!(mode, "background" | "other_scope") {
                let (page, view) = view_destination("Overview").unwrap();
                assert!(app.navigate(page, view));
            }
            if mode == "other_scope" {
                app.scope_id = scope.wrapping_add(1);
            }
            let payload = request("config_reset", json!({
                "expected_revision":"a".repeat(64),"confirmed":true
            }));
            let (key, mutating) = request_operation_key(&payload);
            let (sender, receiver) = mpsc::channel();
            app.next_request_id = 2;
            app.operation_views.insert(1, issued_view);
            app.operations.push(RunningOperation {
                request_id: 1, scope_id: scope, key, conflict_scope: String::new(),
                label: "Reset configuration overrides".into(), mutating,
                lifecycle_restart: false, receiver,
            });
            sender.send(Completed {
                request_id: 1, scope_id: scope, view_id: issued_view,
                label: "Reset configuration overrides".into(),
                result: Ok(json!({
                    "success":true,"reset":true,"restart_required":true,
                    "revision":"b".repeat(64),
                    "agent_assets":{
                        "status":"pending_restart_and_refresh",
                        "settings_revision":"b".repeat(64),
                        "published":mode == "malformed"
                    }
                })),
                probe:false, live:false,
            }).unwrap();
            app.receive();
            let has_receipt = |draft: &settings::Draft| {
                draft.agent_assets_notice().contains("required a Hub restart")
            };
            assert_eq!(has_receipt(&app.settings_draft), mode == "current", "{mode}");
            if let Some((_, _, cached)) = app.view_cache.iter().find(|(owner, name, _)| {
                *owner == scope && name == "Settings"
            }) {
                assert_eq!(has_receipt(&cached.settings_draft), mode == "background", "{mode}");
            } else {
                assert!(!matches!(mode, "background" | "other_scope"));
            }
        }
    }

    #[test]
    fn graph_history_observes_only_accepted_and_current_desktop_requests() {
        let mut app = Desktop::ready_for_test();
        app.repo = "/fixture-graph".into();
        (app.page, app.view) = view_destination("Knowledge").unwrap();
        let ctx = egui::Context::default();
        let prefix = "business logic python calls";
        let rev = "e".repeat(64);
        let q3 = format!("{prefix} page 3 {rev}");
        let q6 = format!("{prefix} page 6 {rev}");
        let page = |offset: u64| {
            let count = if offset == 6 { 2 } else { 3 };
            let mut draft = json!({"status":"source_candidates","generation_method":"source_candidates",
                "epistemic_class":"source_observation","freshness":"matching_sources",
                "python_graph":{"scanned_files":1},"relationships":vec![json!({});count as usize],
                "claim_page":{"offset":offset,"count":count,"total":8,"revision":rev}});
            if offset > 0 {
                draft["previous_query"] = json!(format!("{prefix} page {} {rev}", offset.saturating_sub(count)));
            }
            if offset + count < 8 {
                draft["next_query"] = json!(format!("{prefix} page {} {rev}", offset + count));
            }
            json!({"success":true,"records":[],"query_mode":"business_logic_overview","business_logic_draft":draft})
        };
        let request_page = |query: &str, root: &str| operator_request("Knowledge query", root,
            json!({"query":query,"limit":"8"}), false);
        for (query, offset) in [(prefix, 0), (q3.as_str(), 3)] {
            app.knowledge_query = query.to_owned();
            let request = request_page(query, &app.repo);
            let before = app.next_request_id;
            app.submit(&ctx, "Knowledge query".into(), request);
            let id = app.next_request_id;
            assert_ne!(id, before);
            let sender = app.test_transport.as_mut().unwrap().remove(&id).unwrap();
            sender.send(Completed {request_id:id,scope_id:app.scope_id,view_id:app.view_id,
                label:"Knowledge query".into(),result:Ok(page(offset)),probe:false,live:false}).unwrap();
            app.receive();
        }
        let previous = |app: &Desktop| app.knowledge_workflow.graph_previous(
            app.scope_id, app.view_id, &app.repo, &q3, &page(3)["business_logic_draft"]);
        assert_eq!(previous(&app), Some((format!("{prefix} page 0 {rev}"), 8)));
        let request = request_page(&q6, &app.repo);
        app.pending = Some(Pending {label:"fixture confirmation".into(), payload:json!({})});
        let before = app.next_request_id;
        app.submit(&ctx, "Knowledge query".into(), request.clone());
        assert_eq!(app.next_request_id, before);
        assert!(previous(&app).is_some());
        app.pending = None;
        app.submit(&ctx, "Knowledge query".into(), request);
        let id = app.next_request_id;
        let old_view = app.view_id;
        let sender = app.test_transport.as_mut().unwrap().remove(&id).unwrap();
        app.view_id = app.view_id.wrapping_add(1);
        sender.send(Completed {request_id:id,scope_id:app.scope_id,view_id:old_view,
            label:"Knowledge query".into(),result:Ok(page(6)),probe:false,live:false}).unwrap();
        app.receive();
        assert!(previous(&app).is_none());
    }

    #[test]
    fn cached_business_progress_receipt_never_replaces_primary_inventory_or_crosses_scope() {
        for mode in ["recorded", "missing", "wrong_root", "failure", "other_scope", "other_view", "registry_changed"] {
            let mut app = Desktop::ready_for_test();
            let root = "/fixture/a".to_owned();
            let scope = app.scope_id;
            let view = app.view_id;
            let snapshot = json!({"projects":[{"root":root,"phase":"inventory"}]});
            app.snapshot = Some(snapshot.clone());
            app.snapshot_view = "Projects".into();
            app.latest_view_read = Some((scope, view, 99));
            let (sender, receiver) = mpsc::channel();
            app.next_request_id = 2;
            app.operation_views.insert(1, view);
            app.operations.push(RunningOperation {
                request_id: 1, scope_id: scope,
                key: "preprocess_business_progress:fixture".into(),
                conflict_scope: root.clone(), label: "Read cached business progress".into(),
                mutating: false, lifecycle_restart: false, receiver,
            });
            if mode == "other_scope" { app.scope_id = scope.wrapping_add(1); }
            if mode == "other_view" { app.view_id = view.wrapping_add(1); }
            if mode == "registry_changed" { app.invalidate_project_registry(); }
            let progress = json!({"scope":"selected_project_cached_card_metadata",
                "state":"recorded","source_freshness_checked":false,
                "source_scan":{"status":"complete","scanned_files":0}});
            sender.send(Completed {
                request_id: 1, scope_id: scope, view_id: view, label: "Read cached business progress".into(),
                result: if mode == "failure" { Err("fixture unavailable".into()) } else {
                    Ok(json!({"success":true,"root":if mode == "wrong_root" { "/fixture/b" } else { root.as_str() },
                        "business_logic_progress":if mode == "missing" { Value::Null } else { progress.clone() }}))
                }, probe: false, live: false,
            }).unwrap();
            app.receive();
            if mode != "registry_changed" { assert_eq!(app.snapshot.as_ref(), Some(&snapshot)); }
            assert_eq!(app.latest_view_read, Some((scope, view, 99)));
            match mode {
                "other_scope" | "other_view" => assert!(app.project_business_progress.is_empty()),
                "recorded" => assert_eq!(app.project_business_progress[&root].3.as_ref(), Some(&progress)),
                "missing" => assert_eq!(app.project_business_progress[&root].3.as_ref(), Some(&Value::Null)),
                _ => assert!(app.project_business_progress[&root].3.is_none()),
            }
        }
        let (_, mutating) = request_operation_key(&request("preprocess_business_progress", json!({"root":"/fixture/a"})));
        assert!(!mutating);
        let mut app = Desktop::ready_for_test();
        let owner = (app.scope_id, app.view_id, 99);
        app.latest_view_read = Some(owner);
        let payload = request("preprocess_business_progress", json!({"root":"/fixture/a"}));
        let ctx = egui::Context::default();
        app.submit(&ctx, "Read cached business progress".into(), payload.clone());
        assert_eq!(app.latest_view_read, Some(owner));
        assert_eq!(app.operations.len(), 1);
        assert!(!app.operations[0].mutating);
        assert_eq!(app.operations[0].conflict_scope, "/fixture/a");
        app.submit(&ctx, "Read cached business progress".into(), payload);
        assert_eq!(app.operations.len(), 1);
    }

    #[test]
    fn stored_vector_receipt_is_scoped_and_never_promotes_unknown_counts() {
        for mode in ["measured", "zero", "wrong_root", "foreign_extra", "duplicate", "unknown",
            "other_scope", "other_view", "registry_changed", "inconsistent_counts", "overflow_counts",
            "stale", "outcome_unknown", "failure"] {
            let mut app = Desktop::ready_for_test();
            let root = "/fixture/a".to_owned();
            let scope = app.scope_id;
            let view_id = app.view_id;
            let (sender, receiver) = mpsc::channel();
            app.next_request_id = 2;
            app.operation_views.insert(1, view_id);
            app.operations.push(RunningOperation {
                request_id: 1, scope_id: scope,
                key: "preprocess_vector_coverage:fixture".into(),
                conflict_scope: root.clone(), label: "Measure stored vectors".into(),
                mutating: false, lifecycle_restart: false, receiver,
            });
            if mode == "other_scope" { app.scope_id = scope.wrapping_add(1); }
            if mode == "other_view" { app.view_id = view_id.wrapping_add(1); }
            if mode == "registry_changed" { app.invalidate_project_registry(); }
            let row = json!({
                "root":if mode == "wrong_root" { "/fixture/b" } else { root.as_str() },
                "rag_vector_coverage_scope":"workspace",
                "rag_vector_coverage_state":if mode == "unknown" { "unknown" } else { "measured" },
                "rag_vector_chunks":if mode == "overflow_counts" { u64::MAX } else if mode == "zero" { 0u64 } else { 3u64 },
                "rag_empty_vector_chunks":if mode == "zero" { 0u64 } else { 1u64 },
                "rag_chunks":if mode == "inconsistent_counts" { 5u64 }
                    else if matches!(mode, "overflow_counts" | "zero") { 0u64 } else { 4u64 }
            });
            let mut rows = vec![row.clone()];
            if mode == "duplicate" { rows.push(row); }
            if mode == "foreign_extra" { rows.push(json!({"root":"/fixture/b"})); }
            sender.send(Completed {
                request_id: 1, scope_id: scope, view_id, label: "Measure stored vectors".into(),
                result: if mode == "failure" { Err("fixture unavailable".into()) } else {
                    Ok(json!({"success":true,"snapshot_stale":mode == "stale",
                        "outcome_unknown":mode == "outcome_unknown","projects":rows}))
                }, probe: false, live: false,
            }).unwrap();
            app.receive();
            match mode {
                "other_scope" | "other_view" => assert!(app.project_vector_coverage.is_empty()),
                "measured" | "zero" => {
                    let receipt = &app.project_vector_coverage[&root];
                    assert_eq!(receipt.measurement["vectors"], if mode == "zero" { 0 } else { 3 });
                    assert_eq!(receipt.last_verified.as_ref().unwrap().0, 1);
                }
                _ => {
                    let receipt = &app.project_vector_coverage[&root];
                    assert_eq!(receipt.measurement["state"], "unknown");
                    assert!(receipt.last_verified.is_none());
                }
            }
        }
        let (_, mutating) = request_operation_key(&request("preprocess_vector_coverage", json!({"root":"/fixture/a"})));
        assert!(!mutating);
    }

    #[test]
    fn stored_vector_failed_read_retains_only_same_registry_historical_receipt() {
        let root = "/fixture/a".to_owned();
        for changed in [false, true] {
            let mut app = Desktop::ready_for_test();
            let scope = app.scope_id;
            let view = app.view_id;
            let measured = json!({"state":"measured","vectors":3,"empty":1});
            app.project_vector_coverage.insert(root.clone(), StoredVectorCoverageReceipt {
                scope_id:scope,request_id:1,measurement:measured.clone(),
                last_verified:Some((1,measured.clone())),
            });
            app.next_request_id = 2;
            if changed { app.invalidate_project_registry(); }
            app.next_request_id = 4;
            let (sender,receiver) = mpsc::channel();
            app.operation_views.insert(3,view);
            app.operations.push(RunningOperation {
                request_id:3,scope_id:scope,key:"preprocess_vector_coverage:fixture".into(),
                conflict_scope:root.clone(),label:"Measure stored vectors".into(),mutating:false,
                lifecycle_restart:false,receiver,
            });
            sender.send(Completed {request_id:3,scope_id:scope,view_id:view,
                label:"Measure stored vectors".into(),result:Err("fixture unavailable".into()),
                probe:false,live:false}).unwrap();
            app.receive();
            let receipt = &app.project_vector_coverage[&root];
            assert_eq!(receipt.measurement["state"], "unknown");
            if changed { assert!(receipt.last_verified.is_none()); }
            else { assert_eq!(receipt.last_verified, Some((1,measured.clone()))); }
        }
    }

    #[test]
    fn structural_route_receipt_updates_only_scoped_status_and_keeps_unsaved_toml() {
        for mode in ["success", "unknown", "other_scope"] {
            let mut app = Desktop::ready_for_test();
            app.repo = "/fixture/a".into();
            let (page, view) = view_destination("Project config").unwrap();
            app.navigate(page, view);
            let root = app.repo.clone();
            let config = json!({"success":true,"root":root,"config_revision":"r1",
                "settings":{"exclude_paths":["existing"],"force_include_paths":[],"model_profile":"balanced"},
                "rag_route_project":{"root":root,"available":true,"route":{"recorded_status":"not_requested"}},
                "rag_route_devices":["NPU.0"]});
            app.observe_project_settings(&config);
            app.snapshot = Some(config.clone());
            app.snapshot_view = "Project config".into();
            app.project_config_exclude_paths = "unsaved".into();
            let baseline = app.project_config_baseline.clone();
            let scope = app.scope_id;
            let view_id = app.view_id;
            let (sender, receiver) = mpsc::channel();
            app.operation_views.insert(1, view_id);
            app.operations.push(RunningOperation {request_id:1,scope_id:scope,
                key:"mutation:rag_route_action".into(),conflict_scope:root.clone(),label:"Prepare E5".into(),
                mutating:true,lifecycle_restart:false,receiver});
            if mode == "other_scope" {
                app.scope_id = app.scope_id.wrapping_add(1);
                app.repo = "/fixture/b".into();
                app.snapshot.as_mut().unwrap()["root"] = json!(app.repo);
            }
            sender.send(Completed {request_id:1,scope_id:scope,view_id,label:"Prepare E5".into(),
                result: if mode == "unknown" {Err("outcome unknown: receipt lost".into())} else {
                    Ok(json!({"success":true,"root":root,"rag_route_project":{"root":root,"available":true,
                        "route":{"recorded_status":"pending","route_request_id":"a".repeat(32)}}}))
                },probe:false,live:false}).unwrap();
            app.receive();
            assert_eq!(app.project_config_exclude_paths, "unsaved");
            assert_eq!(app.project_config_baseline, baseline);
            assert_eq!(app.project_config_revision, "r1");
            let observed = app.snapshot.as_ref().unwrap();
            assert_eq!(observed["settings"], config["settings"]);
            assert_eq!(app.snapshot_view,"Project config");
            match mode {
                "success" => assert_eq!(observed["rag_route_project"]["route"]["recorded_status"], "pending"),
                "unknown" => assert_eq!(observed["rag_route_project"]["available"], false),
                _ => assert_eq!(observed["rag_route_project"], config["rag_route_project"]),
            }
            assert!(app.background_results.contains_key(&1));
        }
    }

    #[test]
    fn localized_archive_dispatch_keeps_password_only_in_current_receipt() {
        let locale = settings::Locale::Czech;
        assert_eq!(
            operation_result_label(locale, Some("bundle_export"), "Exportovat projekt".into()),
            "Export project"
        );
        assert_eq!(
            operation_result_label(locale, Some("bundle_import"), "Importovat projekt".into()),
            "Import project"
        );
        let label = operation_result_label(
            locale,
            Some("diagnostics_export"),
            "Exportovat šifrovanou diagnostiku".into(),
        );
        assert_eq!(label, "Export encrypted diagnostics");

        for current_view in [true, false] {
            let mut app = Desktop::new();
            app.locale = locale;
            let scope_id = app.scope_id;
            let view_id = if current_view {
                app.view_id
            } else {
                app.view_id.wrapping_add(1)
            };
            let (sender, receiver) = mpsc::channel();
            sender
                .send(Completed {
                    request_id: 1,
                    scope_id,
                    view_id,
                    label: label.clone(),
                    result: Ok(json!({
                        "success": true, "file": "support.zip", "bytes": 128,
                        "archive_password": "fixture-password"
                    })),
                    probe: false,
                    live: false,
                })
                .unwrap();
            app.operations.push(RunningOperation {
                request_id: 1,
                scope_id,
                key: "mutation:diagnostics_export:null".into(),
                conflict_scope: app.repo.clone(),
                label: label.clone(),
                mutating: true,
                lifecycle_restart: false,
                receiver,
            });
            app.receive();

            assert!(app.rows.iter().all(
                |row| row.path != "archive_password" && !row.value.contains("fixture-password")
            ));
            if current_view {
                assert_eq!(app.snapshot_view, label);
                assert_eq!(
                    app.snapshot.as_ref().unwrap()["archive_password"],
                    "fixture-password"
                );
            } else {
                assert!(app.background_results[&1]
                    .result
                    .as_ref()
                    .unwrap()
                    .get("archive_password")
                    .is_none());
            }
        }
    }

    #[test]
    fn user_status_uses_operation_labels_without_request_ids() {
        assert_eq!(
            operation_result_label(
                settings::Locale::Czech,
                None,
                "Model inventory".into(),
            ),
            "Nainstalované modely"
        );
        assert_eq!(
            operation_result_label(
                settings::Locale::Czech,
                None,
                "Unlisted operation".into(),
            ),
            "Unlisted operation"
        );
        let mismatch = identity_mismatch_status(settings::Locale::English, "Plan board");
        let previous_view = retained_result_status(
            settings::Locale::English,
            "Plan board",
            "completed successfully",
            false,
        );
        let previous_scope =
            retained_result_status(settings::Locale::English, "Plan board", "failed", true);

        assert!(mismatch.contains("Plan board") && mismatch.contains("outcome unknown"));
        assert!(previous_view.contains("previous view; result retained"));
        assert!(previous_scope.contains("previous repository scope; result retained"));
        for message in [mismatch, previous_view, previous_scope] {
            assert!(!message.contains("request "));
        }

        assert!(identity_mismatch_status(settings::Locale::Czech, "Plán")
            .contains("výsledek není znám"));
        assert!(
            retained_result_status(settings::Locale::Czech, "Plán", "failed", false)
                .contains("předchozím zobrazení")
        );
    }
}
