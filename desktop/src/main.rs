#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

mod records;
mod settings;
mod summary;
mod trace;
mod transport;
mod views;
mod window;

use eframe::egui;
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    path::PathBuf,
    sync::{mpsc, Arc, Mutex},
    thread,
    time::{Duration, Instant},
};
use transport::{Install, TransferProgress};

const PRICING_PROFILE_STORAGE_KEY: &str = "telemetry_pricing_profile";

fn load_pricing_profile(storage: Option<&dyn eframe::Storage>) -> String {
    storage
        .and_then(|storage| storage.get_string(PRICING_PROFILE_STORAGE_KEY))
        .unwrap_or_default()
}

fn save_pricing_profile(storage: &mut dyn eframe::Storage, profile: &str) {
    storage.set_string(PRICING_PROFILE_STORAGE_KEY, profile.to_owned());
}

const PAGES: &[(&str, &[&str])] = &[
    ("Overview", &["Overview", "Hardware", "GPU"]),
    (
        "Requests",
        &[
            "Requests",
            "Active requests",
            "Scheduler queue",
            "Scheduler running",
            "Async jobs",
            "Work orders",
            "Trace index",
            "Endpoint analytics",
            "Telemetry history",
        ],
    ),
    (
        "Tasks",
        &[
            "Tasks",
            "Memory",
            "Incidents",
            "Vision review",
            "Run history",
        ],
    ),
    (
        "Coordination",
        &[
            "Plans",
            "Plan board",
            "Semaphores",
            "File leases",
            "Worktrees",
            "Session briefing",
        ],
    ),
    ("Projects", &["Projects", "Project config"]),
    ("Commands", &["Commands", "Approved actions", "Worktrees"]),
    (
        "Models & search",
        &[
            "Models & search",
            "Search workspaces",
            "Model configuration",
            "Model inventory",
            "Resident inventory",
            "Ollama management",
            "Benchmark",
            "Telemetry report",
            "Model statistics",
            "Execution profiles",
            "Cache layers",
            "Agent statistics",
            "Execution routes",
            "Laya",
            "Laya capture",
        ],
    ),
    (
        "Service health",
        &[
            "Runtime health",
            "Service health",
            "Process sessions",
            "Recent errors",
            "Recovery journal",
            "Diagnostics",
            "Audit",
            "Agent storage",
            "Maintenance",
        ],
    ),
    (
        "Settings",
        &[
            "Settings",
            "Settings — activity mode",
            "Updates",
            "Agent setup",
            "Client integrations",
            "Instruction compression",
        ],
    ),
    ("Activity", &["Activity", "Agent event stream"]),
    ("Transfers", &["Project and diagnostics archives"]),
    ("Knowledge", &["Knowledge"]),
];

fn knowledge_operation_id_is_unique(operation_id: &str, known_ids: &[&str]) -> bool {
    let operation_id = operation_id.trim();
    operation_id.is_empty()
        || known_ids
            .iter()
            .filter(|candidate| candidate.trim() == operation_id)
            .count()
            == 1
}

const OVERVIEW_DRILLDOWNS: &[(&str, &str)] = &[
    ("Active API requests", "Active requests"),
    ("Queued work", "Scheduler queue"),
    ("Running work", "Scheduler running"),
    ("Async jobs", "Async jobs"),
    ("Work orders", "Work orders"),
    ("Health and dependencies", "Runtime health"),
    ("Endpoint analytics", "Endpoint analytics"),
    ("Model and route utilization", "Model statistics"),
    ("Cache layers", "Cache layers"),
    ("Token efficiency", "Telemetry report"),
    ("Hardware and accelerators", "Hardware"),
    ("Preprocessing projects", "Projects"),
];

fn view_destination(target: &str) -> Option<(usize, usize)> {
    PAGES.iter().enumerate().find_map(|(page, (_, views))| {
        views
            .iter()
            .position(|candidate| *candidate == target)
            .map(|view| (page, view))
    })
}

fn board_density(compact: bool) -> (f32, usize, f32) {
    if compact {
        (130.0, 48, 2.0)
    } else {
        (190.0, 80, 8.0)
    }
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
const KNOWLEDGE_OPERATIONS: &[&str] = &[
    "Knowledge catalog",
    "Knowledge query",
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
const MAX_ROWS: usize = 12_000;

#[derive(Clone)]
struct Row {
    path: String,
    value: String,
}

fn flatten(value: &Value, path: &str, depth: usize, rows: &mut Vec<Row>) {
    if rows.len() >= MAX_ROWS {
        return;
    }
    if depth >= 16 {
        rows.push(Row {
            path: path.into(),
            value: "[Nested data omitted]".into(),
        });
        return;
    }
    match value {
        Value::Object(items) if !items.is_empty() => {
            for (key, item) in items {
                let next = if path.is_empty() {
                    key.clone()
                } else {
                    format!("{path}.{key}")
                };
                flatten(item, &next, depth + 1, rows);
                if rows.len() >= MAX_ROWS {
                    break;
                }
            }
        }
        Value::Array(items) if !items.is_empty() => {
            for (index, item) in items.iter().enumerate() {
                flatten(item, &format!("{path}[{index}]"), depth + 1, rows);
                if rows.len() >= MAX_ROWS {
                    break;
                }
            }
        }
        _ => {
            let value = value
                .as_str()
                .map(str::to_owned)
                .unwrap_or_else(|| value.to_string());
            rows.push(Row {
                path: path.into(),
                value,
            });
        }
    }
}
fn request(op: &str, args: Value) -> Value {
    json!({"op": op, "args": args})
}
fn semaphore_acquire_request(
    name: &str,
    owner: &str,
    capacity: i64,
    ttl_seconds: i64,
    timeout: i64,
) -> Value {
    request(
        "semaphore_acquire",
        json!({"name": name, "id": owner,
        "capacity": capacity, "ttl_seconds": ttl_seconds, "timeout": timeout,
        "confirmed": true}),
    )
}
fn incident_record_args(
    operation_class: &str,
    error_class: &str,
    redacted_message: &str,
    root_cause: &str,
    verified_fix: &str,
    resolved: bool,
    confidence: f64,
) -> Value {
    json!({"operation_class": operation_class, "error_class": error_class,
        "redacted_message": redacted_message, "root_cause": root_cause,
        "verified_fix": verified_fix, "resolved": resolved, "confidence": confidence})
}
fn operator_request(name: &str, root: &str, fields: Value, confirmed: bool) -> Value {
    request(
        "operator_run",
        json!({"name": name, "root": root, "fields": fields, "confirmed": confirmed}),
    )
}
fn operator_scope_root<'a>(name: &str, root: &'a str, fields: &Value) -> &'a str {
    if name == "Stage compressed instructions" && fields["all-agents"] == true {
        ""
    } else {
        root
    }
}
fn instruction_stage_request(
    root: &str,
    model: &str,
    staging_dir: &str,
    all_agents: bool,
) -> Value {
    let mut fields = json!({"model": model, "all-agents": all_agents});
    if !staging_dir.trim().is_empty() {
        fields["staging-dir"] = json!(staging_dir);
    }
    operator_request(
        "Stage compressed instructions",
        if all_agents { "" } else { root },
        fields,
        true,
    )
}

fn project_config_lines(value: &str) -> Vec<String> {
    value
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .map(str::to_owned)
        .collect()
}

fn project_config_update_patch(
    baseline: &Value,
    exclude_paths: &str,
    force_include_paths: &str,
    model_profile: &str,
) -> Value {
    let mut patch = serde_json::Map::new();
    let excludes = project_config_lines(exclude_paths);
    let includes = project_config_lines(force_include_paths);
    if baseline["exclude_paths"] != json!(excludes) {
        patch.insert("exclude_paths".into(), json!(excludes));
    }
    if baseline["force_include_paths"] != json!(includes) {
        patch.insert("force_include_paths".into(), json!(includes));
    }
    if baseline["model_profile"].as_str() != Some(model_profile) {
        patch.insert("model_profile".into(), json!(model_profile));
    }
    Value::Object(patch)
}

fn project_config_update_request(root: &str, revision: &str, patch: Value) -> Value {
    request(
        "project_config_update",
        json!({"root": root, "expected_revision": revision, "patch": patch, "confirmed": true}),
    )
}

struct TaskCreateInput<'a> {
    root: &'a str,
    goal: &'a str,
    criteria: &'a str,
    scope: &'a str,
    risk_profile: &'a str,
    description: &'a str,
    non_goals: &'a str,
    constraints: &'a str,
    session_id: &'a str,
    slo_json: &'a str,
}

fn task_create_payload(input: TaskCreateInput<'_>) -> Result<Value, String> {
    let slo_profile = if input.slo_json.trim().is_empty() {
        json!({})
    } else {
        let value: Value = serde_json::from_str(input.slo_json)
            .map_err(|error| format!("SLO profile must be a JSON object: {error}"))?;
        if !value.is_object() {
            return Err("SLO profile must be a JSON object".into());
        }
        value
    };
    let lines = |value: &str| {
        value
            .lines()
            .map(str::trim)
            .filter(|line| !line.is_empty())
            .map(str::to_owned)
            .collect::<Vec<_>>()
    };
    let mut context = serde_json::Map::new();
    if !input.session_id.trim().is_empty() {
        context.insert("session_id".into(), json!(input.session_id.trim()));
    }

    Ok(request(
        "task_create",
        json!({
            "root": input.root,
            "contract": {
                "goal": input.goal,
                "acceptance_criteria": lines(input.criteria),
                "scope": input.scope,
                "risk_profile": input.risk_profile,
                "description": input.description,
                "non_goals": lines(input.non_goals),
                "constraints": lines(input.constraints),
                "slo_profile": slo_profile
            },
            "context": context,
            "confirmed": true
        }),
    ))
}

fn task_revision_payload(
    input: TaskCreateInput<'_>,
    task_id: &str,
    reason: &str,
    expected_revision: &str,
) -> Result<Value, String> {
    let revision = expected_revision
        .trim()
        .parse::<u64>()
        .ok()
        .filter(|value| *value > 0)
        .ok_or_else(|| "Inspect task and enter its positive contract revision".to_string())?;
    let session_id = input.session_id.trim().to_owned();
    let mut payload = task_create_payload(input)?;
    payload["op"] = json!("task");
    let args = payload["args"]
        .as_object_mut()
        .ok_or_else(|| "Task revision payload is invalid".to_string())?;
    args.insert("action".into(), json!("revise"));
    args.insert("id".into(), json!(task_id));
    args.insert("reason".into(), json!(reason));
    args.insert("expected_revision".into(), json!(revision));
    args.get_mut("context")
        .and_then(Value::as_object_mut)
        .ok_or_else(|| "Task revision context is invalid".to_string())?
        .insert("session_id".into(), json!(session_id));
    Ok(payload)
}

// The confirmation shows the exact target and reviewed mutation fields.
// Never dump an arbitrary request (e.g. image bytes, archive passwords).
fn confirmation_items(payload: &Value) -> Vec<(String, String)> {
    let args = &payload["args"];
    if payload["op"] == "operator_run" {
        let mut items = Vec::new();
        for key in ["root", "name"] {
            if let Some(value) = args.get(key).and_then(Value::as_str) {
                if key == "root" && value.is_empty() {
                    continue;
                }
                items.push((key.into(), value.into()));
            }
        }
        if let Some(fields) = args["fields"].as_object() {
            for (key, value) in fields {
                let text = value
                    .as_str()
                    .map(str::to_owned)
                    .unwrap_or_else(|| value.to_string());
                items.push((key.clone(), text));
            }
        }
        return items;
    }
    if payload["op"] == "task_create" || payload["args"]["action"] == "revise" {
        let mut items = Vec::new();
        if let Some(root) = args["root"].as_str() {
            items.push(("root".into(), root.into()));
        }
        if payload["args"]["action"] == "revise" {
            for key in ["id", "reason", "expected_revision"] {
                if let Some(value) = args[key].as_str() {
                    items.push((key.into(), value.into()));
                } else if let Some(value) = args[key].as_u64() {
                    items.push((key.into(), value.to_string()));
                }
            }
        }
        for key in [
            "goal",
            "acceptance_criteria",
            "scope",
            "risk_profile",
            "description",
            "non_goals",
            "constraints",
            "slo_profile",
        ] {
            if let Some(value) = args["contract"].get(key) {
                let text = value
                    .as_str()
                    .map(str::to_owned)
                    .unwrap_or_else(|| value.to_string());
                items.push((format!("contract.{key}"), text));
            }
        }
        if let Some(session_id) = args["context"]["session_id"].as_str() {
            items.push(("session_id".into(), session_id.into()));
        }
        return items;
    }
    [
        "root",
        "id",
        "task_id",
        "execution_id",
        "action",
        "file",
        "revision",
        "version",
        "manifest",
        "manifest_sha256",
        "staging_dir",
        "image_sha256",
        "key",
        "status",
        "scope",
        "kind",
        "name",
        "client",
        "model",
        "mode",
        "stream",
        "session_id",
        "record_id",
        "owner",
        "clone_id",
        "worktree_id",
        "branch",
        "global",
        "purge",
        "capacity",
        "title",
        "description",
        "criteria",
        "next_action",
        "accountable_role",
        "blocker",
        "lifecycle",
        "default_target_ref",
        "work_phase",
        "order",
        "depends_on_json",
        "goal",
        "risk",
        "reason",
        "non_goals",
        "constraints",
        "slo",
        "resolution",
        "message",
        "root_cause",
        "fix",
        "feature",
        "enabled",
        "prompt",
        "template",
        "variables_json",
        "suite_name",
        "num_tokens",
        "context_tokens",
        "quality_pass",
        "test_pass",
        "duration_ms",
    ]
    .iter()
    .filter_map(|key| {
        let value = args.get(*key)?;
        if value.is_null() {
            return None;
        }
        let text = value
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| value.to_string());
        Some(((*key).to_owned(), text))
    })
    .collect()
}
fn view_request(view: &str, root: &str, id: &str) -> Value {
    let op = match view {
        "Updates" => "update_status",
        "Plans" => "plans",
        "Plan board" => "plan_board",
        "Semaphores" => "semaphores",
        "Worktrees" => "worktrees",
        "Project config" => "project_config",
        _ => "read",
    };
    request(op, json!({"view": view, "root": root, "id": id}))
}
fn activity_page_request(after: i64) -> Value {
    request("read", json!({"view": "Activity", "after": after}))
}
fn update_check_request() -> Value {
    request("update_check", json!({}))
}
fn work_order_inventory_request(
    root: &str,
    status: &str,
    limit: i64,
    offset: i64,
    sort: &str,
    descending: bool,
) -> Value {
    request(
        "work_order",
        json!({
            "action":"inventory", "root":root, "status":status, "limit":limit, "offset":offset,
            "sort":sort, "descending":descending,
        }),
    )
}
fn update_install_request(version: &str, revision: &str) -> Value {
    request(
        "update_install",
        json!({"version": version, "revision": revision, "confirmed": true}),
    )
}
fn update_candidate<'a>(view: &str, snapshot: &'a Value) -> Option<(&'a str, &'a str)> {
    if view != "Updates"
        || snapshot["success"] != true
        || snapshot["eligible"] != true
        || snapshot.pointer("/check/status")?.as_str()? != "update_available"
    {
        return None;
    }
    let version = snapshot.pointer("/check/target_version")?.as_str()?;
    let revision = snapshot.pointer("/check/revision")?.as_str()?;
    (!version.is_empty() && !revision.is_empty()).then_some((version, revision))
}
// Only follow an explicit trace identifier returned by the server. A request
// ID, task ID or job ID is not a trace ID and must never be guessed.
fn filtered_log_lines<'a>(response: &'a Value, filter: &str) -> Option<Vec<&'a str>> {
    let lines = response.get("lines")?.as_array()?;
    let needle = filter.trim().to_lowercase();
    Some(
        lines
            .iter()
            .filter_map(Value::as_str)
            .filter(|line| needle.is_empty() || line.to_lowercase().contains(&needle))
            .collect(),
    )
}
fn linked_trace(record: &Value) -> Option<&str> {
    record.get("trace_id").and_then(Value::as_str).filter(|id| {
        !id.is_empty()
            && id.len() <= 200
            && id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
    })
}

fn vision_request_id(response: &Value) -> Option<&str> {
    if response["success"] != true {
        return None;
    }
    response["request_id"].as_str().filter(|id| {
        !id.trim().is_empty()
            && id.len() <= 128
            && id.is_ascii()
            && id.bytes().all(|byte| (0x21..=0x7e).contains(&byte))
    })
}
// Plan edits are based on the complete server document, not the potentially
// truncated Kanban projection. An omitted field is never silently overwritten.
struct PlanDraft {
    plan_id: String,
    task_id: String,
    revision: String,
    original: serde_json::Map<String, Value>,
    edited: serde_json::Map<String, Value>,
}
impl PlanDraft {
    fn from_response(response: &Value, plan_id: &str, task_id: &str) -> Option<Self> {
        if response["success"] != true || response["plan"]["id"].as_str()? != plan_id {
            return None;
        }
        let revision = response["file_revision"].as_str()?.to_owned();
        if revision.is_empty() {
            return None;
        }
        let plan = &response["plan"];
        let source = if task_id.is_empty() {
            plan
        } else {
            plan.get("tasks")?.get(task_id)?
        };
        let mut original = serde_json::Map::new();
        for key in ["title", "description"] {
            original.insert(key.into(), json!(source.get(key)?.as_str()?));
        }
        // Role is optional at both levels. Blank is a placeholder for an
        // omitted role, not a request to delete an existing role.
        if let Some(value) = source.get("accountable_role").and_then(Value::as_str) {
            original.insert("accountable_role".into(), json!(value));
        } else if source.get("accountable_role").is_none() {
            original.insert("accountable_role".into(), json!(""));
        }
        if let Some(spec_refs) = source.get("spec_refs").filter(|value| value.is_array()) {
            if let Ok(serialized) = serde_json::to_string_pretty(spec_refs) {
                original.insert("spec_refs_json".into(), json!(serialized));
            }
        } else if source.get("spec_refs").is_none() {
            original.insert("spec_refs_json".into(), json!("[]"));
        }
        if task_id.is_empty() {
            if let Some(value) = source.get("lifecycle").and_then(Value::as_str) {
                original.insert("lifecycle".into(), json!(value));
            }
            if let Some(value) = source.get("default_target_ref").and_then(Value::as_str) {
                original.insert("default_target_ref".into(), json!(value));
            } else if source.get("default_target_ref").is_some_and(Value::is_null) {
                original.insert("default_target_ref".into(), json!(""));
            }
        } else {
            for key in ["kind", "work_phase"] {
                if let Some(value) = source.get(key).and_then(Value::as_str) {
                    original.insert(key.into(), json!(value));
                } else if key == "work_phase" && source.get(key).is_none() {
                    original.insert(key.into(), json!(""));
                }
            }
            if let Some(order) = source.get("order").and_then(Value::as_u64) {
                original.insert("order".into(), json!(order.to_string()));
            } else if source.get("order").is_none() {
                original.insert("order".into(), json!(""));
            }
            if let Some(deps) = source.get("depends_on").filter(|v| v.is_array()) {
                if let Ok(serialized) = serde_json::to_string_pretty(deps) {
                    original.insert("depends_on_json".into(), json!(serialized));
                }
            }
            for key in ["next_action", "blocker"] {
                if let Some(value) = source.get(key).and_then(Value::as_str) {
                    original.insert(key.into(), json!(value));
                } else if source.get(key).is_none_or(Value::is_null) {
                    original.insert(key.into(), json!(""));
                }
            }
            // Multiline criteria cannot round-trip through the one-per-line editor.
            // Keep such criteria untouched instead of flattening them.
            if let Some(items) = source.get("acceptance_criteria").and_then(Value::as_array) {
                let lines: Option<Vec<&str>> = items
                    .iter()
                    .map(|item| {
                        item.as_str().filter(|line| {
                            !line.contains(['\n', '\r']) && line.trim() == *line && !line.is_empty()
                        })
                    })
                    .collect();
                if let Some(lines) = lines {
                    original.insert("criteria".into(), json!(lines.join("\n")));
                }
            }
        }
        Some(Self {
            plan_id: plan_id.into(),
            task_id: task_id.into(),
            revision,
            edited: original.clone(),
            original,
        })
    }
    fn matches(&self, plan_id: &str, task_id: &str, revision: &str) -> bool {
        self.plan_id == plan_id && self.task_id == task_id && self.revision == revision
    }
    fn patch(&self) -> serde_json::Map<String, Value> {
        self.edited
            .iter()
            .filter(|(key, value)| self.original.get(*key) != Some(*value))
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect()
    }
    fn render(&mut self, ui: &mut egui::Ui) {
        for (key, label, multiline) in [
            ("title", "Title", false),
            ("description", "Description", true),
            ("criteria", "Acceptance criteria (one per line)", true),
            ("next_action", "Next action", true),
            ("accountable_role", "Accountable role", false),
            ("blocker", "Blocker", true),
            (
                "spec_refs_json",
                "Specification references (JSON array: path + revision)",
                true,
            ),
            (
                "default_target_ref",
                "Default target ref (refs/heads/…; blank = none)",
                false,
            ),
            ("order", "Task order (0–1000000000)", false),
            (
                "depends_on_json",
                "Dependencies (JSON array of plan_id / task_id objects)",
                true,
            ),
        ] {
            if let Some(Value::String(text)) = self.edited.get_mut(key) {
                ui.label(label);
                if multiline {
                    ui.text_edit_multiline(text);
                } else {
                    ui.text_edit_singleline(text);
                }
            } else if !self.task_id.is_empty() && key == "criteria" {
                ui.small("Criteria unavailable for lossless line editing; preserved unchanged.");
            }
        }
        for (key, label, choices) in [
            (
                "lifecycle",
                "Plan lifecycle",
                &["draft", "active", "paused", "cancelled"][..],
            ),
            (
                "kind",
                "Task kind",
                &["code", "documentation", "analysis", "operation"][..],
            ),
            (
                "work_phase",
                "Work phase",
                &["discovery", "implementation", "verification", "integration"][..],
            ),
        ] {
            if let Some(Value::String(value)) = self.edited.get_mut(key) {
                ui.horizontal_wrapped(|ui| {
                    ui.label(label);
                    egui::ComboBox::from_id_salt(("draft_choice", key))
                        .selected_text(if value.is_empty() {
                            "Not specified"
                        } else {
                            value.as_str()
                        })
                        .show_ui(ui, |ui| {
                            for choice in choices {
                                ui.selectable_value(value, (*choice).to_owned(), *choice);
                            }
                        });
                });
            }
        }
        ui.small("Only changed fields are sent. Completion and source delivery still require the canonical verification workflow.");
    }
}
struct Pending {
    label: String,
    payload: Value,
}
struct Completed {
    label: String,
    result: Result<Value, String>,
    probe: bool,
    live: bool,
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
    project_status_filter: String,
    project_sort: String,
    project_group_worktrees: bool,
    workspace_availability_filter: String,
    entity: String,
    reason: String,
    prompt: String,
    benchmark_operation: String,
    benchmark_model: String,
    benchmark_prompt: String,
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
    settings_draft: settings::Draft,
    metrics_period: String,
    log_lines: i64,
    auto_log: bool,
    last_log: Instant,
    goal: String,
    criteria: String,
    task_contract_revision: String,
    task_form_error: Option<String>,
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
    plan_draft: Option<PlanDraft>,
    description: String,
    archive_path: String,
    semaphore: String,
    capacity: i64,
    semaphore_ttl_seconds: i64,
    semaphore_timeout: i64,
    trace_cursor: i64,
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
    telemetry_limit: i64,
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
    activity_events: Vec<Value>,
    activity_follow: bool,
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
    update_version: String,
    update_revision: String,
    plan_status: String,
    plan_query: String,
    plan_lifecycle: String,
    plan_limit: i64,
    board_plan_filter: String,
    board_compact: bool,
    vision_path: String,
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
    knowledge_handoff_revision: String,
    knowledge_decision: String,
    knowledge_init_operation_id: String,
    knowledge_save_operation_id: String,
    knowledge_review_operation_id: String,
    knowledge_batch_operation_id: String,
    knowledge_handoff_export_operation_id: String,
    knowledge_preview_digest: String,
    knowledge_handoff_id: String,
    knowledge_limit: i64,
    knowledge_handoff_limit: i64,
    knowledge_historical: bool,
    rows: Vec<Row>,
    snapshot: Option<Value>,
    snapshot_view: String,
    raw_view: bool,
    reveal_trace: bool,
    record_detail: Option<Value>,
    visible: Vec<usize>,
    detail: Option<usize>,
    pending: Option<Pending>,
    busy: Option<String>,
    receiver: Option<mpsc::Receiver<Completed>>,
    status: String,
    transfer_progress: Arc<Mutex<Option<TransferProgress>>>,
    service: Option<bool>,
    last_probe: Instant,
    auto_probe: bool,
    installation_open: bool,
    root_input: String,
    python_input: String,
    config_input: String,
}
impl Desktop {
    fn new() -> Self {
        let install = Install::from_env();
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
            project_status_filter: "all".into(),
            project_sort: "priority".into(),
            project_group_worktrees: true,
            workspace_availability_filter: String::new(),
            entity: String::new(),
            reason: String::new(),
            prompt: String::new(),
            benchmark_operation: "Hardware benchmark".into(),
            benchmark_model: String::new(),
            benchmark_prompt: String::new(),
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
            settings_draft: settings::Draft::default(),
            metrics_period: "process".into(),
            log_lines: 250,
            auto_log: false,
            last_log: Instant::now(),
            goal: String::new(),
            criteria: String::new(),
            task_contract_revision: String::new(),
            task_form_error: None,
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
            incident_error_class: "RuntimeError".into(),
            incident_message: String::new(),
            incident_root_cause: String::new(),
            incident_verified_fix: String::new(),
            incident_resolved: false,
            incident_confidence: 1.0,
            plan_title: String::new(),
            revision: String::new(),
            plan_task: String::new(),
            plan_execution_id: String::new(),
            plan_draft: None,
            description: String::new(),
            archive_path: String::new(),
            semaphore: String::new(),
            capacity: 1,
            semaphore_ttl_seconds: 300,
            semaphore_timeout: 0,
            trace_cursor: 0,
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
            request_period: String::new(),
            request_sort: "created_at".into(),
            request_desc: true,
            trace_before: 0,
            trace_content_field: "request".into(),
            trace_content_offset: 0,
            task_offset: 0,
            task_back: Vec::new(),
            task_limit: 100,
            task_status: String::new(),
            task_query: String::new(),
            task_target: "active".into(),
            history_cursor: 0,
            telemetry_before: 0,
            telemetry_limit: 100,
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
            activity_events: Vec::new(),
            activity_follow: false,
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
            update_version: String::new(),
            update_revision: String::new(),
            plan_status: "planned".into(),
            plan_query: String::new(),
            plan_lifecycle: String::new(),
            plan_limit: 100,
            board_plan_filter: String::new(),
            board_compact: true,
            vision_path: String::new(),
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
            knowledge_handoff_revision: String::new(),
            knowledge_decision: "confirmed_issue".into(),
            knowledge_init_operation_id: String::new(),
            knowledge_save_operation_id: String::new(),
            knowledge_review_operation_id: String::new(),
            knowledge_batch_operation_id: String::new(),
            knowledge_handoff_export_operation_id: String::new(),
            knowledge_preview_digest: String::new(),
            knowledge_handoff_id: String::new(),
            knowledge_limit: 100,
            knowledge_handoff_limit: 32,
            knowledge_historical: false,
            rows: Vec::new(),
            snapshot: None,
            snapshot_view: String::new(),
            raw_view: false,
            reveal_trace: false,
            record_detail: None,
            visible: Vec::new(),
            detail: None,
            pending: None,
            busy: None,
            receiver: None,
            status: "Desktop ready. Check the Hub installation and service.".into(),
            transfer_progress: Arc::new(Mutex::new(None)),
            service: None,
            last_probe: Instant::now() - Duration::from_secs(30),
            auto_probe: true,
            installation_open: false,
        }
    }

    fn from_creation_context(cc: &eframe::CreationContext<'_>) -> Self {
        let mut desktop = Self::new();
        desktop.selected_pricing_profile = load_pricing_profile(cc.storage);
        desktop
    }

    fn current(&self) -> &'static str {
        PAGES[self.page].1[self.view]
    }
    fn submit(&mut self, ctx: &egui::Context, label: String, payload: Value) {
        if !self.can_edit_context() {
            return;
        }
        let probe = payload["op"] == "probe";
        let live = payload["op"] == "event_stream"
            || (payload["op"] == "read" && payload["args"]["view"] == "Activity");
        if payload["op"] == "lifecycle" {
            self.last_probe = Instant::now() - Duration::from_secs(30);
        }
        self.busy = Some(label.clone());
        if let Ok(mut progress) = self.transfer_progress.lock() {
            *progress = None;
        }
        let install = self.install.clone();
        let progress = Arc::clone(&self.transfer_progress);
        let progress_ctx = ctx.clone();
        let (tx, rx) = mpsc::channel();
        self.receiver = Some(rx);
        let ctx = ctx.clone();
        thread::spawn(move || {
            let result = install.call(&payload, |update| {
                if let Ok(mut progress) = progress.lock() {
                    *progress = Some(update);
                }
                progress_ctx.request_repaint();
            });
            let _ = tx.send(Completed {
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
        self.pending = Some(Pending {
            label: label.to_owned(),
            payload,
        });
    }
    fn run_operator_operation(&mut self, ctx: &egui::Context, name: &str, fields: Value) {
        let Some(operation) = self
            .operator_catalog
            .iter()
            .find(|operation| operation["name"] == name)
        else {
            self.status = format!("Operator operation unavailable: {name}");
            return;
        };
        if operation["requires_root"] == true && self.repo.trim().is_empty() {
            self.status = "Select a repository root before running this operation.".into();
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
        let result = self.receiver.as_ref().map(|rx| rx.try_recv());
        match result {
            Some(Ok(done)) => {
                self.receiver = None;
                self.busy = None;
                if let Ok(mut progress) = self.transfer_progress.lock() {
                    *progress = None;
                }
                match done.result {
                    Ok(value) if done.probe => {
                        self.service = value["online"].as_bool();
                        self.last_probe = Instant::now();
                    }
                    Err(error) if done.probe => {
                        self.service = None;
                        self.status = format!("Status check: {error}");
                        self.last_probe = Instant::now();
                    }
                    Ok(mut value) => {
                        if done.label == "Project config" {
                            let settings = value.get("settings").cloned();
                            self.project_config_revision =
                                value["config_revision"].as_str().unwrap_or("").to_owned();
                            self.project_config_baseline = settings.clone();
                            self.project_config_exclude_paths = settings
                                .as_ref()
                                .and_then(|s| s["exclude_paths"].as_array())
                                .map(|rows| {
                                    rows.iter()
                                        .filter_map(Value::as_str)
                                        .collect::<Vec<_>>()
                                        .join("\n")
                                })
                                .unwrap_or_default();
                            self.project_config_force_include_paths = settings
                                .as_ref()
                                .and_then(|s| s["force_include_paths"].as_array())
                                .map(|rows| {
                                    rows.iter()
                                        .filter_map(Value::as_str)
                                        .collect::<Vec<_>>()
                                        .join("\n")
                                })
                                .unwrap_or_default();
                            self.project_config_model_profile = settings
                                .as_ref()
                                .and_then(|s| s["model_profile"].as_str())
                                .unwrap_or("balanced")
                                .to_owned();
                        }
                        if done.label.starts_with("Update .local-ai.toml: ")
                            && value["success"] == true
                        {
                            self.project_config_revision =
                                value["revision"].as_str().unwrap_or("").to_owned();
                            self.project_config_baseline = None;
                        }
                        if done.label == "Service health" {
                            self.last_log = Instant::now();
                        }
                        if done.live {
                            self.last_live = Instant::now();
                            if done.label == "Activity" {
                                let requested_after = self.activity_after;
                                let cursor = value["cursor"].as_i64().unwrap_or(requested_after);
                                let oldest = value["oldest"].as_i64().unwrap_or(cursor);
                                if cursor < requested_after {
                                    self.activity_reset_from = Some(requested_after);
                                    self.activity_gap = None;
                                    self.activity_events.clear();
                                } else if let Some(gap) = records::live_event_gap(
                                    requested_after,
                                    oldest,
                                    value["events"][0]["seq"].as_i64(),
                                ) {
                                    self.activity_gap = Some(gap);
                                }
                                if let Some(events) = value["events"].as_array() {
                                    records::merge_events(&mut self.activity_events, events, 500);
                                }
                                self.activity_after = cursor;
                                value["events"] = Value::Array(self.activity_events.clone());
                                value["desktop_event_buffer_limit"] = json!(500);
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
                        self.rows.clear();
                        self.reveal_trace = false;
                        self.detail = None;
                        self.record_detail = None;
                        if done.label == "Instruction review" {
                            let valid = value["success"] == true
                                && value["action"] == "inspect"
                                && value["manifest_sha256"].as_str().is_some_and(|d| {
                                    d.len() == 64 && d.bytes().all(|b| b.is_ascii_hexdigit())
                                })
                                && value["manifest"].as_str().is_some_and(|p| !p.is_empty());
                            if valid {
                                self.entity = value["manifest"].as_str().unwrap().to_owned();
                                self.revision =
                                    value["manifest_sha256"].as_str().unwrap().to_owned();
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
                            self.plan_draft =
                                PlanDraft::from_response(&value, &self.entity, &self.plan_task);
                            self.revision = if value["plan"]["id"].as_str()
                                == Some(self.entity.as_str())
                                && value["success"] == true
                            {
                                value["file_revision"].as_str().unwrap_or("").to_owned()
                            } else {
                                String::new()
                            };
                        }
                        if matches!(
                            done.label.as_str(),
                            "Update plan"
                                | "Edit plan task"
                                | "Add plan task"
                                | "Delete plan task"
                                | "Move plan task"
                                | "Archive plan"
                                | "Bind execution task"
                        ) {
                            self.plan_draft = None;
                            self.revision.clear();
                        }
                        if done.label == "Settings" {
                            self.settings_draft = settings::Draft::from_response(&value);
                        }
                        if done.label == "Save settings"
                            || done.label == "Reset configuration overrides"
                        {
                            self.settings_draft = settings::Draft::default();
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
                        if let Some((digest, revision)) =
                            knowledge_preview_values(&done.label, &value)
                        {
                            self.knowledge_preview_digest = digest.into();
                            self.knowledge_handoff_revision = revision.unwrap_or_default().into();
                        }
                        if done.label == "Updates" {
                            self.update_version = value
                                .pointer("/check/target_version")
                                .and_then(Value::as_str)
                                .unwrap_or("")
                                .into();
                            self.update_revision = value
                                .pointer("/check/revision")
                                .and_then(Value::as_str)
                                .unwrap_or("")
                                .into();
                        }
                        if done.label == "Agent event stream" {
                            if let Some(cursor) = value["next_seq"].as_i64() {
                                self.event_cursor = cursor;
                            }
                        }
                        self.snapshot = Some(value);
                        self.snapshot_view = done.label.clone();
                        self.refilter();
                        self.status = format!(
                            "{}: {}{}",
                            done.label,
                            if self
                                .snapshot
                                .as_ref()
                                .is_some_and(|v| v["success"] == false)
                            {
                                "operation failed — inspect details"
                            } else {
                                "response received"
                            },
                            if self.rows.len() >= MAX_ROWS {
                                " (display capped)"
                            } else {
                                ""
                            }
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
                                    "Task contract loaded at revision {}",
                                    self.task_contract_revision,
                                );
                            }
                        }
                    }
                    Err(error) => {
                        // A failed load/mutation must not leave a previously
                        // successful snapshot looking current or enable another
                        // write against its stale plan revision.
                        self.clear_response();
                        self.plan_draft = None;
                        self.revision.clear();
                        self.settings_draft = settings::Draft::default();
                        self.update_version.clear();
                        self.update_revision.clear();
                        if done.live {
                            self.last_live = Instant::now();
                        }
                        self.status =
                            format!("{}: {error} — reload to obtain fresh state", done.label);
                    }
                }
            }
            Some(Err(mpsc::TryRecvError::Disconnected)) => {
                self.busy = None;
                self.receiver = None;
                self.clear_response();
                self.plan_draft = None;
                self.revision.clear();
                self.settings_draft = settings::Draft::default();
                self.update_version.clear();
                self.update_revision.clear();
                self.status =
                    "Operation worker disconnected; outcome unknown. Reload before retrying."
                        .into();
            }
            _ => {}
        }
    }
    fn lifecycle(&mut self, ctx: &egui::Context, action: &str) {
        let data = request("lifecycle", json!({"action": action, "confirmed": true}));
        if action == "start" {
            self.submit(ctx, "Start Hub".into(), data);
        } else {
            self.confirm(&format!("{action} Hub (may interrupt active work)"), data);
        }
    }
    fn clear_response(&mut self) {
        self.rows.clear();
        self.visible.clear();
        self.detail = None;
        self.record_detail = None;
        self.snapshot = None;
        self.snapshot_view.clear();
        self.reveal_trace = false;
        self.activity_after = 0;
        self.activity_events.clear();
        self.activity_follow = false;
        self.activity_gap = None;
        self.activity_reset_from = None;
        self.live_events.clear();
        self.auto_live = false;
        self.auto_log = false;
    }
    // A root or installation switch invalidates all scope-bound selection and
    // continuation state, not just the visible rows.
    fn reset_scope(&mut self) {
        self.clear_response();
        self.pending = None;
        self.entity.clear();
        self.revision.clear();
        self.plan_task.clear();
        self.plan_draft = None;
        self.plan_title.clear();
        self.plan_query.clear();
        self.plan_lifecycle.clear();
        self.board_plan_filter.clear();
        self.description.clear();
        self.memory_scope_id.clear();
        self.memory_record_id.clear();
        self.memory_key.clear();
        self.memory_value.clear();
        self.memory_query.clear();
        self.memory_search_key.clear();
        self.memory_status.clear();
        self.goal.clear();
        self.criteria.clear();
        self.task_contract_revision.clear();
        self.task_scope = "task".into();
        self.task_risk = "normal".into();
        self.task_non_goals.clear();
        self.task_constraints.clear();
        self.task_slo.clear();
        self.task_session.clear();
        self.plan_execution_id.clear();
        self.reason.clear();
        self.prompt.clear();
        self.benchmark_model.clear();
        self.benchmark_prompt.clear();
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
        self.incident_error_class = "RuntimeError".into();
        self.incident_message.clear();
        self.incident_root_cause.clear();
        self.incident_verified_fix.clear();
        self.incident_resolved = false;
        self.incident_confidence = 1.0;
        self.vision_path.clear();
        self.archive_path.clear();
        self.semaphore.clear();
        self.lease_owner.clear();
        self.stream_id.clear();
        self.task_offset = 0;
        self.task_back.clear();
        self.task_status.clear();
        self.task_query.clear();
        self.history_cursor = 0;
        self.telemetry_before = 0;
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
        self.update_version.clear();
        self.update_revision.clear();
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
        self.knowledge_handoff_revision.clear();
        self.knowledge_decision = "confirmed_issue".into();
        self.knowledge_init_operation_id.clear();
        self.knowledge_save_operation_id.clear();
        self.knowledge_review_operation_id.clear();
        self.knowledge_batch_operation_id.clear();
        self.knowledge_handoff_export_operation_id.clear();
        self.knowledge_preview_digest.clear();
        self.knowledge_handoff_id.clear();
        self.knowledge_limit = 100;
        self.knowledge_handoff_limit = 32;
        self.knowledge_historical = false;
        self.filter.clear();
    }
    fn load_task_contract(&mut self, task: &Value) -> bool {
        if task["task_id"].as_str() != Some(self.entity.as_str()) {
            return false;
        }
        let contract = &task["contract"];
        let lines = |value: &Value| -> Option<String> {
            Some(
                value
                    .as_array()?
                    .iter()
                    .map(Value::as_str)
                    .collect::<Option<Vec<_>>>()?
                    .join("\n"),
            )
        };
        let Some(goal) = contract["goal"].as_str() else {
            return false;
        };
        let Some(description) = contract["description"].as_str() else {
            return false;
        };
        let Some(criteria) = lines(&contract["acceptance_criteria"]) else {
            return false;
        };
        let Some(non_goals) = lines(&contract["non_goals"]) else {
            return false;
        };
        let Some(constraints) = lines(&contract["constraints"]) else {
            return false;
        };
        let Some(scope) = contract["scope"].as_str() else {
            return false;
        };
        let Some(risk) = contract["risk_profile"].as_str() else {
            return false;
        };
        let Some(session_id) = task["context"]["session_id"].as_str() else {
            return false;
        };
        let Some(slo) = contract["slo_profile"].as_object() else {
            return false;
        };
        let revision = task["checkpoint"]["state_data"]["contract_revision"]
            .as_u64()
            .unwrap_or(1);
        if revision == 0 {
            return false;
        }
        self.goal = goal.into();
        self.description = description.into();
        self.criteria = criteria;
        self.task_non_goals = non_goals;
        self.task_constraints = constraints;
        self.task_scope = scope.into();
        self.task_risk = risk.into();
        self.task_session = session_id.into();
        self.task_slo = Value::Object(slo.clone()).to_string();
        self.task_contract_revision = revision.to_string();
        true
    }
    // A view change must not reuse a different view's selection, edit draft,
    // history cursor, or mutation fields. Keep only installation-wide preferences.
    fn navigate(&mut self, page: usize, view: usize) {
        if !self.can_edit_context() || (self.page == page && self.view == view) {
            return;
        }
        self.reset_scope();
        self.settings_draft = settings::Draft::default();
        self.page = page;
        self.view = view;
    }
    fn open_project(&mut self, ctx: &egui::Context, root: String) {
        self.open_project_view(ctx, root, "Project config");
    }
    fn open_project_view(&mut self, ctx: &egui::Context, root: String, target: &str) {
        if !self.can_edit_context() {
            return;
        }
        self.reset_scope();
        self.repo = root;
        if target == "Project config" {
            self.project_config_revision.clear();
            self.project_config_baseline = None;
            self.project_config_exclude_paths.clear();
            self.project_config_force_include_paths.clear();
            self.project_config_model_profile = "balanced".into();
        }
        let (page, view) = view_destination(target).expect("native project target exists");
        self.page = page;
        self.view = view;
        self.refresh(ctx);
    }
    fn open_linked_trace(&mut self, ctx: &egui::Context, id: String) {
        if !self.can_edit_context() {
            return;
        }
        self.reset_scope();
        self.page = 1;
        self.view = PAGES[1]
            .1
            .iter()
            .position(|view| *view == "Trace index")
            .expect("Trace index view");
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
    }
    fn open_request_trace_search(&mut self, ctx: &egui::Context, request_id: String) {
        if !self.can_edit_context() || request_id.trim().is_empty() {
            return;
        }
        let Some((page, view)) = view_destination("Trace index") else {
            return;
        };
        self.navigate(page, view);
        self.trace_request_id = request_id;
        self.trace_offset = 0;
        self.filter.clear();
        self.refresh(ctx);
    }
    fn select_failed_request_history(&mut self) {
        self.filter.clear();
        self.request_status = "failed".into();
        self.request_action.clear();
        self.request_period.clear();
        self.request_sort = "created_at".into();
        self.request_desc = true;
        self.telemetry_before = 0;
    }
    fn reset_request_filters(&mut self) {
        self.filter.clear();
        self.request_status = "all".into();
        self.request_action.clear();
        self.request_period.clear();
        self.request_sort = "created_at".into();
        self.request_desc = true;
        self.telemetry_before = 0;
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
        self.navigate(page, view);
        self.select_failed_request_history();
        self.clear_response();
        self.refresh(ctx);
    }
    fn can_edit_context(&self) -> bool {
        self.busy.is_none() && self.pending.is_none() && !self.installation_open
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
        let view = self.current();
        if view == "Async jobs" && self.repo.trim().is_empty() {
            self.status = "Select a repository root to list its async jobs.".into();
            return;
        }
        if view == "Work orders" && self.repo.trim().is_empty() {
            self.status = "Select a repository root to list its work orders.".into();
            return;
        }
        let data = match view {
            "Updates" => request("update_status", json!({})),
            "Service health" => request("log_tail", json!({"lines": self.log_lines})),
            "Diagnostics" => request("doctor", json!({})),
            "Memory" => request("memory_find", self.memory_args("memory_find")),
            "Incidents" => request(
                "incident_list",
                json!({"root": self.repo, "status": self.incident_status, "limit": self.incident_limit}),
            ),
            "Plans" => request(
                "plans",
                json!({"root": self.repo, "query": self.plan_query, "lifecycle": self.plan_lifecycle, "limit": self.plan_limit}),
            ),
            "Plan board" => request(
                "plan_board",
                json!({"root": self.repo, "id": self.board_plan_filter, "query": self.plan_query}),
            ),
            "Session briefing" => request("session_briefing", json!({"root": self.repo})),
            "Project and diagnostics archives" => {
                self.status = "Select an archive operation below.".into();
                return;
            }
            "Telemetry history" => request(
                "timeline_page",
                json!({"before": self.telemetry_before, "limit": self.telemetry_limit}),
            ),
            "Requests" => request(
                "timeline_page",
                json!({"before": self.telemetry_before, "limit": self.telemetry_limit, "event_type":"http"}),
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
                    self.status = "Select a staged manifest first.".into();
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
                json!({"offset": self.trace_offset, "kind": self.trace_kind, "state": self.trace_state, "action": self.trace_action, "request_id": self.trace_request_id, "min_duration_ms": self.trace_min_ms}),
            ),
            "Tasks" | "Run history" => request(
                "task_page",
                json!({"root": self.repo, "offset": self.task_offset, "limit": self.task_limit, "status": self.task_status, "query": self.task_query}),
            ),
            "Agent event stream" => request(
                "event_page",
                json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor}),
            ),
            "Activity" => activity_page_request(self.activity_after),
            "Vision review" => {
                self.status = "Choose an image and enter a prompt first.".into();
                return;
            }
            _ => {
                let mut payload = view_request(view, &self.repo, &self.entity);
                payload["args"]["period"] = json!(self.metrics_period);
                payload
            }
        };
        self.submit(ctx, view.into(), data);
    }
}
fn native_options() -> eframe::NativeOptions {
    eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1200.0, 760.0])
            .with_min_inner_size([800.0, 500.0]),
        renderer: eframe::Renderer::Glow,
        ..Default::default()
    }
}

fn main() -> eframe::Result<()> {
    let options = native_options();
    eframe::run_native(
        "Local AI Hub",
        options,
        Box::new(|cc| Ok(Box::new(Desktop::from_creation_context(cc)))),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn semaphore_acquire_request_preserves_ttl_and_wait_timeout() {
        assert_eq!(
            semaphore_acquire_request("gpu", "worker", 3, 45, 12),
            json!({
                "op": "semaphore_acquire",
                "args": {"name": "gpu", "id": "worker", "capacity": 3,
                         "ttl_seconds": 45, "timeout": 12, "confirmed": true}
            })
        );
    }

    #[test]
    fn activity_page_request_carries_sequence_cursor() {
        assert_eq!(
            activity_page_request(17),
            json!({
                "op": "read", "args": {"view": "Activity", "after": 17}
            })
        );
    }

    #[test]
    fn incident_record_args_preserves_scoped_form_fields() {
        assert_eq!(
            incident_record_args(
                "command",
                "RuntimeError",
                "redacted failure",
                "cause",
                "fix",
                true,
                0.9
            ),
            json!({"operation_class": "command", "error_class": "RuntimeError",
                  "redacted_message": "redacted failure", "root_cause": "cause",
                  "verified_fix": "fix", "resolved": true, "confidence": 0.9})
        );
    }

    #[derive(Default)]
    struct MemoryStorage(BTreeMap<String, String>);

    impl eframe::Storage for MemoryStorage {
        fn get_string(&self, key: &str) -> Option<String> {
            self.0.get(key).cloned()
        }

        fn set_string(&mut self, key: &str, value: String) {
            self.0.insert(key.to_owned(), value);
        }

        fn flush(&mut self) {}
    }

    #[test]
    fn pricing_profile_selection_persists_as_a_desktop_preference() {
        let mut storage = MemoryStorage::default();
        assert_eq!(load_pricing_profile(Some(&storage)), "");

        save_pricing_profile(&mut storage, "gpt-6");
        assert_eq!(load_pricing_profile(Some(&storage)), "gpt-6");

        save_pricing_profile(&mut storage, "");
        assert_eq!(load_pricing_profile(Some(&storage)), "");
    }

    #[test]
    fn compact_board_uses_narrower_cards_and_shorter_titles() {
        assert!(Desktop::new().board_compact);
        let (compact_width, compact_title_chars, compact_spacing) = board_density(true);
        let (full_width, full_title_chars, full_spacing) = board_density(false);

        assert!(compact_width < full_width);
        assert!(compact_title_chars < full_title_chars);
        assert!(compact_spacing < full_spacing);
    }
    #[test]
    fn updates_view_loads_the_native_update_status_contract() {
        assert_eq!(view_request("Updates", "", "")["op"], "update_status");
    }

    #[test]
    fn work_order_inventory_is_root_scoped_and_scope_reset_drops_its_cursor() {
        let request =
            work_order_inventory_request("C:/repo", "queued", 25, 50, "updated_at", false);
        assert_eq!(request["op"], "work_order");
        assert_eq!(
            request["args"],
            json!({
                "action":"inventory", "root":"C:/repo", "status":"queued", "limit":25, "offset":50,
                "sort":"updated_at", "descending":false,
            })
        );

        let mut app = Desktop::new();
        app.work_order_status = "queued".into();
        app.work_order_offset = 50;
        app.work_order_sort = "state".into();
        app.async_job_state = "failed".into();
        app.async_job_action = "reason".into();
        app.async_job_offset = 50;
        app.reset_scope();
        assert!(app.work_order_status.is_empty());
        assert_eq!(app.work_order_offset, 0);
        assert_eq!(app.work_order_sort, "created_at");
        assert!(app.async_job_state.is_empty());
        assert!(app.async_job_action.is_empty());
        assert_eq!(app.async_job_offset, 0);
    }

    #[test]
    fn async_job_inventory_request_preserves_repository_filters_and_cursor() {
        let mut app = Desktop::new();
        app.repo = "C:/repo".into();
        app.async_job_state = "failed".into();
        app.async_job_action = "reason".into();
        app.async_job_since_seconds = 86400;
        app.async_job_limit = 25;
        app.async_job_offset = 50;
        app.async_job_sort = "updated_at".into();
        app.async_job_descending = false;
        assert_eq!(
            app.async_job_inventory_request(),
            json!({"op":"async_job","args":{
                "action":"inventory", "root":"C:/repo", "state":"failed", "job_action":"reason",
                "since_seconds":86400, "limit":25, "offset":50, "sort":"updated_at", "descending":false,
            }})
        );
    }

    #[test]
    fn recovery_journal_inventory_uses_bounded_paging() {
        let mut app = Desktop::new();
        app.recovery_journal_limit = 100;
        app.recovery_journal_offset = 50;
        app.recovery_journal_state = "failed".into();
        app.recovery_journal_action = "write".into();
        app.recovery_journal_since_seconds = 86400;
        assert_eq!(
            app.recovery_journal_inventory_request(),
            json!({
                "op":"recovery_journal_inventory", "args":{
                    "limit":100,"offset":50,"sort":"updated_at","descending":true,
                "state":"failed","journal_action":"write","since_seconds":86400,
                }
            })
        );
    }

    #[test]
    fn async_job_inventory_requires_selected_repository_before_refresh() {
        let mut app = Desktop::new();
        let (page, view) = view_destination("Async jobs").expect("async jobs view exists");
        app.page = page;
        app.view = view;
        app.repo.clear();

        app.refresh(&egui::Context::default());

        assert_eq!(
            app.status,
            "Select a repository root to list its async jobs."
        );
        assert!(app.receiver.is_none());
    }

    #[test]
    fn work_order_reset_restores_inventory_filter_and_paging_defaults() {
        let mut app = Desktop::new();
        app.work_order_status = "failed".into();
        app.work_order_limit = 100;
        app.work_order_offset = 75;
        app.work_order_sort = "state".into();
        app.work_order_descending = false;

        app.reset_work_order_filters();

        assert!(app.work_order_status.is_empty());
        assert_eq!(app.work_order_limit, 50);
        assert_eq!(app.work_order_offset, 0);
        assert_eq!(app.work_order_sort, "created_at");
        assert!(app.work_order_descending);
    }

    #[test]
    fn update_actions_use_explicit_check_and_exact_candidate_confirmation() {
        assert_eq!(update_check_request()["op"], "update_check");

        let install = update_install_request("8.2.0", "0123456789abcdef0123456789abcdef01234567");
        assert_eq!(install["op"], "update_install");
        assert_eq!(install["args"]["version"], "8.2.0");
        assert_eq!(
            install["args"]["revision"],
            "0123456789abcdef0123456789abcdef01234567"
        );
        assert_eq!(install["args"]["confirmed"], true);
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&install).into_iter().collect();
        assert_eq!(items.get("version").map(String::as_str), Some("8.2.0"));
        assert_eq!(
            items.get("revision").map(String::as_str),
            Some("0123456789abcdef0123456789abcdef01234567")
        );
    }

    #[test]
    fn benchmark_confirmation_shows_exact_model_prompt_and_limits() {
        let payload = request(
            "benchmark_run",
            json!({
                "model": "qwen:7b", "prompt": "def add(a, b):", "num_tokens": 40,
                "context_tokens": 8192, "confirmed": true
            }),
        );
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&payload).into_iter().collect();
        assert_eq!(items.get("model").map(String::as_str), Some("qwen:7b"));
        assert_eq!(
            items.get("prompt").map(String::as_str),
            Some("def add(a, b):")
        );
        assert_eq!(items.get("num_tokens").map(String::as_str), Some("40"));
        assert_eq!(
            items.get("context_tokens").map(String::as_str),
            Some("8192")
        );
    }

    #[test]
    fn update_install_requires_an_available_candidate_in_the_current_view() {
        let available = json!({
            "success": true,
            "eligible": true,
            "check": {
                "status": "update_available",
                "target_version": "8.2.0",
                "revision": "0123456789abcdef0123456789abcdef01234567"
            }
        });
        assert_eq!(
            update_candidate("Updates", &available),
            Some(("8.2.0", "0123456789abcdef0123456789abcdef01234567"))
        );
        assert_eq!(update_candidate("Overview", &available), None);
        let mut failed = available.clone();
        failed["success"] = json!(false);
        assert_eq!(update_candidate("Updates", &failed), None);
        let mut incomplete = available.clone();
        incomplete.as_object_mut().unwrap().remove("success");
        assert_eq!(update_candidate("Updates", &incomplete), None);
        assert_eq!(
            update_candidate(
                "Updates",
                &json!({"eligible":false,"check":{"status":"update_available","target_version":"8.2.0","revision":"0123456789abcdef0123456789abcdef01234567"}})
            ),
            None
        );
        assert_eq!(
            update_candidate(
                "Updates",
                &json!({"eligible":true,"check":{"status":"checking","target_version":"8.2.0","revision":"0123456789abcdef0123456789abcdef01234567"}})
            ),
            None
        );
    }

    #[test]
    fn failed_request_history_shortcut_resets_filters_and_cursor() {
        let mut app = Desktop::new();
        app.filter = "stale query".into();
        app.request_status = "all".into();
        app.request_action = "old.action".into();
        app.request_period = "3600".into();
        app.request_sort = "duration_ms".into();
        app.request_desc = false;
        app.telemetry_before = 250;

        app.select_failed_request_history();

        assert!(app.filter.is_empty());
        assert_eq!(app.request_status, "failed");
        assert!(app.request_action.is_empty());
        assert!(app.request_period.is_empty());
        assert_eq!(app.request_sort, "created_at");
        assert!(app.request_desc);
        assert_eq!(app.telemetry_before, 0);
    }

    #[test]
    fn request_history_reset_restores_unfiltered_defaults() {
        let mut app = Desktop::new();
        app.filter = "stale query".into();
        app.request_status = "failed".into();
        app.request_action = "old.action".into();
        app.request_period = "3600".into();
        app.request_sort = "duration_ms".into();
        app.request_desc = false;
        app.telemetry_before = 250;

        app.reset_request_filters();

        assert!(app.filter.is_empty());
        assert_eq!(app.request_status, "all");
        assert!(app.request_action.is_empty());
        assert!(app.request_period.is_empty());
        assert_eq!(app.request_sort, "created_at");
        assert!(app.request_desc);
        assert_eq!(app.telemetry_before, 0);
    }

    #[test]
    fn client_workflows_are_named_and_cover_preview_before_mutation() {
        assert_eq!(
            CLIENT_OPERATIONS,
            [
                ("Client status", "Client status"),
                ("Detect clients", "Detect client"),
                ("Preview instruction install", "Preview client instructions"),
                ("Install client instructions", "Inject client instructions"),
                ("Preview instruction removal", "Preview instruction removal"),
                ("Remove client instructions", "Remove client instructions"),
                ("Preview client configuration", "Preview client config"),
                ("Apply VS Code configuration", "Apply VS Code config"),
            ]
        );
    }

    #[test]
    fn client_mutation_confirmation_shows_exact_root_and_client() {
        let payload = operator_request(
            "Inject client instructions",
            "C:\\repo",
            json!({"client":"codex"}),
            true,
        );
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&payload).into_iter().collect();
        assert_eq!(items.get("root").map(String::as_str), Some("C:\\repo"));
        assert_eq!(
            items.get("name").map(String::as_str),
            Some("Inject client instructions")
        );
        assert_eq!(items.get("client").map(String::as_str), Some("codex"));
        assert_eq!(payload["args"]["confirmed"], true);
    }

    #[test]
    fn native_renderer_is_glow() {
        assert!(matches!(native_options().renderer, eframe::Renderer::Glow));
    }

    #[test]
    fn agent_operations_have_named_native_destinations() {
        assert_eq!(
            AGENT_OPERATIONS,
            [
                ("Inspect agent storage", "Agent storage inventory"),
                ("Generate agent artifacts", "Generate agent artifacts"),
            ]
        );
    }

    #[test]
    fn agent_artifact_confirmation_shows_deploy_choice() {
        let payload = operator_request(
            "Generate agent artifacts",
            "",
            json!({"install":true}),
            true,
        );
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&payload).into_iter().collect();
        assert_eq!(items.get("install").map(String::as_str), Some("true"));
    }

    #[test]
    fn instruction_stage_confirmation_shows_exact_model_and_scope() {
        let single = instruction_stage_request("C:\\repo", "model-a", "C:\\stage", false);
        assert_eq!(single["args"]["root"], "C:\\repo");
        assert_eq!(single["args"]["fields"]["all-agents"], false);
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&single).into_iter().collect();
        assert_eq!(
            items.get("staging-dir").map(String::as_str),
            Some("C:\\stage")
        );

        let all_agents = instruction_stage_request("", "model-b", "", true);
        assert_eq!(all_agents["args"]["root"], "");
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&all_agents).into_iter().collect();
        assert_eq!(items.get("all-agents").map(String::as_str), Some("true"));
        assert_eq!(items.get("model").map(String::as_str), Some("model-b"));
    }

    #[test]
    fn project_config_patch_contains_only_changed_fields_and_revision() {
        let baseline = json!({
            "exclude_paths": ["build"],
            "force_include_paths": [],
            "model_profile": "balanced"
        });
        let patch = project_config_update_patch(&baseline, "build\n.cache\n", "", "balanced");
        assert_eq!(patch, json!({"exclude_paths":["build", ".cache"]}));
        assert_eq!(
            project_config_update_patch(&baseline, "build", "", "balanced"),
            json!({})
        );
        let request = project_config_update_request("C:/repo", "a".repeat(64).as_str(), patch);
        assert_eq!(request["op"], "project_config_update");
        assert_eq!(request["args"]["root"], "C:/repo");
        assert_eq!(request["args"]["expected_revision"], "a".repeat(64));
        assert_eq!(request["args"]["confirmed"], true);
    }

    #[test]
    fn approved_all_agent_action_confirmation_omits_repository_root() {
        let fields = json!({"all-agents":true,"model":"model-b"});
        let root = operator_scope_root("Stage compressed instructions", "C:\\repo", &fields);
        let payload = operator_request("Stage compressed instructions", root, fields, true);
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&payload).into_iter().collect();
        assert_eq!(payload["args"]["root"], "");
        assert!(!items.contains_key("root"));
        assert_eq!(items.get("all-agents").map(String::as_str), Some("true"));
        assert_eq!(items.get("model").map(String::as_str), Some("model-b"));
    }

    #[test]
    fn knowledge_operations_are_named_and_bounded() {
        assert_eq!(KNOWLEDGE_OPERATIONS.len(), 22);
        assert_eq!(KNOWLEDGE_OPERATIONS.first(), Some(&"Knowledge catalog"));
        assert_eq!(KNOWLEDGE_OPERATIONS.last(), Some(&"Handoff resume apply"));
    }

    #[test]
    fn knowledge_mutations_use_only_successful_current_preview_values() {
        let export =
            json!({"preview":true,"expected_revision":"rev-a","preview_digest":"digest-a"});
        assert_eq!(
            knowledge_preview_values("Handoff export preview", &export),
            Some(("digest-a", Some("rev-a")))
        );
        let resume = json!({"preview":true,"resume_allowed":true,"revision":"rev-b","preview_digest":"digest-b"});
        assert_eq!(
            knowledge_preview_values("Handoff resume preview", &resume),
            Some(("digest-b", Some("rev-b")))
        );
        let batch = json!({"success":true,"preview":true,"preview_digest":"digest-c"});
        assert_eq!(
            knowledge_preview_values("Knowledge batch preview", &batch),
            Some(("digest-c", None))
        );
        let blocked = json!({"preview":true,"resume_allowed":false,"revision":"rev-b","preview_digest":"digest-b"});
        assert_eq!(
            knowledge_preview_values("Handoff resume preview", &blocked),
            None
        );
        assert_eq!(
            knowledge_preview_values("Handoff export preview", &json!({"preview":false})),
            None
        );
        assert_eq!(knowledge_preview_values("unrelated preview", &export), None);
    }

    #[test]
    fn maintenance_cli_operations_have_named_native_destinations() {
        assert_eq!(
            MAINTENANCE_OPERATIONS,
            [
                ("Clean build/cache files", "Clean build/cache files"),
                (
                    "Cleanup agent state and inspect ports",
                    "Cleanup agent state and inspect ports",
                ),
                ("Optimize offline databases", "Optimize offline databases"),
            ]
        );
        assert!(view_destination("Maintenance").is_some());
        assert!(!PAGES
            .iter()
            .any(|(_, views)| views.contains(&"Operator tools")));
    }

    #[test]
    fn project_inventory_links_only_to_existing_scoped_views() {
        for target in [
            "Project config",
            "Plans",
            "Tasks",
            "Memory",
            "Incidents",
            "Worktrees",
            "Endpoint analytics",
        ] {
            assert!(
                view_destination(target).is_some(),
                "missing project destination: {target}"
            );
        }
    }

    #[test]
    fn task_creation_sends_canonical_nested_contract() {
        let payload = task_create_payload(TaskCreateInput {
            root: "/repo",
            goal: "  Build a native app  ",
            criteria: "first criterion\n\n second criterion  \n",
            scope: "repository",
            risk_profile: "high",
            description: "  Scoped description  ",
            non_goals: "one\ntwo",
            constraints: "constraint",
            session_id: "session-1",
            slo_json: "{\"max_runtime_seconds\":30}",
        })
        .unwrap();

        assert_eq!(payload["op"], "task_create");
        assert_eq!(payload["args"]["root"], "/repo");
        assert_eq!(
            payload["args"]["contract"],
            json!({
                "goal":"  Build a native app  ",
                "acceptance_criteria":["first criterion", "second criterion"],
                "scope":"repository",
                "risk_profile":"high",
                "description":"  Scoped description  ",
                "non_goals":["one", "two"],
                "constraints":["constraint"],
                "slo_profile":{"max_runtime_seconds":30}
            })
        );
        assert_eq!(
            payload["args"]["context"],
            json!({"session_id":"session-1"})
        );
        assert_eq!(payload["args"]["confirmed"], true);
        assert!(payload["args"].get("criteria").is_none());
    }

    #[test]
    fn task_creation_rejects_non_object_slo_json() {
        for invalid in ["not json", "[]", "42", "null"] {
            assert!(task_create_payload(TaskCreateInput {
                root: "/repo",
                goal: "goal",
                criteria: "criterion",
                scope: "task",
                risk_profile: "normal",
                description: "",
                non_goals: "",
                constraints: "",
                session_id: "",
                slo_json: invalid,
            })
            .is_err());
        }
    }

    #[test]
    fn task_revision_uses_full_contract_and_explicit_session_scope() {
        let payload = task_revision_payload(
            TaskCreateInput {
                root: "/repo",
                goal: "Updated goal",
                criteria: "one\ntwo",
                scope: "repository",
                risk_profile: "high",
                description: "Updated details",
                non_goals: "unrelated",
                constraints: "stay local",
                session_id: "session-2",
                slo_json: "{\"max_runtime_seconds\":30}",
            },
            "task-1",
            "requirements clarified",
            "4",
        )
        .unwrap();

        assert_eq!(payload["op"], "task");
        assert_eq!(payload["args"]["action"], "revise");
        assert_eq!(payload["args"]["id"], "task-1");
        assert_eq!(payload["args"]["reason"], "requirements clarified");
        assert_eq!(payload["args"]["root"], "/repo");
        assert_eq!(payload["args"]["context"]["session_id"], "session-2");
        assert_eq!(payload["args"]["contract"]["goal"], "Updated goal");
        assert_eq!(
            payload["args"]["contract"]["acceptance_criteria"],
            json!(["one", "two"])
        );
        assert_eq!(payload["args"]["contract"]["risk_profile"], "high");
        assert_eq!(
            payload["args"]["contract"]["slo_profile"]["max_runtime_seconds"],
            30
        );
        assert_eq!(payload["args"]["confirmed"], true);
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&payload).into_iter().collect();
        assert_eq!(items.get("id").map(String::as_str), Some("task-1"));
        assert_eq!(
            items.get("reason").map(String::as_str),
            Some("requirements clarified")
        );
        assert_eq!(
            items.get("contract.goal").map(String::as_str),
            Some("Updated goal")
        );
        assert_eq!(
            items.get("session_id").map(String::as_str),
            Some("session-2")
        );
    }

    #[test]
    fn task_creation_confirmation_shows_nested_contract_fields() {
        let payload = task_create_payload(TaskCreateInput {
            root: "/repo",
            goal: "Build a native app",
            criteria: "Tests pass",
            scope: "repository",
            risk_profile: "high",
            description: "Replace dashboard",
            non_goals: "No web UI",
            constraints: "No legacy behavior",
            session_id: "session-2",
            slo_json: "{\"max_runtime_seconds\":30}",
        })
        .unwrap();
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&payload).into_iter().collect();

        assert_eq!(items.get("root").map(String::as_str), Some("/repo"));
        assert_eq!(
            items.get("contract.goal").map(String::as_str),
            Some("Build a native app")
        );
        assert_eq!(
            items
                .get("contract.acceptance_criteria")
                .map(String::as_str),
            Some("[\"Tests pass\"]")
        );
        assert_eq!(
            items.get("contract.scope").map(String::as_str),
            Some("repository")
        );
        assert_eq!(
            items.get("contract.risk_profile").map(String::as_str),
            Some("high")
        );
        assert_eq!(
            items.get("contract.description").map(String::as_str),
            Some("Replace dashboard")
        );
        assert_eq!(
            items.get("contract.non_goals").map(String::as_str),
            Some("[\"No web UI\"]")
        );
        assert_eq!(
            items.get("contract.constraints").map(String::as_str),
            Some("[\"No legacy behavior\"]")
        );
        assert_eq!(
            items.get("contract.slo_profile").map(String::as_str),
            Some("{\"max_runtime_seconds\":30}")
        );
        assert_eq!(
            items.get("session_id").map(String::as_str),
            Some("session-2")
        );
    }

    #[test]
    fn scoped_views_are_named_operations() {
        assert_eq!(
            view_request("Plan board", "/repo", "plan_1"),
            json!({"op":"plan_board","args":{"view":"Plan board","root":"/repo","id":"plan_1"}})
        );
    }
    #[test]
    fn rows_are_bounded() {
        let mut rows = Vec::new();
        flatten(&json!(vec![1; MAX_ROWS + 10]), "", 0, &mut rows);
        assert_eq!(rows.len(), MAX_ROWS);
    }
    #[test]
    fn context_switch_discards_scope_bound_targets_and_cursors() {
        let mut app = Desktop::new();
        app.entity = "old-task".into();
        app.plan_task = "old-plan-card".into();
        app.revision = "old-revision".into();
        app.memory_scope_id = "old-session".into();
        app.goal = "old repository goal".into();
        app.task_contract_revision = "17".into();
        app.task_scope = "repository".into();
        app.task_risk = "critical".into();
        app.prompt = "old prompt".into();
        app.archive_path = "old export path".into();
        app.stream_id = "old-stream".into();
        app.history_cursor = 42;
        app.event_cursor = 42;
        app.trace_offset = 100;
        app.trace_content_offset = 200;
        app.task_offset = 100;
        app.incident_message = "old incident".into();
        app.incident_root_cause = "old cause".into();
        app.incident_verified_fix = "old fix".into();
        app.incident_resolved = true;
        app.snapshot = Some(json!({"old": true}));
        app.pending = Some(Pending {
            label: "old operation".into(),
            payload: json!({}),
        });
        assert!(!app.can_edit_context());
        app.reset_scope();
        assert!(app.can_edit_context());
        assert!(app.pending.is_none() && app.snapshot.is_none());
        assert!(app.entity.is_empty() && app.plan_task.is_empty() && app.revision.is_empty());
        assert!(app.task_contract_revision.is_empty());
        assert_eq!(app.task_scope, "task");
        assert_eq!(app.task_risk, "normal");
        assert!(app.incident_message.is_empty() && app.incident_root_cause.is_empty());
        assert!(app.incident_verified_fix.is_empty() && !app.incident_resolved);
        assert!(app.memory_scope_id.is_empty() && app.stream_id.is_empty());
        assert!(app.goal.is_empty() && app.prompt.is_empty() && app.archive_path.is_empty());
        assert_eq!(
            (
                app.history_cursor,
                app.event_cursor,
                app.trace_offset,
                app.trace_content_offset,
                app.task_offset
            ),
            (0, 0, 0, 0, 0)
        );
        app.installation_open = true;
        assert!(!app.can_edit_context());
    }
    #[test]
    fn inspecting_exact_task_loads_full_contract_and_revision_into_editor() {
        let mut app = Desktop::new();
        app.entity = "task-1".into();
        app.repo = "/repo".into();
        let task = json!({
            "task_id": "task-1",
            "contract": {
                "goal": "Goal", "description": "Description", "acceptance_criteria": ["one", "two"],
                "scope": "repository", "non_goals": ["outside"], "constraints": ["local"],
                "risk_profile": "high", "slo_profile": {"max_runtime_seconds": 30}
            },
            "context": {"session_id": "session-1"},
            "checkpoint": {"state_data": {"contract_revision": 7}}
        });

        assert!(app.load_task_contract(&task));
        assert_eq!(app.goal, "Goal");
        assert_eq!(app.description, "Description");
        assert_eq!(app.criteria, "one\ntwo");
        assert_eq!(app.task_scope, "repository");
        assert_eq!(app.task_risk, "high");
        assert_eq!(app.task_non_goals, "outside");
        assert_eq!(app.task_constraints, "local");
        assert_eq!(app.task_session, "session-1");
        assert_eq!(
            serde_json::from_str::<Value>(&app.task_slo).unwrap(),
            json!({"max_runtime_seconds":30})
        );
        assert_eq!(app.task_contract_revision, "7");
        assert_eq!(app.repo, "/repo");
        let different = json!({"task_id":"task-2","contract":{"goal":"Do not load"}});
        assert!(!app.load_task_contract(&different));
        assert_eq!(app.goal, "Goal");
    }

    #[test]
    fn confirmation_includes_exact_mutation_identity_and_excludes_binary_or_secrets() {
        let payload = request(
            "model_manage",
            json!({"model":"fixture:7b", "action":"delete",
            "execution_id":"task_a","revision":"rev_1","depends_on_json":"[]",
            "archive_password":"secret","image":"large-bytes"}),
        );
        let items: std::collections::BTreeMap<_, _> =
            confirmation_items(&payload).into_iter().collect();
        assert_eq!(items.get("model").map(String::as_str), Some("fixture:7b"));
        assert_eq!(
            items.get("execution_id").map(String::as_str),
            Some("task_a")
        );
        assert_eq!(items.get("revision").map(String::as_str), Some("rev_1"));
        assert_eq!(items.get("depends_on_json").map(String::as_str), Some("[]"));
        assert!(!items.contains_key("archive_password") && !items.contains_key("image"));
    }

    #[test]
    fn all_native_views_render_offline_without_spawning_adapter() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let ctx = egui::Context::default();
        for (page, (_, views)) in PAGES.iter().enumerate() {
            for (view, name) in views.iter().enumerate() {
                app.navigate(page, view);
                let input = egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                };
                let output = ctx.run(input, |ctx| app.render(ctx));
                assert!(!output.shapes.is_empty(), "No shapes rendered for {name}");
                assert!(
                    app.busy.is_none() && app.receiver.is_none(),
                    "Unexpected adapter for {name}"
                );
                assert!(app.pending.is_none(), "Unexpected confirmation for {name}");
            }
        }
    }
    #[test]
    fn log_follow_is_opt_in_and_stops_on_navigation_or_failed_read() {
        let mut app = Desktop::new();
        assert!(!app.auto_log);
        app.navigate(7, 1);
        assert_eq!(app.current(), "Service health");
        app.auto_log = true;
        app.navigate(7, 0);
        assert!(!app.auto_log);
        app.navigate(7, 1);
        app.auto_log = true;
        app.busy = Some("Service health".into());
        let (tx, rx) = mpsc::channel();
        app.receiver = Some(rx);
        tx.send(Completed {
            label: "Service health".into(),
            result: Err("offline".into()),
            probe: false,
            live: false,
        })
        .unwrap();
        app.receive();
        assert!(!app.auto_log);
        assert!(app.status.contains("offline"));
    }
    #[test]
    fn support_archive_password_is_not_indexed_by_generic_search() {
        let mut app = Desktop::new();
        app.busy = Some("Export encrypted diagnostics".into());
        let (tx, rx) = mpsc::channel();
        app.receiver = Some(rx);
        tx.send(Completed {
            label: "Export encrypted diagnostics".into(),
            result: Ok(json!({"success":true,"file":"support.zip","bytes":100,"archive_password":"fixture-secret"})),
            probe: false, live: false,
        }).unwrap();
        app.receive();
        assert!(app
            .rows
            .iter()
            .all(|row| !row.path.contains("password") && !row.value.contains("fixture-secret")));
        assert_eq!(
            app.snapshot.as_ref().unwrap()["archive_password"],
            "fixture-secret"
        );
        assert!(!app.reveal_trace);
        app.navigate(10, 0);
        assert!(app.snapshot.is_none());
    }
    #[test]
    fn failed_worker_invalidates_previous_snapshot_and_mutation_revision() {
        let mut app = Desktop::new();
        app.snapshot = Some(json!({"success":true}));
        app.revision = "stale".into();
        app.busy = Some("Edit plan task".into());
        let (tx, rx) = mpsc::channel();
        app.receiver = Some(rx);
        tx.send(Completed {
            label: "Edit plan task".into(),
            result: Err("conflict".into()),
            probe: false,
            live: false,
        })
        .unwrap();
        app.receive();
        assert!(app.snapshot.is_none() && app.revision.is_empty());
        assert!(app.busy.is_none() && app.receiver.is_none());
        assert!(app.status.contains("conflict"));
    }
    #[test]
    fn overview_workload_drilldowns_resolve_to_existing_native_views() {
        let expected = [
            ("Active API requests", "Active requests"),
            ("Queued work", "Scheduler queue"),
            ("Running work", "Scheduler running"),
            ("Async jobs", "Async jobs"),
            ("Work orders", "Work orders"),
            ("Health and dependencies", "Runtime health"),
            ("Endpoint analytics", "Endpoint analytics"),
            ("Model and route utilization", "Model statistics"),
            ("Cache layers", "Cache layers"),
            ("Token efficiency", "Telemetry report"),
            ("Hardware and accelerators", "Hardware"),
            ("Preprocessing projects", "Projects"),
        ];
        assert_eq!(OVERVIEW_DRILLDOWNS, expected.as_slice());
        let mut app = Desktop::new();
        for (_, target) in OVERVIEW_DRILLDOWNS {
            let (page, view) = view_destination(target).expect("drilldown target exists");
            assert_eq!(PAGES[page].1[view], *target);
            app.navigate(page, view);
            assert_eq!(app.current(), *target);
        }
    }

    #[test]
    fn navigation_drops_cross_view_mutation_targets_and_preserves_root() {
        let mut app = Desktop::new();
        app.repo = "/repo".into();
        app.entity = "old".into();
        app.memory_record_id = "old-record".into();
        app.lease_owner = "old-owner".into();
        app.reason = "old continuation".into();
        app.event_cursor = 123;
        app.task_offset = 100;
        app.knowledge_init_operation_id = "init".into();
        app.knowledge_save_operation_id = "save".into();
        app.knowledge_review_operation_id = "review".into();
        app.knowledge_batch_operation_id = "batch".into();
        app.knowledge_handoff_export_operation_id = "handoff".into();
        app.incident_message = "old incident".into();
        app.navigate(2, 1);
        assert_eq!(app.current(), "Memory");
        assert_eq!(app.repo, "/repo");
        assert!(app.entity.is_empty() && app.memory_record_id.is_empty());
        assert!(app.lease_owner.is_empty() && app.reason.is_empty());
        assert!(app.knowledge_init_operation_id.is_empty());
        assert!(app.knowledge_save_operation_id.is_empty());
        assert!(app.knowledge_review_operation_id.is_empty());
        assert!(app.knowledge_batch_operation_id.is_empty());
        assert!(app.knowledge_handoff_export_operation_id.is_empty());
        assert!(app.incident_message.is_empty());
        assert_eq!((app.event_cursor, app.task_offset), (0, 0));
        app.pending = Some(Pending {
            label: "pending".into(),
            payload: json!({}),
        });
        app.navigate(3, 0);
        assert_eq!(app.current(), "Memory");
        assert!(app.pending.is_some());
    }
    #[test]
    fn knowledge_operation_id_must_not_be_reused_by_another_mutation() {
        assert!(knowledge_operation_id_is_unique(
            " batch-1 ",
            &["init-1", "save-1", "review-1", "batch-1", "handoff-1"]
        ));
        assert!(!knowledge_operation_id_is_unique(
            "same",
            &["same", "save-1", "same", "batch-1", "handoff-1"]
        ));
        assert!(knowledge_operation_id_is_unique("", &["", "save-1"]));
    }
    #[test]
    fn trace_links_use_only_explicit_valid_trace_ids() {
        assert_eq!(
            linked_trace(&json!({"trace_id":"trace_1-2","request_id":"different"})),
            Some("trace_1-2")
        );
        assert_eq!(linked_trace(&json!({"request_id":"req_1"})), None);
        for id in ["", "../config", "a/b", "a?b", "a b", "č"] {
            assert_eq!(linked_trace(&json!({"trace_id":id})), None);
        }
        assert_eq!(linked_trace(&json!({"trace_id":123})), None);
    }
    #[test]
    fn vision_trace_link_requires_success_and_bounded_request_id() {
        assert_eq!(
            vision_request_id(&json!({"success":true,"request_id":"req_123"})),
            Some("req_123")
        );
        assert_eq!(
            vision_request_id(&json!({"success":false,"request_id":"req_123"})),
            None
        );
        assert_eq!(
            vision_request_id(&json!({"success":true,"request_id":"  "})),
            None
        );
        assert_eq!(
            vision_request_id(&json!({"success":true,"request_id":"x".repeat(129)})),
            None
        );
    }
    #[test]
    fn operational_log_filter_is_case_insensitive_and_missing_is_unknown() {
        let response = json!({"lines": ["INFO ready", "ERROR timeout", "error retry"]});
        assert_eq!(
            filtered_log_lines(&response, " ERROR ").unwrap(),
            vec!["ERROR timeout", "error retry"]
        );
        assert_eq!(filtered_log_lines(&response, "").unwrap().len(), 3);
        assert!(filtered_log_lines(&json!({}), "").is_none());
        assert!(filtered_log_lines(&response, "absent").unwrap().is_empty());
    }
    #[test]
    fn plan_draft_preserves_unedited_fields_and_binds_target_revision() {
        let response = json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_a",
            "title":"Plan","description":"Plan description","tasks":{"task_a":{"title":"Task",
            "description":"Complete task description","acceptance_criteria":["first","second"],
            "next_action":"test","blocker":null,"accountable_role":"developer"}}}});
        let mut draft = PlanDraft::from_response(&response, "plan_a", "task_a").unwrap();
        assert!(draft.matches("plan_a", "task_a", "rev1"));
        assert!(!draft.matches("plan_a", "task_b", "rev1"));
        assert!(!draft.matches("plan_a", "task_a", "rev2"));
        assert!(draft.patch().is_empty());
        draft.edited.insert("next_action".into(), json!("review"));
        assert_eq!(
            Value::Object(draft.patch()),
            json!({"next_action":"review"})
        );
        assert!(PlanDraft::from_response(&response, "other", "task_a").is_none());
        assert!(PlanDraft::from_response(&response, "plan_a", "missing").is_none());
    }
    #[test]
    fn plan_draft_edits_spec_refs_for_plans_and_tasks() {
        let spec_refs = json!([{"path":"docs/spec.md","revision":{"kind":"working",
            "content_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}]);
        let response = json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_a",
            "title":"Plan","description":"Description","spec_refs":spec_refs,"tasks":{"task_a":{
            "title":"Task","description":"Task description","spec_refs":spec_refs}}}});
        for task_id in ["", "task_a"] {
            let mut draft = PlanDraft::from_response(&response, "plan_a", task_id).unwrap();
            let loaded: Value =
                serde_json::from_str(draft.edited["spec_refs_json"].as_str().unwrap()).unwrap();
            assert_eq!(loaded, spec_refs);
            draft.edited.insert("spec_refs_json".into(), json!("[]"));
            assert_eq!(draft.patch()["spec_refs_json"], json!("[]"));
        }
    }
    #[test]
    fn plan_draft_preserves_multiline_criteria_without_lossy_editing() {
        let response = json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_a",
            "tasks":{"task_a":{"title":"Task","description":"Text","acceptance_criteria":["one\ntwo"]}}}});
        let draft = PlanDraft::from_response(&response, "plan_a", "task_a").unwrap();
        assert!(!draft.edited.contains_key("criteria"));
        assert!(draft.patch().is_empty());
    }
    #[test]
    fn response_paths_are_stable() {
        let mut rows = Vec::new();
        flatten(&json!({"tasks":[{"id":"x"}]}), "", 0, &mut rows);
        assert_eq!(rows[0].path, "tasks[0].id");
        assert_eq!(rows[0].value, "x");
    }
}

#[cfg(test)]
mod bounded_adapter_tests {
    use super::*;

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
