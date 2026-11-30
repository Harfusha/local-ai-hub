#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

mod activity_center;
mod contracts;
mod drafts;
mod feedback;
mod history;
mod inspector;
mod knowledge_workflow;
mod navigation;
mod plan_draft;
mod records;
<<<<<<< HEAD
mod refresh;
mod settings;
mod shell;
mod summary;
<<<<<<< HEAD
mod theme;
mod trace;
mod trace_workspace;
mod transport;
mod views;
mod window;
mod work_board;
=======
mod summary;
mod trace;
>>>>>>> origin/feat/git-change-intelligence
=======
mod execution;
>>>>>>> origin/feat/verified-execution-engine

use contracts::*;
use eframe::egui;
use inspector::{flatten, Row, MAX_ROWS};
use navigation::*;
use plan_draft::PlanDraft;
use serde_json::{json, Value};
use std::{
<<<<<<< HEAD
    collections::{BTreeMap, VecDeque},
    path::PathBuf,
    sync::{mpsc, Arc, Mutex},
=======
    collections::{BTreeMap, BTreeSet},
    io::{self, Read, Write},
    path::PathBuf,
    process::{Child, Command, Output, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc,
    },
>>>>>>> origin/feat/git-change-intelligence
    thread,
    time::{Duration, Instant},
};
use transport::{Install, TransferProgress};

const PRICING_PROFILE_STORAGE_KEY: &str = "telemetry_pricing_profile";
const MAX_VIEW_CACHE_BYTES: usize = 8 * 1024 * 1024;

fn load_pricing_profile(storage: Option<&dyn eframe::Storage>) -> String {
    storage
        .and_then(|storage| storage.get_string(PRICING_PROFILE_STORAGE_KEY))
        .unwrap_or_default()
}

fn save_pricing_profile(storage: &mut dyn eframe::Storage, profile: &str) {
    storage.set_string(PRICING_PROFILE_STORAGE_KEY, profile.to_owned());
}

<<<<<<< HEAD
=======
const PAGES: &[(&str, &[&str])] = &[
    ("Overview", &["Overview", "Hardware", "GPU"]),
<<<<<<< HEAD
    (
        "Requests",
        &[
            "Requests",
            "Active requests",
            "Async jobs",
            "Work orders",
            "Trace index",
            "Endpoint analytics",
        ],
    ),
    ("Tasks", &["Tasks", "Memory", "Incidents", "Vision review"]),
    (
        "Coordination",
        &[
            "Plans",
            "Plan board",
            "Semaphores",
            "File leases",
            "Worktrees",
        ],
    ),
=======
    ("Requests", &["Requests", "Active requests", "Async jobs", "Work orders", "Trace index", "Endpoint analytics"]),
    ("Tasks", &["Tasks", "Memory", "Incidents", "Vision review", "Work Center", "Plan execution"]),
    ("Coordination", &["Plans", "Plan board", "Semaphores", "File leases", "Worktrees"]),
>>>>>>> origin/feat/verified-execution-engine
    ("Projects", &["Projects", "Project config"]),
    ("Commands", &["Commands", "Worktrees"]),
    (
        "Models & search",
        &[
            "Models & search",
            "Search workspaces",
            "Model inventory",
            "Resident inventory",
            "Benchmark",
            "Telemetry report",
            "Laya",
        ],
    ),
    (
        "Service health",
        &["Runtime health", "Service health", "Diagnostics", "Audit"],
    ),
    (
        "Settings",
        &["Settings", "Settings — activity mode", "Updates"],
    ),
    ("Activity", &["Activity", "Agent event stream"]),
    ("Transfers", &["Search workspaces"]),
    ("Changes & commits", &["Changes & commits"]),
];
<<<<<<< HEAD
>>>>>>> origin/feat/git-change-intelligence
=======
const OPERATOR_BOOL_SETTINGS: &[(&str, &str)] = &[
    ("Preprocessing enabled", "preprocessing.enabled"),
    ("Code intelligence enabled", "code_intelligence.enabled"),
    ("Serena enabled", "code_intelligence.serena_enabled"),
    ("Status tools", "features.status"),
    ("Repository tools", "features.repo"),
    ("Agent tasks", "features.tasks"),
    ("Retrieval", "features.rag"),
    ("Command tools", "features.commands"),
    ("Coordination tools", "features.coord"),
    ("Artifacts", "features.artifacts"),
    ("Code intelligence tools", "features.code_intelligence"),
    ("Preprocessing tools", "features.preprocessing"),
    ("Subagents", "features.subagents"),
    ("Agent OS", "features.agent_os"),
    ("Work orchestrator", "features.work_orchestrator"),
];
>>>>>>> origin/feat/verified-execution-engine
const MAINTENANCE: &[&str] = &[
    "Optimize databases",
    "Purge expired cache (7 days)",
    "Cleanup stale agent state",
    "Purge detailed traces",
    "Reset all statistics",
];
<<<<<<< HEAD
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
    let response = if response.get("report").is_some() {
        if response["success"] != true || response["exit_code"].as_i64() != Some(0) {
            return None;
        }
        response.get("report")?
    } else {
        response
=======
const MAX_ROWS: usize = 12_000;
const MAX_ADAPTER_RESPONSE_BYTES: usize = 8_100_000;

#[derive(Clone)]
struct Install {
    root: PathBuf,
    python: PathBuf,
    config: Option<PathBuf>,
}
impl Install {
    fn from_env() -> Self {
        let root = std::env::var_os("LOCAL_AI_HUB_ROOT")
            .map(PathBuf::from)
            .or_else(|| std::env::current_dir().ok())
            .unwrap_or_default();
        let venv = root.join(if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        });
        let python = std::env::var_os("LOCAL_AI_DESKTOP_PYTHON")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                if venv.is_file() {
                    venv
                } else {
                    PathBuf::from(if cfg!(windows) {
                        "python.exe"
                    } else {
                        "python3"
                    })
                }
            });
        Self {
            root,
            python,
            config: std::env::var_os("LOCAL_AI_CONFIG").map(PathBuf::from),
        }
    }

    fn call(&self, request: &Value, cancellation: Option<&AtomicBool>) -> Result<Value, String> {
        let root = self
            .root
            .canonicalize()
            .map_err(|e| format!("Hub installation: {e}"))?;
        let adapter = root.join("tools/desktop.py");
        if !adapter.is_file() || !root.join("tools/hubctl.py").is_file() {
            return Err("Select a trusted Local AI Hub source checkout containing tools/desktop.py and tools/hubctl.py.".into());
        }
        let mut command = Command::new(&self.python);
        command
            .arg(&adapter)
            .arg("--bridge")
            .current_dir(root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(config) = &self.config {
            command.arg("--config").arg(config);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let bytes = serde_json::to_vec(request).map_err(|e| e.to_string())?;
        if bytes.len() > 65_536 {
            return Err("Request too large".into());
        }
        let mut child = command
            .spawn()
            .map_err(|e| format!("Cannot launch Hub adapter: {e}"))?;
        let written = child
            .stdin
            .take()
            .ok_or_else(|| "Missing adapter stdin".to_string())
            .and_then(|mut pipe| pipe.write_all(&bytes).map_err(|e| e.to_string()));
        if let Err(error) = written {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
        let output = match cancellation {
            Some(token) => wait_cancellable(child, token).map_err(|error| {
                if error.kind() == io::ErrorKind::Interrupted {
                    "Read-only change observation cancelled".to_owned()
                } else {
                    error.to_string()
                }
            })?,
            None => child.wait_with_output().map_err(|e| e.to_string())?,
        };
        if !output.status.success() {
            return Err(format!("Adapter exited: {}", output.status));
        }
        if output.stdout.len() > MAX_ADAPTER_RESPONSE_BYTES {
            return Err("Adapter response exceeds limit".into());
        }
        let envelope: Value = serde_json::from_slice(&output.stdout).map_err(|_| {
            "Invalid adapter response; check Python installation and Hub dependencies.".to_string()
        })?;
        if envelope["ok"].as_bool() != Some(true) {
            return Err(envelope["error"]
                .as_str()
                .unwrap_or("Unknown adapter failure")
                .to_owned());
        }
        Ok(envelope["result"].clone())
    }
}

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
<<<<<<< HEAD
fn request(op: &str, args: Value) -> Value {
    json!({"op": op, "args": args})
}
fn is_cancellable_request(request: &Value) -> bool {
    // change_plan only observes Git; transaction cancellation could hide a committed mutation.
    request["op"] == "change_plan"
}
fn read_pipe<R: Read + Send + 'static>(
    mut pipe: R,
    limit: usize,
    overflow: Arc<AtomicBool>,
    failed: Arc<AtomicBool>,
) -> thread::JoinHandle<io::Result<Vec<u8>>> {
    thread::spawn(move || {
        let mut output = Vec::new();
        let mut buffer = [0u8; 8192];
        loop {
            let count = match pipe.read(&mut buffer) {
                Ok(count) => count,
                Err(error) => {
                    failed.store(true, Ordering::Release);
                    return Err(error);
                }
            };
            if count == 0 {
                break;
            }
            let available = limit.saturating_sub(output.len());
            output.extend_from_slice(&buffer[..count.min(available)]);
            if count > available {
                overflow.store(true, Ordering::Release);
            }
        }
        Ok(output)
    })
}
fn wait_cancellable(mut child: Child, cancellation: &AtomicBool) -> io::Result<Output> {
    let Some(stdout) = child.stdout.take() else {
        let _ = child.kill();
        let _ = child.wait();
        return Err(io::Error::other("Missing adapter stdout"));
    };
    let Some(stderr) = child.stderr.take() else {
        let _ = child.kill();
        let _ = child.wait();
        return Err(io::Error::other("Missing adapter stderr"));
    };
    let overflow = Arc::new(AtomicBool::new(false));
    let reader_failed = Arc::new(AtomicBool::new(false));
    let stdout_reader = read_pipe(
        stdout,
        MAX_ADAPTER_RESPONSE_BYTES,
        overflow.clone(),
        reader_failed.clone(),
    );
    let stderr_reader = read_pipe(
        stderr,
        MAX_ADAPTER_RESPONSE_BYTES,
        overflow.clone(),
        reader_failed.clone(),
    );
    let status = loop {
        if cancellation.load(Ordering::Acquire) {
            let _ = child.kill();
            let _ = child.wait();
            let _ = stdout_reader.join();
            let _ = stderr_reader.join();
            return Err(io::Error::new(
                io::ErrorKind::Interrupted,
                "read-only change observation cancelled",
            ));
        }
        if overflow.load(Ordering::Acquire) {
            let _ = child.kill();
            break child.wait()?;
        }
        if reader_failed.load(Ordering::Acquire) {
            let _ = child.kill();
            let _ = child.wait();
            let _ = stdout_reader.join();
            let _ = stderr_reader.join();
            return Err(io::Error::other("Adapter output reader failed"));
        }
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => thread::sleep(Duration::from_millis(20)),
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = stdout_reader.join();
                let _ = stderr_reader.join();
                return Err(error);
            }
        }
    };
    let stdout = stdout_reader
        .join()
        .map_err(|_| io::Error::other("Adapter stdout reader failed"))??;
    let stderr = stderr_reader
        .join()
        .map_err(|_| io::Error::other("Adapter stderr reader failed"))??;
    if overflow.load(Ordering::Acquire) {
        return Err(io::Error::other("Adapter response exceeds limit"));
    }
    Ok(Output {
        status,
        stdout,
        stderr,
    })
}
fn view_request(view: &str, root: &str, id: &str) -> Value {
    let op = match view {
        "Plans" => "plans",
        "Plan board" => "plan_board",
        "Semaphores" => "semaphores",
        "Worktrees" => "worktrees",
        "Project config" => "project_config",
        _ => "read",
>>>>>>> origin/feat/git-change-intelligence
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
=======
fn request(op: &str, args: Value) -> Value { json!({"op": op, "args": args}) }
fn view_location(target: &str) -> Option<(usize, usize)> {
    PAGES.iter().enumerate().find_map(|(page, (_, views))| {
        views.iter().position(|view| *view == target).map(|view| (page, view))
    })
}
fn task_event_stream(task_id: &str) -> String { format!("task:{}", task_id.trim()) }
fn work_center_task_action(root: &str, task_id: &str, action: &str, reason: &str) -> Value {
    request("task", json!({"root": root, "id": task_id, "action": action,
        "reason": reason, "confirmed": true}))
}
fn work_center_graph_revision(root: &str, task_id: &str, revision: i64, reason: &str, patch: &str) -> Value {
    request("execution_graph_revise", json!({"root": root, "id": task_id,
        "expected_revision": revision, "reason": reason, "patch": patch, "confirmed": true}))
}
fn work_center_plan_steering(root: &str, task_id: &str, steering_id: &str, spec_path: &str,
                             spec_content: &str, criteria: &str, plan_revision: &str,
                             spec_revision: &str, summary: &str, execution_patch: &str) -> Value {
    request("execution_plan_steer", json!({"root": root, "id": task_id,
        "steering_id": steering_id, "spec_rel_path": spec_path, "spec_content": spec_content,
        "acceptance_criteria": criteria, "expected_revision": plan_revision,
        "expected_spec_revision": spec_revision, "summary": summary,
        "execution_patch": execution_patch, "confirmed": true}))
}
fn work_center_problem_report(root: &str, task_id: &str, id: &str, title: &str,
                              criterion: &str, share_repository: bool) -> Value {
    request("execution_problem_report", json!({"root": root, "id": task_id,
        "problem_id": id, "title": title, "criterion": criterion,
        "share_repository": share_repository, "confirmed": true}))
}
fn work_center_problem_disposition(root: &str, task_id: &str, problem_id: &str,
                                   decision_id: &str, decision: &str, reason: &str,
                                   reviewer_id: &str, signature: &str) -> Value {
    request("execution_problem_disposition", json!({"root": root, "id": task_id,
        "problem_id": problem_id, "decision_id": decision_id, "decision": decision,
        "reason": reason, "reviewer_id": reviewer_id, "signature": signature, "confirmed": true}))
}
fn work_center_knowledge_publication(root: &str, task_id: &str, problem_id: &str,
                                     expected_revision: &str, preview_digest: &str,
                                     operation_id: &str, apply: bool) -> Value {
    let mut args = json!({"root": root, "id": task_id, "problem_id": problem_id,
        "expected_revision": expected_revision, "action": if apply { "apply" } else { "preview" }});
    if apply {
        args["preview_digest"] = json!(preview_digest);
        args["operation_id"] = json!(operation_id);
        args["confirmed"] = json!(true);
    }
    request("execution_knowledge_publication", args)
}
fn work_center_completion_ready(snapshot: &Value) -> bool {
    snapshot["success"].as_bool() == Some(true)
        && snapshot["completion"]["complete"].as_bool() == Some(true)
        && snapshot["completion"]["execution"]["ready_for_completion_attempt"].as_bool() == Some(true)
}
fn snapshot_identity_changed(previous: &Value, next: &Value, path: &str) -> bool {
    match (
        previous.pointer(path).and_then(Value::as_str),
        next.pointer(path).and_then(Value::as_str),
    ) {
        (Some(previous), Some(next)) => previous != next,
        _ => true,
    }
}
fn plan_snapshot_changed(previous: &Value, next: &Value) -> bool {
    snapshot_identity_changed(previous, next, "/execution/execution_snapshot_id")
}
fn work_center_snapshot_changed(previous: &Value, next: &Value) -> bool {
    snapshot_identity_changed(previous, next, "/completion/execution/obligation_page/snapshot_id")
        || snapshot_identity_changed(previous, next, "/receipt_history/snapshot_id")
}
fn trace_page_target(snapshot: &Value, next: bool) -> Option<i64> {
    let offset = snapshot.get("offset")?.as_i64()?;
    let limit = snapshot.get("limit")?.as_i64()?;
    let total = snapshot.get("total")?.as_i64()?;
    if offset < 0 || limit <= 0 || total < 0 || offset > total { return None; }
    if next {
        let target = offset.checked_add(limit)?;
        (target < total).then_some(target)
    } else {
        (offset > 0).then(|| offset.saturating_sub(limit).max(0))
    }
}
fn activity_page_target(snapshot: &Value, next: bool) -> Option<i64> {
    let events = snapshot.get("events")?.as_array()?;
    let first = events.first()?.get("seq")?.as_i64()?;
    let last = events.last()?.get("seq")?.as_i64()?;
    let oldest = snapshot.get("oldest")?.as_i64()?;
    let cursor = snapshot.get("cursor")?.as_i64()?;
    if first < oldest || last > cursor { return None; }
    if next { (last < cursor).then_some(last) } else { (first > oldest).then_some(first) }
}
fn activity_page_request(after: i64, before: Option<i64>) -> Value {
    let mut args = json!({"limit":50});
    if let Some(before) = before { args["before"] = json!(before); }
    else { args["after"] = json!(after); }
    request("activity_page", args)
}
fn telemetry_report_request(days: i64) -> Value {
    request("telemetry_report", json!({"days": days}))
}
fn view_request(view: &str, root: &str, id: &str, page_offset: i64, receipt_history_offset: i64) -> Value {
    let op = match view {
        "Plans" => "plans", "Plan board" => "plan_board", "Semaphores" => "semaphores",
        "Work Center" => "execution_status", "Plan execution" => "execution_plan",
        "Worktrees" => "worktrees", "Project config" => "project_config", _ => "read",
    };
    let mut args = json!({"view": view, "root": root, "id": id});
    if view == "Work Center" {
        args["obligation_offset"] = json!(page_offset);
        args["obligation_limit"] = json!(12);
        args["receipt_history_offset"] = json!(receipt_history_offset);
        args["receipt_history_limit"] = json!(12);
    } else if view == "Plan execution" {
        args["task_offset"] = json!(page_offset);
        args["task_limit"] = json!(64);
    } else if view == "Trace index" {
        args["offset"] = json!(page_offset);
    }
    request(op, args)
}
fn setting_value<'a>(snapshot: &'a Value, dotted_key: &str) -> Option<&'a Value> {
    let (section, key) = dotted_key.split_once('.')?;
    snapshot.get("config")?.get(section)?.get(key)
}
fn setting_bool(snapshot: &Value, dotted_key: &str) -> Option<bool> {
    setting_value(snapshot, dotted_key)?.as_bool()
}
fn setting_string<'a>(snapshot: &'a Value, dotted_key: &str) -> Option<&'a str> {
    setting_value(snapshot, dotted_key)?.as_str()
>>>>>>> origin/feat/verified-execution-engine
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
    offset: i64,
    back: Vec<i64>,
    limit: i64,
    status: String,
    query: String,
    history_cursor: i64,
}

#[derive(Clone)]
struct CachedView {
    snapshot: Option<Value>,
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
    plan_task: String,
    plan_execution_id: String,
    plan_draft: Option<PlanDraft>,
    status: String,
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
struct RunningOperation {
    request_id: u64,
    scope_id: u64,
    key: String,
    conflict_scope: String,
    label: String,
    mutating: bool,
    receiver: mpsc::Receiver<Completed>,
}
fn request_operation_key(payload: &Value) -> (String, bool) {
    let operation = payload["op"].as_str().unwrap_or("unknown");
    let mutating = !matches!(operation, "read" | "probe" | "event_stream");
    let key = if mutating {
        format!("mutation:{operation}:{}", payload["args"]["action"])
    } else {
        format!("{operation}:{}", payload["args"])
    };
    (key, mutating)
}

fn workspace_page_request(mut request: Value, offset: usize) -> Value {
    request["args"]["limit"] = json!(100);
    request["args"]["offset"] = json!(offset);
    request
}

fn identity_mismatch_status(label: &str) -> String {
    format!("{label} response could not be matched; outcome unknown.")
}

fn retained_result_status(label: &str, outcome: &str, previous_scope: bool) -> String {
    if previous_scope {
        format!("{label} {outcome} for a previous repository scope; result retained.")
    } else {
        format!("{label} {outcome} for a previous view; result retained.")
    }
}
<<<<<<< HEAD
=======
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
#[derive(Clone, Default)]
struct CommitStepUi {
    paths: Vec<String>,
    hunks: BTreeMap<String, Vec<String>>,
    message: String,
}
fn sequence_steps(value: &Value) -> Vec<CommitStepUi> {
    value
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|step| {
            let paths = step
                .get("paths")?
                .as_array()?
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect();
            let hunks = step
                .get("hunks")
                .and_then(Value::as_object)
                .map(|items| {
                    items
                        .iter()
                        .map(|(path, ids)| {
                            (
                                path.clone(),
                                ids.as_array()
                                    .into_iter()
                                    .flatten()
                                    .filter_map(Value::as_str)
                                    .map(str::to_owned)
                                    .collect(),
                            )
                        })
                        .collect()
                })
                .unwrap_or_default();
            Some(CommitStepUi {
                paths,
                hunks,
                message: step.get("message")?.as_str()?.to_owned(),
            })
        })
        .collect()
}
fn change_path_catalog(value: &Value) -> BTreeMap<String, String> {
    let mut paths = BTreeMap::new();
    for group in value["clusters"].as_array().into_iter().flatten() {
        for change in group["changes"].as_array().into_iter().flatten() {
            if let (Some(path), Some(status)) = (change["path"].as_str(), change["status"].as_str())
            {
                paths.insert(path.to_owned(), status.to_owned());
            }
        }
    }
    paths
}
fn hunk_catalog(value: &Value, scope: &str) -> BTreeMap<String, Vec<String>> {
    let mut catalog = BTreeMap::new();
    let mut ambiguous = BTreeSet::new();
    for group in value["clusters"].as_array().into_iter().flatten() {
        for change in group["changes"].as_array().into_iter().flatten() {
            let Some(path) = change["path"].as_str() else {
                continue;
            };
            for atom in change["atoms"].as_array().into_iter().flatten() {
                if atom["scope"] != scope
                    || atom["content_kind"] != "text"
                    || atom["hunks_truncated"] != false
                {
                    continue;
                }
                let Some(hunks) = atom["hunks"].as_array() else {
                    continue;
                };
                let ids: Vec<String> = hunks
                    .iter()
                    .filter_map(|hunk| hunk["hunk_id"].as_str())
                    .filter(|id| {
                        id.len() == 64
                            && id
                                .bytes()
                                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                    })
                    .map(str::to_owned)
                    .collect();
                if atom["hunk_count"].as_u64() == Some(ids.len() as u64)
                    && !ids.is_empty()
                    && ids.len() <= 64
                    && !ambiguous.contains(path)
                    && catalog.insert(path.to_owned(), ids).is_some()
                {
                    catalog.remove(path);
                    ambiguous.insert(path.to_owned());
                }
            }
        }
    }
    catalog
}
fn selected_stage_hunks(
    paths: &BTreeSet<String>,
    selected: &BTreeMap<String, BTreeSet<String>>,
) -> Option<Vec<String>> {
    let has_hunks = selected.values().any(|ids| !ids.is_empty());
    if has_hunks && paths.len() != 1 {
        return None;
    }
    Some(
        paths
            .iter()
            .next()
            .and_then(|path| selected.get(path))
            .into_iter()
            .flatten()
            .cloned()
            .collect(),
    )
}
fn build_verification_manifest(environment_id: &str, commands: &[Vec<String>]) -> Option<Value> {
    if environment_id.len() != 64
        || !environment_id
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        || !(1..=4).contains(&commands.len())
        || commands.iter().any(|argv| {
            !(1..=32).contains(&argv.len())
                || !PathBuf::from(&argv[0]).is_absolute()
                || argv
                    .iter()
                    .any(|arg| arg.is_empty() || arg.len() > 4096 || arg.contains('\0'))
        })
    {
        return None;
    }
    Some(json!({"environment_id": environment_id, "commands": commands}))
}
fn verification_commands(value: &Value) -> Vec<Vec<String>> {
    value["commands"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|command| {
            Some(
                command
                    .as_array()?
                    .iter()
                    .map(Value::as_str)
                    .collect::<Option<Vec<_>>>()?
                    .into_iter()
                    .map(str::to_owned)
                    .collect(),
            )
        })
        .collect()
}
fn annotation_atom_catalog(value: &Value) -> Vec<(String, String, String)> {
    value["clusters"]
        .as_array()
        .into_iter()
        .flatten()
        .flat_map(|group| group["changes"].as_array().into_iter().flatten())
        .flat_map(|change| {
            let path = change["path"].as_str().unwrap_or("").to_owned();
            change["atoms"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(move |atom| {
                    let id = atom["atom_id"].as_str()?;
                    let scope = atom["scope"].as_str()?;
                    (id.len() == 64
                        && id
                            .bytes()
                            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                        && matches!(scope, "staged" | "unstaged" | "untracked"))
                    .then(|| (id.to_owned(), path.clone(), scope.to_owned()))
                })
        })
        .collect()
}
fn review_annotation_record(
    atom_ids: &BTreeSet<String>,
    actor: &str,
    task_id: &str,
    status: &str,
) -> Option<Value> {
    let actor = actor.trim();
    let task_id = task_id.trim();
    if atom_ids.is_empty()
        || atom_ids.len() > 64
        || atom_ids.iter().any(|id| {
            id.len() != 64
                || !id
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        })
        || actor.is_empty()
        || actor.len() > 128
        || task_id.len() > 128
        || actor.chars().chain(task_id.chars()).any(char::is_control)
        || !matches!(
            status,
            "assigned" | "reviewed" | "needs_review" | "withdrawn"
        )
    {
        return None;
    }
    Some(json!({"atom_ids": atom_ids, "actor": actor, "task_id": task_id, "status": status}))
}
fn invalidate_commit_preview_for_operation(preview_digest: &mut String, label: &str) {
    if label == "Record local review declaration" {
        preview_digest.clear();
    }
}
fn worktree_paths(snapshot: &Value) -> Vec<String> {
    if snapshot["success"] != true {
        return Vec::new();
    }
    let mut seen = BTreeSet::new();
    snapshot["worktrees"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|item| item["worktree"].as_str())
        .filter(|path| {
            path.len() <= 4096
                && !path.chars().any(char::is_control)
                && PathBuf::from(path).is_absolute()
                && seen.insert((*path).to_owned())
        })
        .map(str::to_owned)
        .collect()
}
#[cfg(test)]
mod change_sequence_tests {
    use super::{
        annotation_atom_catalog, build_verification_manifest, change_path_catalog, hunk_catalog,
        invalidate_commit_preview_for_operation, is_cancellable_request, review_annotation_record,
        selected_stage_hunks, verification_commands, wait_cancellable, worktree_paths,
    };
    use serde_json::json;
    use std::collections::{BTreeMap, BTreeSet};
    use std::{
        process::{Command, Stdio},
        sync::{atomic::AtomicBool, Arc},
        thread,
        time::{Duration, Instant},
    };

    #[test]
    fn only_read_only_change_plan_requests_are_cancellable() {
        assert!(is_cancellable_request(&json!({"op": "change_plan"})));
        assert!(!is_cancellable_request(
            &json!({"op": "change_transaction", "args": {"action": "stage-preview"}})
        ));
        assert!(!is_cancellable_request(
            &json!({"op": "change_transaction", "args": {"action": "sequence-apply"}})
        ));
        assert!(!is_cancellable_request(&json!({"op": "read"})));
    }

    #[test]
    fn confirmed_review_declaration_invalidates_commit_preview() {
        let mut digest = "a".repeat(64);
        invalidate_commit_preview_for_operation(&mut digest, "Record local review declaration");
        assert!(digest.is_empty());

        let mut digest = "b".repeat(64);
        invalidate_commit_preview_for_operation(&mut digest, "Stage preview");
        assert_eq!(digest, "b".repeat(64));
    }

    #[test]
    fn cancelling_read_only_adapter_kills_child_and_drains_pipes() {
        let python = std::env::var_os("LOCAL_AI_DESKTOP_PYTHON")
            .unwrap_or_else(|| if cfg!(windows) { "python" } else { "python3" }.into());
        let mut command = Command::new(python);
        command
            .args(["-c", "import time; time.sleep(15)"])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let child = command
            .spawn()
            .expect("Python is available in desktop test environments");
        let cancellation = Arc::new(AtomicBool::new(false));
        let signal = cancellation.clone();
        let signal_thread = thread::spawn(move || {
            thread::sleep(Duration::from_millis(100));
            signal.store(true, std::sync::atomic::Ordering::Release);
        });
        let started = Instant::now();
        let result = wait_cancellable(child, &cancellation);
        signal_thread.join().unwrap();
        let error = match result {
            Err(error) => error,
            Ok(_) => panic!("cancelled adapter unexpectedly returned a response"),
        };
        assert_eq!(error.kind(), std::io::ErrorKind::Interrupted);
        assert!(started.elapsed() < Duration::from_secs(5));
    }

    #[test]
    fn cancellable_adapter_still_enforces_response_limit() {
        let python = std::env::var_os("LOCAL_AI_DESKTOP_PYTHON")
            .unwrap_or_else(|| if cfg!(windows) { "python" } else { "python3" }.into());
        let mut command = Command::new(python);
        command
            .args(["-c", "import sys; sys.stdout.buffer.write(b'x' * 8100001)"])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let child = command
            .spawn()
            .expect("Python is available in desktop test environments");
        let error = wait_cancellable(child, &AtomicBool::new(false)).unwrap_err();
        assert!(error.to_string().contains("exceeds limit"));
    }

    #[test]
    fn change_catalog_exposes_paths_and_complete_hunks_by_scope() {
        let observed = json!({
            "clusters": [{
                "changes": [{
                    "path": "src/lib.rs",
                    "status": "M ",
                    "atoms": [
                        {"atom_id": "c".repeat(64), "scope": "staged", "content_kind": "text", "hunks_truncated": false,
                         "hunk_count": 1, "hunks": [{"hunk_id": "a".repeat(64)}]},
                        {"atom_id": "d".repeat(64), "scope": "unstaged", "content_kind": "text", "hunks_truncated": false,
                         "hunk_count": 1, "hunks": [{"hunk_id": "b".repeat(64)}]},
                        {"scope": "staged", "content_kind": "text", "hunks_truncated": true,
                         "hunk_count": 65, "hunks": []}
                    ]
                }]
            }]
        });

        assert_eq!(
            change_path_catalog(&observed).get("src/lib.rs"),
            Some(&"M ".to_owned())
        );
        assert_eq!(
            hunk_catalog(&observed, "staged").get("src/lib.rs"),
            Some(&vec!["a".repeat(64)])
        );
        assert_eq!(
            hunk_catalog(&observed, "unstaged").get("src/lib.rs"),
            Some(&vec!["b".repeat(64)])
        );
        assert_eq!(annotation_atom_catalog(&observed).len(), 2);
    }

    #[test]
    fn staging_hunks_require_exactly_one_selected_path() {
        let mut paths = BTreeSet::from(["src/lib.rs".to_owned()]);
        let mut hunks =
            BTreeMap::from([("src/lib.rs".to_owned(), BTreeSet::from(["b".repeat(64)]))]);
        assert_eq!(
            selected_stage_hunks(&paths, &hunks),
            Some(vec!["b".repeat(64)])
        );
        paths.insert("src/main.rs".to_owned());
        assert_eq!(selected_stage_hunks(&paths, &hunks), None);
        hunks.clear();
        assert_eq!(selected_stage_hunks(&paths, &hunks), Some(Vec::new()));
    }

    #[test]
    fn verification_manifest_uses_bounded_typed_argv() {
        let executable = std::env::current_exe()
            .unwrap()
            .to_string_lossy()
            .into_owned();
        let commands = vec![vec![executable, "-m".into(), "pytest".into()]];
        let environment_id = "a".repeat(64);
        let manifest = build_verification_manifest(&environment_id, &commands).unwrap();
        assert_eq!(verification_commands(&manifest), commands);
        assert!(build_verification_manifest("", &commands).is_none());
        assert!(build_verification_manifest(&environment_id, &[vec!["python".into()]]).is_none());
    }

    #[test]
    fn review_annotation_is_built_from_typed_fields_and_observed_atoms() {
        let ids = BTreeSet::from(["a".repeat(64)]);
        let record = review_annotation_record(&ids, " reviewer ", " task-17 ", "reviewed").unwrap();
        assert_eq!(record["actor"], "reviewer");
        assert_eq!(record["task_id"], "task-17");
        assert_eq!(record["status"], "reviewed");
        assert_eq!(record["atom_ids"][0], "a".repeat(64));
        assert!(review_annotation_record(&ids, "", "", "reviewed").is_none());
        assert!(review_annotation_record(&BTreeSet::new(), "reviewer", "", "reviewed").is_none());
    }

    #[test]
    fn worktree_selector_uses_only_successful_absolute_git_paths() {
        let valid = std::env::temp_dir()
            .join("gci-worktree")
            .to_string_lossy()
            .into_owned();
        let observed = json!({
            "success": true,
            "worktrees": [
                {"worktree": valid},
                {"worktree": "relative/path"},
                {"worktree": ""},
                {"path": "missing-canonical-field"}
            ]
        });
        assert_eq!(worktree_paths(&observed), vec![valid]);
        assert!(
            worktree_paths(&json!({"success": false, "worktrees": [{"worktree": "C:/repo"}]}))
                .is_empty()
        );
    }
}
>>>>>>> origin/feat/git-change-intelligence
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
<<<<<<< HEAD
    appearance: settings::Appearance,
    shell: shell::State,
    history: history::History,
    drafts: drafts::State,
    knowledge_workflow: knowledge_workflow::Workflow,
    settings_draft: settings::Draft,
    metrics_period: String,
    log_lines: i64,
    auto_log: bool,
    last_log: Instant,
=======
>>>>>>> origin/feat/verified-execution-engine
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
    task_scope: String,
<<<<<<< HEAD
    task_non_goals: String,
    task_constraints: String,
    task_slo: String,
    task_session: String,
=======
    task_session_id: String,
>>>>>>> origin/feat/verified-execution-engine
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
    parked_plan_drafts: VecDeque<PlanDraft>,
    description: String,
    archive_path: String,
    semaphore: String,
    capacity: i64,
    semaphore_ttl_seconds: i64,
    semaphore_timeout: i64,
    trace_cursor: i64,
<<<<<<< HEAD
    trace_workspace: trace_workspace::State,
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
<<<<<<< HEAD
    task_back: Vec<i64>,
    task_limit: i64,
    task_status: String,
=======
    change_offset: i64,
    change_mode: String,
    change_base: String,
    change_head: String,
    change_expected: String,
    selected_change_paths: BTreeSet<String>,
    change_path_catalog: BTreeMap<String, String>,
    change_catalog_revision: String,
    change_stage_hunks: BTreeMap<String, BTreeSet<String>>,
    change_revision: String,
    change_tree: String,
    change_mixed: bool,
    change_operation: String,
    selected_annotation_atoms: BTreeSet<String>,
    change_annotation_actor: String,
    change_annotation_task: String,
    change_annotation_status: String,
    change_sequence_steps: Vec<CommitStepUi>,
    change_staged_hunk_catalog: BTreeMap<String, Vec<String>>,
    change_unstaged_hunk_catalog: BTreeMap<String, Vec<String>>,
    change_verification_environment: String,
    change_verification_commands: Vec<Vec<String>>,
    change_preview_digest: String,
>>>>>>> origin/feat/git-change-intelligence
    task_query: String,
    task_target: String,
    history_cursor: i64,
    telemetry_before: i64,
    telemetry_page_back: Vec<i64>,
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
=======
    trace_offset: i64,
    telemetry_days: i64,
    activity_after: i64,
    activity_before: Option<i64>,
    task_offset: i64,
    work_center_offset: i64,
    work_center_receipt_offset: i64,
    plan_task_offset: i64,
    task_query: String,
    graph_patch: String,
    steering_id: String,
    steering_spec_path: String,
    steering_spec_content: String,
    steering_criteria: String,
    steering_plan_revision: String,
    steering_spec_revision: String,
    steering_summary: String,
    steering_execution_patch: String,
    problem_id: String,
    problem_title: String,
    problem_criterion: String,
    share_problem: bool,
    disposition_id: String,
    disposition_decision_id: String,
    disposition_action: String,
    disposition_reason: String,
    disposition_reviewer: String,
    disposition_signature: String,
    publication_revision: String,
    publication_digest: String,
    publication_operation_id: String,
    publication_preview: Option<Value>,
>>>>>>> origin/feat/verified-execution-engine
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
    board_filter: work_board::Filter,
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
    knowledge_decision: String,
    knowledge_init_operation_id: String,
    knowledge_save_operation_id: String,
    knowledge_review_operation_id: String,
    knowledge_batch_operation_id: String,
    knowledge_preview_digest: String,
    knowledge_limit: i64,
    rows: Vec<Row>,
    snapshot: Option<Value>,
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
<<<<<<< HEAD
    operations: Vec<RunningOperation>,
    deferred_read_refresh: Option<refresh::DeferredReadRefresh>,
    background_results: BTreeMap<u64, Completed>,
    next_request_id: u64,
    scope_id: u64,
    view_id: u64,
    view_cache: VecDeque<(u64, String, CachedView)>,
    evicted_views: VecDeque<(u64, String)>,
    operation_views: BTreeMap<u64, u64>,
=======
    busy_cancel: Option<Arc<AtomicBool>>,
    receiver: Option<mpsc::Receiver<Completed>>,
>>>>>>> origin/feat/git-change-intelligence
    status: String,
    transfer_progress: Arc<Mutex<BTreeMap<u64, TransferProgress>>>,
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
<<<<<<< HEAD
            config_input: install
                .config
                .as_ref()
                .map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_default(),
            install,
            page: 0,
            view: 0,
            repo: String::new(),
<<<<<<< HEAD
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
            appearance: settings::Appearance::System,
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
=======
            entity: String::new(),
            reason: String::new(),
            prompt: String::new(),
            mode: "active".into(),
            feature: "status".into(),
            goal: String::new(),
            criteria: String::new(),
>>>>>>> origin/feat/git-change-intelligence
            memory_key: String::new(),
            memory_value: String::new(),
            memory_scope: "repository".into(),
            memory_kind: "fact".into(),
            memory_scope_id: String::new(),
<<<<<<< HEAD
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
            parked_plan_drafts: VecDeque::new(),
=======
            task_scope: "task".into(),
            task_risk: "normal".into(),
            incident_kind: String::new(),
            incident_message: String::new(),
            plan_title: String::new(),
            revision: String::new(),
            plan_task: String::new(),
>>>>>>> origin/feat/git-change-intelligence
            description: String::new(),
            archive_path: String::new(),
            semaphore: String::new(),
            capacity: 1,
<<<<<<< HEAD
            semaphore_ttl_seconds: 300,
            semaphore_timeout: 0,
            trace_cursor: 0,
            trace_workspace: trace_workspace::State::default(),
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
            telemetry_page_back: Vec::new(),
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
=======
            trace_cursor: 0,
            task_offset: 0,
            change_offset: 0,
            change_mode: "summary".into(),
            change_base: String::new(),
            change_head: "HEAD".into(),
            change_expected: String::new(),
            selected_change_paths: BTreeSet::new(),
            change_path_catalog: BTreeMap::new(),
            change_catalog_revision: String::new(),
            change_stage_hunks: BTreeMap::new(),
            change_revision: String::new(),
            change_tree: String::new(),
            change_mixed: false,
            change_operation: String::new(),
            selected_annotation_atoms: BTreeSet::new(),
            change_annotation_actor: String::new(),
            change_annotation_task: String::new(),
            change_annotation_status: "reviewed".into(),
            change_sequence_steps: Vec::new(),
            change_staged_hunk_catalog: BTreeMap::new(),
            change_unstaged_hunk_catalog: BTreeMap::new(),
            change_verification_environment: String::new(),
            change_verification_commands: Vec::new(),
            change_preview_digest: String::new(),
            task_query: String::new(),
            stream_id: String::new(),
            event_cursor: 0,
>>>>>>> origin/feat/git-change-intelligence
            live_events: Vec::new(),
            auto_live: false,
            last_live: Instant::now(),
            update_version: String::new(),
            update_revision: String::new(),
<<<<<<< HEAD
            plan_status: "planned".into(),
            plan_query: String::new(),
            plan_lifecycle: String::new(),
            plan_limit: 100,
            board_plan_filter: String::new(),
            board_compact: true,
            board_filter: work_board::Filter::default(),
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
            knowledge_decision: "confirmed_issue".into(),
            knowledge_init_operation_id: String::new(),
            knowledge_save_operation_id: String::new(),
            knowledge_review_operation_id: String::new(),
            knowledge_batch_operation_id: String::new(),
            knowledge_preview_digest: String::new(),
            knowledge_limit: 100,
            rows: Vec::new(),
            snapshot: None,
            response_error: None,
            snapshot_view: String::new(),
            live_telemetry_samples: Vec::new(),
=======
            hardware_profile: "auto".into(),
            plan_status: "planned".into(),
            vision_path: String::new(),
            filter: String::new(),
            rows: Vec::new(),
            snapshot: None,
            snapshot_view: String::new(),
>>>>>>> origin/feat/git-change-intelligence
            raw_view: false,
            reveal_trace: false,
            record_detail: None,
            visible: Vec::new(),
            detail: None,
            pending: None,
            busy: None,
<<<<<<< HEAD
            operations: Vec::new(),
            deferred_read_refresh: None,
            background_results: BTreeMap::new(),
            next_request_id: 0,
            scope_id: 0,
            view_id: 0,
            view_cache: VecDeque::new(),
            evicted_views: VecDeque::new(),
            operation_views: BTreeMap::new(),
            status: "Desktop ready. Check the Hub installation and service.".into(),
            transfer_progress: Arc::new(Mutex::new(BTreeMap::new())),
=======
            busy_cancel: None,
            receiver: None,
            status: "Desktop ready. Check the Hub installation and service.".into(),
>>>>>>> origin/feat/git-change-intelligence
            service: None,
            last_probe: Instant::now() - Duration::from_secs(30),
            auto_probe: true,
            installation_open: false,
<<<<<<< HEAD
        }
    }

    fn from_creation_context(cc: &eframe::CreationContext<'_>) -> Self {
        let mut desktop = Self::new();
        theme::install(&cc.egui_ctx);
        install_native_window_shortcuts(&cc.egui_ctx);
        desktop.shell = shell::State::load(cc.storage);
        desktop.selected_pricing_profile = load_pricing_profile(cc.storage);
        desktop.appearance = settings::Appearance::from_preference(
            cc.egui_ctx.options(|options| options.theme_preference),
        );
        cc.egui_ctx.set_theme(desktop.appearance.preference());
        desktop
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
    fn sync_busy(&mut self) {
        self.busy = match self.operations.as_slice() {
            [] => None,
            [operation] => Some(operation.label.clone()),
            operations => Some(format!("{} operations", operations.len())),
        };
    }
    fn cache_current_view(&mut self) -> bool {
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
                        offset: self.task_offset,
                        back: self.task_back.clone(),
                        limit: self.task_limit,
                        status: self.task_status.clone(),
                        query: self.task_query.clone(),
                        history_cursor: self.history_cursor,
                    }
                }),
                plan_task: self.plan_task.clone(),
                plan_execution_id: self.plan_execution_id.clone(),
                plan_draft: self.plan_draft.clone(),
                status: self.status.clone(),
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
            self.status = "Save or discard a draft before leaving this view; retained drafts have reached the session memory limit.".into();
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
        self.filter.clear();
        self.entity.clear();
        self.reason.clear();
        self.description.clear();
        self.prompt.clear();
        self.revision.clear();
        self.settings_draft = settings::Draft::default();
        self.plan_task.clear();
        self.plan_execution_id.clear();
        self.plan_draft = None;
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
        if matches!(target, "Tasks" | "Run history") {
            self.task_offset = 0;
            self.task_back.clear();
            self.task_limit = 100;
            self.task_status.clear();
            self.task_query.clear();
            self.history_cursor = 0;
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
                self.status = format!(
                    "The saved response for {target} was evicted to stay within the local cache limit. Refresh to load it again."
                );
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
            self.task_offset = search.offset;
            self.task_back = search.back;
            self.task_limit = search.limit;
            self.task_status = search.status;
            self.task_query = search.query;
            self.history_cursor = search.history_cursor;
        }
        self.plan_task = cached.plan_task;
        self.plan_execution_id = cached.plan_execution_id;
        self.plan_draft = cached.plan_draft;
        self.status = cached.status;
    }
    fn retain_background_result(&mut self, result: Completed) {
        self.background_results.insert(result.request_id, result);
        while self.background_results.len() > 32 {
            if let Some(oldest) = self.background_results.keys().next().copied() {
                self.background_results.remove(&oldest);
            }
=======
            config_input: install.config.as_ref().map(|p| p.to_string_lossy().into_owned()).unwrap_or_default(),
            install, page: 0, view: 0, repo: String::new(), entity: String::new(),
            reason: String::new(), prompt: String::new(), mode: "active".into(), goal: String::new(), criteria: String::new(), memory_key: String::new(), memory_value: String::new(), memory_scope: "repository".into(), memory_kind: "fact".into(), memory_scope_id: String::new(), task_scope: "task".into(), task_session_id: String::new(), task_risk: "normal".into(), incident_kind: String::new(), incident_message: String::new(), plan_title: String::new(), revision: String::new(), plan_task: String::new(), description: String::new(), archive_path: String::new(), semaphore: String::new(), capacity: 1, trace_cursor: 0, trace_offset: 0, telemetry_days: 7, activity_after: 0, activity_before: None, task_offset: 0, work_center_offset: 0, work_center_receipt_offset: 0, plan_task_offset: 0, task_query: String::new(), graph_patch: "{}".into(), steering_id: String::new(), steering_spec_path: String::new(), steering_spec_content: String::new(), steering_criteria: String::new(), steering_plan_revision: String::new(), steering_spec_revision: String::new(), steering_summary: String::new(), steering_execution_patch: String::new(), problem_id: String::new(), problem_title: String::new(), problem_criterion: String::new(), share_problem: false, disposition_id: String::new(), disposition_decision_id: String::new(), disposition_action: "defer".into(), disposition_reason: String::new(), disposition_reviewer: String::new(), disposition_signature: String::new(), publication_revision: String::new(), publication_digest: String::new(), publication_operation_id: String::new(), publication_preview: None, stream_id: String::new(), event_cursor: 0, live_events: Vec::new(), auto_live: false, last_live: Instant::now(), update_version: String::new(), update_revision: String::new(), plan_status: "planned".into(), vision_path: String::new(), filter: String::new(),
            rows: Vec::new(), snapshot: None, snapshot_view: String::new(), raw_view: false, reveal_trace: false, record_detail: None, visible: Vec::new(), detail: None, pending: None, busy: None,
            receiver: None, status: "Desktop ready. Check the Hub installation and service.".into(),
            service: None, last_probe: Instant::now() - Duration::from_secs(30),
            auto_probe: true, installation_open: false,
>>>>>>> origin/feat/verified-execution-engine
        }
    }
    fn submit(&mut self, ctx: &egui::Context, label: String, payload: Value) {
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
                self.status = "Refresh queued after the current read.".into();
            } else {
                self.deferred_read_refresh = None;
                self.status = format!("{label} already running in this view.");
            }
            return;
        }
        // A new explicit operation supersedes any older queued read intent.
        if payload["op"] != "probe" {
            self.deferred_read_refresh = None;
        }
=======
        }
    }
    fn current(&self) -> &'static str {
        PAGES[self.page].1[self.view]
    }
    fn submit(&mut self, ctx: &egui::Context, label: String, payload: Value) {
        if self.busy.is_some() {
            return;
        }
        let cancellation =
            is_cancellable_request(&payload).then(|| Arc::new(AtomicBool::new(false)));
        self.busy_cancel = cancellation.clone();
>>>>>>> origin/feat/git-change-intelligence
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
        self.trace_workspace
            .record_request(request_id, scope_id, &payload);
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
            receiver: rx,
        });
        self.sync_busy();
        let ctx = ctx.clone();
        thread::spawn(move || {
<<<<<<< HEAD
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
=======
            let result = install.call(&payload, cancellation.as_deref());
            let _ = tx.send(Completed {
>>>>>>> origin/feat/git-change-intelligence
                label,
                result,
                probe,
                live,
            });
            ctx.request_repaint();
        });
    }
    fn confirm(&mut self, label: &str, payload: Value) {
<<<<<<< HEAD
        if !self.can_edit_context() {
            return;
        }
        let (key, mutating) = request_operation_key(&payload);
        let conflict_scope = payload["args"]["root"]
            .as_str()
            .unwrap_or(&self.repo)
            .to_owned();
        if self.operation_conflicts_in_scope(&key, mutating, &conflict_scope) {
            self.status =
                format!("{label} conflicts with an operation already running in this view.");
            return;
        }
=======
>>>>>>> origin/feat/git-change-intelligence
        self.pending = Some(Pending {
            label: label.to_owned(),
            payload,
        });
<<<<<<< HEAD
        self.deferred_read_refresh = None;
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
=======
>>>>>>> origin/feat/git-change-intelligence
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
<<<<<<< HEAD
    fn receive(&mut self) {
<<<<<<< HEAD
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
        let Some((index, done)) = ready else { return };
        let operation = self.operations.remove(index);
        let trace_read = self.trace_workspace.take_request(operation.request_id);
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
            self.status = identity_mismatch_status(&label);
            return;
        }
        if done.scope_id != self.scope_id {
            self.retain_background_result(done.clone());
            let outcome = match &done.result {
                Ok(value) if value["success"] == true => "completed successfully",
                Ok(value) if value["success"] == false => "returned a failure",
                Ok(_) => "returned a response",
                Err(error) if error.contains("outcome unknown") => "has unknown outcome",
                Err(_) => "failed",
            };
            self.status = retained_result_status(&done.label, outcome, true);
            return;
        }
        let settings_write = matches!(
            done.label.as_str(),
            "Save settings" | "Reset configuration overrides"
        );
        let settings_outcome = settings_write.then(|| settings::write_disposition(&done.result));
        if !done.probe
            && (!settings_write || settings_outcome == Some(settings::WriteDisposition::Applied))
        {
            self.finish_draft_submission(
                operation.request_id,
                done.result.as_ref().unwrap_or(&json!({"success":false})),
            );
        }
        if done.view_id != self.view_id && !done.probe {
            self.retain_background_result(done.clone());
            let outcome = match &done.result {
                Ok(value) if value["success"] == true => "completed successfully",
                Ok(value) if value["success"] == false => "returned a failure",
                Ok(_) => "returned a response",
                Err(error) if error.contains("outcome unknown") => "has unknown outcome",
                Err(_) => "failed",
            };
            self.status = retained_result_status(&done.label, outcome, false);
            return;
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
                    self.trace_workspace.record_error("The response did not identify the selected trace. Refresh it to load matching data.");
                }
                self.retain_background_result(done);
                self.status = "Trace response retained because the selected trace changed or its identity could not be matched.".into();
                return;
            }
            if let Err(error) = &done.result {
                self.trace_workspace.record_error(error);
                self.status = "Trace refresh failed. Live updates are paused; the last recorded content is still available.".into();
                return;
            }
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
                self.response_error = None;
                if done.label == "Trace detail" {
                    if let Some(read) = trace_read.as_ref() {
                        self.trace_workspace.observe(read, &value);
=======
=======
    fn receive(&mut self, ctx: &egui::Context) {
>>>>>>> origin/feat/verified-execution-engine
        let result = self.receiver.as_ref().map(|rx| rx.try_recv());
        match result {
            Some(Ok(done)) => {
                self.receiver = None;
                self.busy = None;
                self.busy_cancel = None;
                match done.result {
                    Ok(value) if done.probe => {
                        self.service = value["online"].as_bool();
                        self.last_probe = Instant::now();
>>>>>>> origin/feat/git-change-intelligence
                    }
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
                    self.plan_draft = PlanDraft::merge_observed(
                        self.plan_draft.take(),
                        PlanDraft::from_response(&value, &self.entity, &self.plan_task),
                    );
                    self.revision = value["file_revision"].as_str().unwrap_or_default().into();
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
<<<<<<< HEAD
<<<<<<< HEAD
                    self.record_detail = Some(record);
                    self.status =
                        "Plan details loaded. Select Edit details to change the reviewed fields."
                            .into();
                    return;
                }

                if done.label == "Overview" {
                    self.service = Some(true);
                    summary::observe_live_telemetry(&mut self.live_telemetry_samples, &value);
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
=======
=======
                    Ok(_) if matches!(done.label.as_str(), "Complete task" | "Fail task" | "Revise execution graph" | "Report execution problem" | "Record problem disposition") => {
                        self.work_center_offset = 0;
                        self.work_center_receipt_offset = 0;
                        if self.current() == "Work Center" { self.refresh(ctx); }
                    }
                    Err(error) if matches!(done.label.as_str(), "Complete task" | "Fail task" | "Revise execution graph" | "Report execution problem" | "Record problem disposition") => {
                        self.snapshot = None;
                        self.snapshot_view.clear();
                        self.rows.clear();
                        self.visible.clear();
                        self.work_center_offset = 0;
                        self.work_center_receipt_offset = 0;
                        self.status = format!("{}: {error}; refresh Work Center to verify the task state", done.label);
                    }
                    Ok(value) if done.label == "Preview knowledge publication" => {
                        self.publication_preview = Some(value);
                        self.status = "Review the exact candidate and digest before applying.".into();
                    }
                    Ok(_) if done.label == "Apply knowledge publication" => {
                        self.publication_preview = None;
                        self.publication_digest.clear();
                        self.status = "Knowledge observation saved. Verify the project state and commit through normal Git workflow.".into();
                        if self.current() == "Work Center" { self.refresh(ctx); }
                    }
                    Err(error) if done.label == "Apply knowledge publication" => {
                        self.publication_preview = None;
                        self.publication_digest.clear();
                        self.status = format!("Knowledge publication was not confirmed: {error}; refresh the candidate and Hub state before retrying.");
                    }
>>>>>>> origin/feat/verified-execution-engine
                    Ok(mut value) => {
                        if done.live {
                            self.last_live = Instant::now();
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
>>>>>>> origin/feat/git-change-intelligence
                        }
<<<<<<< HEAD
                        if let Some(events) = value["events"].as_array() {
                            records::merge_events(&mut self.activity_events, events, 500);
=======
                        if done.label == "Plan execution" && self.plan_task_offset > 0
                            && self.snapshot_view == "Plan execution"
                            && self.snapshot.as_ref().is_some_and(|previous| plan_snapshot_changed(previous, &value))
                        {
                            self.plan_task_offset = 0;
                            self.snapshot = None;
                            self.snapshot_view.clear();
                            self.rows.clear();
                            self.visible.clear();
                            self.status = "Plan changed while paging. Refresh to restart at the first page.".into();
                            return;
                        }
                        if done.label == "Work Center"
                            && (self.work_center_offset > 0 || self.work_center_receipt_offset > 0)
                            && self.snapshot_view == "Work Center"
                            && self.snapshot.as_ref().is_some_and(|previous| work_center_snapshot_changed(previous, &value))
                        {
                            self.work_center_offset = 0;
                            self.work_center_receipt_offset = 0;
                            self.snapshot = None;
                            self.snapshot_view.clear();
                            self.rows.clear();
                            self.visible.clear();
                            self.status = "Work changed while paging. Refresh to restart at the first page.".into();
                            return;
                        }
                        self.rows.clear();
                        self.reveal_trace = false;
                        self.detail = None;
                        self.record_detail = None;
                        if done.label == "Trace detail" || done.label == "Trace index" {
                            flatten(&trace::sanitize(&value), "", 0, &mut self.rows);
                        } else {
                            flatten(&value, "", 0, &mut self.rows);
>>>>>>> origin/feat/verified-execution-engine
                        }
<<<<<<< HEAD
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
                    self.plan_draft = PlanDraft::merge_observed(
                        self.plan_draft.take(),
                        PlanDraft::from_response(&value, &self.entity, &self.plan_task),
                    );
                    self.revision = if value["plan"]["id"].as_str() == Some(self.entity.as_str())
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
                if matches!(
                    settings_outcome,
                    Some(
                        settings::WriteDisposition::Applied
                            | settings::WriteDisposition::NeedsReload
                    )
                ) {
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
                    } else if self.task_form_dirty() {
                        self.status = "Task details received. Your unsaved draft was kept; save or discard it before loading another revision.".into();
                    }
                }
            }
            Err(error) => {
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
                // A failed load/mutation must not leave a previously
                // successful snapshot looking current or enable another
                // write against its stale plan revision.
                self.clear_response();
                if done.label == "Overview" {
                    self.live_telemetry_samples.clear();
                }
                // Keep the user's draft; clearing its observed revision disables writes.
                self.revision.clear();
                self.settings_draft.invalidate();
                self.update_version.clear();
                self.update_revision.clear();
                if done.live {
                    self.last_live = Instant::now();
                }
                let failure = feedback::Failure::new(&done.label, &error);
                self.status = failure.status();
                self.response_error = Some(failure);
=======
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
                        if done.label == "Changes & commits" {
                            if let Some(revision) = value["observed_change_set_id"].as_str() {
                                if self.change_catalog_revision != revision {
                                    self.change_path_catalog.clear();
                                    self.change_staged_hunk_catalog.clear();
                                    self.change_unstaged_hunk_catalog.clear();
                                    self.selected_change_paths.clear();
                                    self.change_stage_hunks.clear();
                                    self.selected_annotation_atoms.clear();
                                    self.change_sequence_steps.clear();
                                    self.change_preview_digest.clear();
                                    self.change_tree = value["prospective_index_tree_oid"]
                                        .as_str()
                                        .or_else(|| {
                                            value
                                                .pointer("/git_snapshot_metadata/index_tree_oid")
                                                .and_then(Value::as_str)
                                        })
                                        .unwrap_or("")
                                        .into();
                                }
                                self.change_catalog_revision = revision.into();
                                self.change_revision = revision.into();
                                if self.change_mode == "details" {
                                    self.change_path_catalog.extend(change_path_catalog(&value));
                                    self.change_staged_hunk_catalog
                                        .extend(hunk_catalog(&value, "staged"));
                                    self.change_unstaged_hunk_catalog
                                        .extend(hunk_catalog(&value, "unstaged"));
                                }
                            }
                        }
                        if done.label == "Stage preview" && value["success"] == true {
                            self.change_tree =
                                value["prospective_tree_oid"].as_str().unwrap_or("").into();
                        }
                        if let Some(digest) = value["preview_digest"].as_str() {
                            self.change_preview_digest = digest.into();
                        }
                        self.snapshot = Some(value);
                        self.snapshot_view = done.label.clone();
                        self.refilter();
                        self.status = format!(
                            "{}: response received{}",
                            done.label,
                            if self.rows.len() >= MAX_ROWS {
                                " (display capped)"
                            } else {
                                ""
                            }
                        );
                        self.last_probe = Instant::now() - Duration::from_secs(30);
                    }
                    Err(error) => {
                        if done.live {
                            self.auto_live = false;
                            self.last_live = Instant::now();
                        }
                        self.status = format!(
                            "{}: {error} (previous response, if any, is not fresh)",
                            done.label
                        );
                    }
                }
            }
            Some(Err(mpsc::TryRecvError::Disconnected)) => {
                self.busy = None;
                self.busy_cancel = None;
                self.receiver = None;
                self.status = "Operation worker disconnected; outcome unknown.".into();
>>>>>>> origin/feat/git-change-intelligence
            }
        }
    }
    fn lifecycle(&mut self, ctx: &egui::Context, action: &str) {
<<<<<<< HEAD
        let data = request("lifecycle", json!({"action": action, "confirmed": true}));
=======
        let data = request("lifecycle", json!({"action": action}));
>>>>>>> origin/feat/git-change-intelligence
        if action == "start" {
            self.submit(ctx, "Start Hub".into(), data);
        } else {
            self.confirm(&format!("{action} Hub (may interrupt active work)"), data);
        }
    }
    fn clear_response(&mut self) {
<<<<<<< HEAD
<<<<<<< HEAD
        self.trace_workspace.leave();
        self.response_error = None;
        self.deferred_read_refresh = None;
=======
>>>>>>> origin/feat/git-change-intelligence
        self.rows.clear();
        self.visible.clear();
        self.detail = None;
        self.record_detail = None;
        self.snapshot = None;
        self.snapshot_view.clear();
        self.reveal_trace = false;
<<<<<<< HEAD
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
        self.scope_id = self.scope_id.wrapping_add(1);
        self.view_id = self.view_id.wrapping_add(1);
        self.history = history::History::default();
        self.shell.expanded_actions = false;
        self.shell.open_plan_editor = false;
        self.view_cache.clear();
        self.evicted_views.clear();
        self.drafts = drafts::State::default();
        self.shell.drafts_open = false;
        self.settings_draft = settings::Draft::default();
        self.knowledge_workflow = knowledge_workflow::Workflow::default();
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
        self.board_plan_filter.clear();
        self.board_filter = work_board::Filter::default();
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
        self.task_form_baseline = None;
        self.task_contract_lists = None;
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
        self.knowledge_decision = "confirmed_issue".into();
        self.knowledge_init_operation_id.clear();
        self.knowledge_save_operation_id.clear();
        self.knowledge_review_operation_id.clear();
        self.knowledge_batch_operation_id.clear();
        self.knowledge_preview_digest.clear();
        self.knowledge_limit = 100;
        self.filter.clear();
    }
    // Switching selected records must not silently throw away an edited plan.
    // Park bounded drafts in memory only, fenced by the repository scope.
    fn select_plan_target(&mut self, plan_id: &str, task_id: &str, revision: &str) -> bool {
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
                    self.status = "Save or restore a plan draft before opening another; the draft memory limit has been reached.".into();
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
=======
        self.live_events.clear();
        self.auto_live = false;
        self.change_path_catalog.clear();
        self.change_catalog_revision.clear();
        self.change_staged_hunk_catalog.clear();
        self.change_unstaged_hunk_catalog.clear();
        self.selected_change_paths.clear();
        self.change_stage_hunks.clear();
        self.selected_annotation_atoms.clear();
        self.change_sequence_steps.clear();
        self.change_preview_digest.clear();
        self.change_revision.clear();
        self.change_tree.clear();
=======
        self.rows.clear(); self.visible.clear(); self.detail = None; self.record_detail = None;
        self.snapshot = None; self.snapshot_view.clear(); self.reveal_trace = false;
        self.publication_preview = None;
        self.publication_digest.clear();
        self.live_events.clear(); self.auto_live = false;
        self.work_center_offset = 0;
        self.work_center_receipt_offset = 0;
        self.plan_task_offset = 0;
        self.trace_offset = 0;
        self.activity_after = 0;
        self.activity_before = None;
>>>>>>> origin/feat/verified-execution-engine
    }
    fn refresh(&mut self, ctx: &egui::Context) {
        let view = self.current();
        let data = match view {
            "Updates" => request("update_status", json!({})),
<<<<<<< HEAD
            "Tasks" => request(
                "task_page",
                json!({"root": self.repo, "offset": self.task_offset, "query": self.task_query}),
            ),
            "Agent event stream" => request(
                "event_page",
                json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor}),
            ),
            "Changes & commits" => request(
                "change_plan",
                json!({
                    "root": self.repo, "mode": self.change_mode, "base": self.change_base,
                    "head": self.change_head, "path": self.entity, "offset": self.change_offset,
                    "expected_revision": self.change_expected
                }),
            ),
            "Vision review" => {
                self.status = "Choose an image and enter a prompt first.".into();
                return;
            }
            _ => view_request(view, &self.repo, &self.entity),
>>>>>>> origin/feat/git-change-intelligence
=======
            "Telemetry report" => telemetry_report_request(self.telemetry_days),
            "Activity" => activity_page_request(self.activity_after, self.activity_before),
            "Tasks" => request("task_page", json!({"root": self.repo, "offset": self.task_offset, "query": self.task_query})),
            "Agent event stream" => request("event_page", json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})),
            "Vision review" => { self.status = "Choose an image and enter a prompt first.".into(); return; }
            _ => view_request(view, &self.repo, &self.entity, match view {
                "Work Center" => self.work_center_offset,
                "Plan execution" => self.plan_task_offset,
                "Trace index" => self.trace_offset,
                _ => 0,
            }, if view == "Work Center" { self.work_center_receipt_offset } else { 0 }),
>>>>>>> origin/feat/verified-execution-engine
        };
        self.apply_task_form(form, description);
        true
    }
<<<<<<< HEAD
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
        if !self.cache_current_view() {
            return false;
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
        self.trace_request_id = request_id;
        self.trace_offset = 0;
        self.filter.clear();
        self.refresh(ctx);
        true
    }
    fn select_failed_request_history(&mut self) {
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
=======
    fn operations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        match self.page {
            1 => {
                if matches!(self.current(), "Async jobs" | "Work orders") {
                    let async_job = self.current() == "Async jobs";
                    let op = if async_job { "async_job" } else { "work_order" };
                    ui.label(if async_job {
                        "Async job ID"
                    } else {
                        "Work order ID"
                    });
                    ui.text_edit_singleline(&mut self.entity);
                    if !async_job {
                        ui.label("Answer for continuation");
                        ui.text_edit_multiline(&mut self.reason);
                    }
                    ui.horizontal_wrapped(|ui| {
                        let actions: &[(&str, &str)] = if async_job { &[("Status", "status"), ("Result", "result"), ("Cancel", "cancel")] }
                            else { &[("Status", "status"), ("Result", "get"), ("Cancel", "cancel"), ("Continue", "continue")] };
                        for (title, action) in actions {
                            if ui.button(*title).clicked() {
                                let data = request(op, json!({"id": self.entity, "action": action, "answer": self.reason, "confirmed": true}));
                                if matches!(*action, "cancel" | "continue") { self.confirm(title, data); }
                                else { self.submit(ctx, (*title).into(), data); }
                            }
                        }
                    });
                    return;
                }
                if self.current() == "Trace index" {
                    ui.small("Full inputs and outputs are captured only when detailed telemetry is enabled. Stored details appear as recorded; local access only; separate local retention policy.");
                    let previous = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Trace index")
                        .and_then(|snapshot| trace_page_target(snapshot, false));
                    let next = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Trace index")
                        .and_then(|snapshot| trace_page_target(snapshot, true));
                    ui.horizontal(|ui| {
                        ui.add_enabled_ui(self.busy.is_none(), |ui| {
                            if ui.add_enabled(previous.is_some(), egui::Button::new("Previous page")).clicked() {
                                self.trace_offset = previous.unwrap_or(0);
                                self.refresh(ctx);
                            }
                            if ui.add_enabled(next.is_some(), egui::Button::new("Next page")).clicked() {
                                self.trace_offset = next.unwrap_or(0);
                                self.refresh(ctx);
                            }
                        });
                        if let Some(snapshot) = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Trace index") {
                            ui.label(format!("{} records · offset {} · page size {}",
                                snapshot["total"].as_i64().unwrap_or(0),
                                snapshot["offset"].as_i64().unwrap_or(0),
                                snapshot["limit"].as_i64().unwrap_or(0)));
                        }
                    });
                    ui.horizontal_wrapped(|ui| {
                        ui.label("Trace ID");
                        ui.text_edit_singleline(&mut self.entity);
                        ui.label("After sequence");
                        ui.add(egui::DragValue::new(&mut self.trace_cursor).range(0..=i64::MAX));
                        if ui.button("Load trace events").clicked() {
                            self.submit(
                                ctx,
                                "Trace detail".into(),
                                request(
                                    "trace_detail",
                                    json!({"id": self.entity, "after": self.trace_cursor}),
                                ),
                            );
                        }
                    });
                }
            }
            2 => {
                if matches!(self.current(), "Work Center" | "Plan execution") {
                    ui.label(if self.current() == "Work Center" { "Agent OS task ID" } else { "Repository plan ID" });
                    if ui.text_edit_singleline(&mut self.entity).changed() { self.clear_response(); }
                    ui.small("Verification status is read-only. Task actions are checked again by the Hub.");
                    if self.current() == "Work Center"
                        && ui.add_enabled(!self.entity.trim().is_empty() && self.busy.is_none(),
                            egui::Button::new("View task history")).clicked()
                    {
                        if let Some((page, view)) = view_location("Agent event stream") {
                            self.stream_id = task_event_stream(&self.entity);
                            self.event_cursor = 0;
                            self.auto_live = false;
                            self.live_events.clear();
                            self.page = page;
                            self.view = view;
                            self.refresh(ctx);
                        }
                    }
                    if self.current() == "Work Center" {
                        let revision = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Work Center")
                            .and_then(|value| value.pointer("/completion/execution/contract_revision"))
                            .and_then(Value::as_i64).unwrap_or(0);
                        ui.collapsing("Amend execution graph", |ui| {
                            ui.small("Add obligations or strengthen metadata. Existing obligations, inventory, and prerequisites cannot be removed. Changed proofs are invalidated by the Hub.");
                            ui.small(if revision > 0 { format!("Current contract revision: {revision}") }
                                else { "Current contract revision unavailable; refresh before editing.".into() });
                            ui.label("Graph amendment reason");
                            ui.text_edit_singleline(&mut self.reason);
                            ui.label("Additive graph amendment (JSON object)");
                            ui.add(egui::TextEdit::multiline(&mut self.graph_patch).desired_rows(5));
                            ui.small("Example: {\"add_criteria\":[\"Review release evidence\"],\"units\":{\"Review release evidence\":{\"dimension\":\"release\",\"priority\":80}}}");
                            if ui.add_enabled(revision > 0 && !self.entity.trim().is_empty()
                                && !self.reason.trim().is_empty() && !self.graph_patch.trim().is_empty()
                                && self.busy.is_none(), egui::Button::new("Revise graph (Hub validates)" )).clicked()
                            {
                                self.confirm("Revise execution graph", work_center_graph_revision(
                                    &self.repo, &self.entity, revision, &self.reason, &self.graph_patch));
                            }
                            ui.small("Plan-bound tasks require plan reconciliation; the Hub rejects standalone amendments.");
                        });
                        ui.collapsing("Reconcile plan-bound task contract", |ui| {
                            ui.small("This uses the Hub's plan and specification revision CAS plus the persisted task/session binding. Select a task card in Plan board to prefill the plan revision; enter the current specification SHA-256 from the repository.");
                            ui.label("Stable steering ID (reuse for replay)");
                            ui.text_edit_singleline(&mut self.steering_id);
                            ui.label("Repository-relative specification path and complete updated content");
                            ui.text_edit_singleline(&mut self.steering_spec_path);
                            ui.add(egui::TextEdit::multiline(&mut self.steering_spec_content).desired_rows(6));
                            ui.label("Acceptance criteria (one per line)");
                            ui.add(egui::TextEdit::multiline(&mut self.steering_criteria).desired_rows(4));
                            ui.label("Expected current plan SHA-256 revision");
                            ui.text_edit_singleline(&mut self.steering_plan_revision);
                            ui.label("Expected current specification SHA-256 (PowerShell: Get-FileHash -Algorithm SHA256 <path>)");
                            ui.text_edit_singleline(&mut self.steering_spec_revision);
                            ui.label("Change summary and optional execution patch JSON object");
                            ui.text_edit_singleline(&mut self.steering_summary);
                            ui.add(egui::TextEdit::multiline(&mut self.steering_execution_patch).desired_rows(3));
                            if ui.add_enabled(!self.entity.trim().is_empty()
                                && !self.steering_id.trim().is_empty()
                                && !self.steering_spec_path.trim().is_empty()
                                && !self.steering_spec_content.trim().is_empty()
                                && !self.steering_criteria.trim().is_empty()
                                && !self.steering_plan_revision.trim().is_empty()
                                && !self.steering_spec_revision.trim().is_empty()
                                && !self.steering_summary.trim().is_empty()
                                && self.busy.is_none(), egui::Button::new("Reconcile plan contract (Hub checks binding and CAS)" )).clicked()
                            {
                                self.confirm("Reconcile plan contract", work_center_plan_steering(
                                    &self.repo, &self.entity, &self.steering_id, &self.steering_spec_path,
                                    &self.steering_spec_content, &self.steering_criteria,
                                    &self.steering_plan_revision, &self.steering_spec_revision,
                                    &self.steering_summary, &self.steering_execution_patch));
                            }
                        });
                        ui.collapsing("Report blocking problem", |ui| {
                            ui.label("Unique problem ID");
                            ui.text_edit_singleline(&mut self.problem_id);
                            ui.label("Problem title");
                            ui.text_edit_singleline(&mut self.problem_title);
                            ui.label("Affected criterion (exact contract text)");
                            ui.text_edit_singleline(&mut self.problem_criterion);
                            ui.checkbox(&mut self.share_problem, "Share title and criterion as an unverified historical lead in this repository");
                            ui.small("The Hub checks task ownership and criterion identity. Sharing excludes task IDs, evidence IDs and private checkpoint details.");
                            if ui.add_enabled(!self.entity.trim().is_empty() && !self.problem_id.trim().is_empty()
                                && !self.problem_title.trim().is_empty() && !self.problem_criterion.trim().is_empty()
                                && self.busy.is_none(), egui::Button::new("Report problem (Hub validates)" )).clicked()
                            {
                                self.confirm("Report execution problem", work_center_problem_report(
                                    &self.repo, &self.entity, &self.problem_id, &self.problem_title,
                                    &self.problem_criterion, self.share_problem));
                            }
                        });
                        ui.collapsing("Record independently signed disposition", |ui| {
                            ui.small("The reviewer must be different from the reporter and configured in the Hub. Signature is verified against the canonical task and repository payload. This decision never waives evidence.");
                            ui.label("Problem ID");
                            ui.text_edit_singleline(&mut self.disposition_id);
                            ui.label("Unique decision ID");
                            ui.text_edit_singleline(&mut self.disposition_decision_id);
                            egui::ComboBox::from_id_salt("execution_problem_disposition")
                                .selected_text(&self.disposition_action).show_ui(ui, |ui| {
                                    for action in ["defer", "reject", "resume", "publish"] {
                                        ui.selectable_value(&mut self.disposition_action, action.into(), action);
                                    }
                                });
                            ui.label("Reason");
                            ui.text_edit_singleline(&mut self.disposition_reason);
                            ui.label("Configured reviewer ID");
                            ui.text_edit_singleline(&mut self.disposition_reviewer);
                            ui.label("Reviewer Ed25519 signature (base64)");
                            ui.text_edit_singleline(&mut self.disposition_signature);
                            if ui.add_enabled(!self.entity.trim().is_empty() && !self.disposition_id.trim().is_empty()
                                && !self.disposition_decision_id.trim().is_empty() && !self.disposition_reason.trim().is_empty()
                                && !self.disposition_reviewer.trim().is_empty() && !self.disposition_signature.trim().is_empty()
                                && self.busy.is_none(), egui::Button::new("Record disposition (Hub verifies signature)" )).clicked()
                            {
                                self.confirm("Record problem disposition", work_center_problem_disposition(
                                    &self.repo, &self.entity, &self.disposition_id, &self.disposition_decision_id,
                                    &self.disposition_action, &self.disposition_reason,
                                    &self.disposition_reviewer, &self.disposition_signature));
                            }
                        });
                        ui.collapsing("Publish approved problem as repository knowledge", |ui| {
                            ui.small("Requires a share-enabled report, signed reviewer approval with action=publish, initialized knowledge project, privacy flag, and operator authorization. Preview and apply use Hub digest and file-revision CAS.");
                            ui.label("Problem ID");
                            if ui.text_edit_singleline(&mut self.problem_id).changed() {
                                self.publication_preview = None;
                                self.publication_digest.clear();
                            }
                            ui.label("Current knowledge file revision (empty for create)");
                            if ui.text_edit_singleline(&mut self.publication_revision).changed() {
                                self.publication_preview = None;
                                self.publication_digest.clear();
                            }
                            if ui.add_enabled(!self.entity.trim().is_empty() && !self.problem_id.trim().is_empty()
                                && self.busy.is_none(), egui::Button::new("Preview knowledge publication" )).clicked()
                            {
                                self.publication_preview = None;
                                self.publication_digest.clear();
                                self.submit(ctx, "Preview knowledge publication".into(), work_center_knowledge_publication(
                                    &self.repo, &self.entity, &self.problem_id, &self.publication_revision,
                                    "", "", false));
                            }
                            if let Some(preview) = &self.publication_preview {
                                ui.label("Hub publication preview");
                                ui.label(serde_json::to_string_pretty(preview.get("preview").unwrap_or(preview)).unwrap_or_default());
                                if let Some(digest) = preview.get("preview_digest").and_then(Value::as_str) {
                                    self.publication_digest = digest.to_owned();
                                    ui.label(format!("Reviewed candidate digest: {digest}"));
                                }
                            }
                            ui.label("Unique operation ID");
                            ui.text_edit_singleline(&mut self.publication_operation_id);
                            if ui.add_enabled(self.publication_digest.len() == 64 && !self.publication_operation_id.trim().is_empty()
                                && self.busy.is_none(), egui::Button::new("Apply reviewed publication" )).clicked()
                            {
                                self.confirm("Apply knowledge publication", work_center_knowledge_publication(
                                    &self.repo, &self.entity, &self.problem_id, &self.publication_revision,
                                    &self.publication_digest, &self.publication_operation_id, true));
                            }
                        });
                        let ready = self.snapshot_view == "Work Center"
                            && self.snapshot.as_ref().is_some_and(work_center_completion_ready);
                        ui.label("Task action reason");
                        ui.text_edit_singleline(&mut self.reason);
                        ui.horizontal(|ui| {
                            if ui.add_enabled(ready && !self.reason.trim().is_empty(), egui::Button::new("Complete task")).clicked() {
                                self.confirm("Complete task", work_center_task_action(&self.repo, &self.entity,
                                    "complete", &self.reason));
                            }
                            if ui.add_enabled(!self.entity.trim().is_empty() && !self.reason.trim().is_empty(),
                                egui::Button::new("Fail task")).clicked()
                            {
                                self.confirm("Fail task", work_center_task_action(&self.repo, &self.entity,
                                    "fail", &self.reason));
                            }
                        });
                    }
                    if self.current() == "Plan execution" {
                        let page = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Plan execution")
                            .map(|value| &value["execution"]["task_page"]);
                        let has_more = page.and_then(|value| value["has_more"].as_bool()).unwrap_or(false);
                        let total = page.and_then(|value| value["total"].as_i64()).unwrap_or(0);
                        let first = if total == 0 { 0 } else { self.plan_task_offset + 1 };
                        let last = (self.plan_task_offset + 64).min(total);
                        ui.horizontal_wrapped(|ui| {
                            if ui.add_enabled(self.plan_task_offset >= 64, egui::Button::new("Previous 64 tasks")).clicked() {
                                self.plan_task_offset = self.plan_task_offset.saturating_sub(64);
                                self.refresh(ctx);
                            }
                            if ui.add_enabled(has_more, egui::Button::new("Next 64 tasks")).clicked() {
                                self.plan_task_offset = self.plan_task_offset.saturating_add(64).min(i32::MAX as i64);
                                self.refresh(ctx);
                            }
                            ui.label(format!("Tasks {first}–{last} of {total}"));
                        });
                    }
                    return;
                }
                if self.current() == "Vision review" {
                    ui.small("Raster images are not semantically indexed. Review is opt-in and sends the selected PNG/JPEG to the configured vision route.");
                    ui.label("Image file (PNG or JPEG, maximum 8 MiB)");
                    ui.text_edit_singleline(&mut self.vision_path);
                    ui.label("Review prompt");
                    ui.text_edit_multiline(&mut self.prompt);
                    if ui.button("Run vision review").clicked() {
                        self.confirm("Run vision review", request("vision_review",
                            json!({"file": self.vision_path, "prompt": self.prompt, "confirmed": true})));
                    }
                    return;
                }
                if self.view == 1 {
                    ui.horizontal_wrapped(|ui| {
                        egui::ComboBox::from_id_salt("memory_scope")
                            .selected_text(&self.memory_scope)
                            .show_ui(ui, |ui| {
                                for scope in [
                                    "global",
                                    "repository",
                                    "clone",
                                    "worktree",
                                    "branch",
                                    "task",
                                    "session",
                                ] {
                                    ui.selectable_value(
                                        &mut self.memory_scope,
                                        scope.into(),
                                        scope,
                                    );
                                }
                            });
                        egui::ComboBox::from_id_salt("memory_kind")
                            .selected_text(&self.memory_kind)
                            .show_ui(ui, |ui| {
                                for kind in [
                                    "fact",
                                    "decision",
                                    "convention",
                                    "gotcha",
                                    "hypothesis",
                                    "assumption",
                                    "playbook",
                                    "capability_observation",
                                    "environment_capsule",
                                    "finding",
                                    "reusable_candidate",
                                    "contract_mapping",
                                    "rejected_approach",
                                    "unknown",
                                    "validation",
                                ] {
                                    ui.selectable_value(&mut self.memory_kind, kind.into(), kind);
                                }
                            });
                    });
                    if matches!(self.memory_scope.as_str(), "task" | "session") {
                        ui.label("Task or session identity");
                        ui.text_edit_singleline(&mut self.memory_scope_id);
                    }
                    ui.label("Memory key and value (text or JSON)");
                    ui.text_edit_singleline(&mut self.memory_key);
                    ui.text_edit_multiline(&mut self.memory_value);
                    ui.horizontal(|ui| {
                        for (title, op) in [("Record fact", "memory_record"), ("Delete fact", "memory_delete")] {
                            if ui.button(title).clicked() {
                                self.confirm(title, request(op, json!({"root": self.repo, "key": self.memory_key,
                                    "value": self.memory_value, "scope": self.memory_scope, "kind": self.memory_kind,
                                    "task_id": self.memory_scope_id, "session_id": self.memory_scope_id, "confirmed": true})));
                            }
                        }
                    });
                    return;
                }
                if self.view == 2 {
                    ui.label("Incident operation class and message");
                    ui.text_edit_singleline(&mut self.incident_kind);
                    ui.text_edit_multiline(&mut self.incident_message);
                    if ui.button("Record incident").clicked() {
                        self.confirm("Record incident", request("incident", json!({"root": self.repo,
                            "kind": self.incident_kind, "message": self.incident_message, "confirmed": true})));
                    }
                    return;
                }
                ui.horizontal_wrapped(|ui| {
                    ui.label("Server-side task search");
                    if ui.text_edit_singleline(&mut self.task_query).changed() {
                        self.task_offset = 0;
                    }
                    if ui.button("Search tasks").clicked() {
                        self.task_offset = 0;
                        self.refresh(ctx);
                    }
                    if ui
                        .add_enabled(self.task_offset >= 100, egui::Button::new("Previous 100"))
                        .clicked()
                    {
                        self.task_offset = self.task_offset.saturating_sub(100);
                        self.refresh(ctx);
                    }
                    let more = self.snapshot_view == "Tasks"
                        && self.snapshot.as_ref().is_some_and(|v| {
                            v["has_more"].as_bool().unwrap_or_else(|| {
                                v["tasks"].as_array().is_some_and(|a| a.len() == 100)
                            })
                        });
                    if ui
                        .add_enabled(more, egui::Button::new("Next 100"))
                        .clicked()
                    {
                        self.task_offset = (self.task_offset + 100).min(i32::MAX as i64);
                        self.refresh(ctx);
                    }
                    ui.label(format!("Offset {}", self.task_offset));
                });
                ui.collapsing("Create task contract", |ui| {
                    ui.horizontal_wrapped(|ui| {
                        egui::ComboBox::from_id_salt("task_scope").selected_text(&self.task_scope).show_ui(ui, |ui| {
                            for scope in ["task", "session", "repository", "system"] { ui.selectable_value(&mut self.task_scope, scope.into(), scope); }
                        });
                        egui::ComboBox::from_id_salt("task_risk").selected_text(&self.task_risk).show_ui(ui, |ui| {
                            for risk in ["low", "normal", "high"] { ui.selectable_value(&mut self.task_risk, risk.into(), risk); }
                        });
                    });
                    ui.label("Goal");
                    ui.text_edit_multiline(&mut self.goal);
                    ui.label("Each line: source_review:, test:, or benchmark: followed by criterion");
                    ui.text_edit_multiline(&mut self.criteria);
                    if self.task_scope == "session" {
                        ui.label("Session ID");
                        ui.text_edit_singleline(&mut self.task_session_id);
                    }
                    if ui.button("Create task").clicked() {
                        self.confirm("Create task", request("task_create", json!({"root": self.repo,
                            "goal": self.goal, "criteria": self.criteria, "scope": self.task_scope,
                            "session_id": if self.task_scope == "session" { &self.task_session_id } else { "" },
                            "risk": self.task_risk, "confirmed": true})));
                    }
                });
                ui.label("Task ID and reason (repository required)");
                ui.text_edit_singleline(&mut self.entity);
                ui.text_edit_singleline(&mut self.reason);
                ui.horizontal_wrapped(|ui| {
                    for (title, action) in [
                        ("Inspect", "get"),
                        ("Complete", "complete"),
                        ("Fail", "fail"),
                    ] {
                        if ui.button(title).clicked() {
                            let data = request(
                                "task",
                                json!({"root": self.repo, "id": self.entity,
                                "reason": self.reason, "action": action, "confirmed": true}),
                            );
                            if action == "get" {
                                self.submit(ctx, title.into(), data);
                            } else {
                                self.confirm(title, data);
                            }
                        }
                    }
                });
            }
            3 => {
                if self.current() == "Semaphores" {
                    ui.label("Semaphore name; owner ID (acquire) or lease ID (release)");
                    ui.text_edit_singleline(&mut self.semaphore);
                    ui.text_edit_singleline(&mut self.entity);
                    ui.add(egui::DragValue::new(&mut self.capacity).range(1..=100));
                    ui.horizontal(|ui| {
                        for (title, op) in [("Acquire", "semaphore_acquire"), ("Release", "semaphore_release")] {
                            if ui.button(title).clicked() {
                                self.confirm(title, request(op, json!({"name": self.semaphore,
                                    "id": self.entity, "capacity": self.capacity, "confirmed": true})));
                            }
                        }
                    });
                    return;
                }
                if self.current() == "File leases" {
                    ui.label("Lease ID");
                    ui.text_edit_singleline(&mut self.entity);
                    if ui.button("Release lease").clicked() {
                        self.confirm(
                            "Release file lease",
                            request(
                                "lease_release",
                                json!({"id": self.entity, "confirmed": true}),
                            ),
                        );
                    }
                    return;
                }
                if self.current() == "Worktrees" {
                    self.worktrees(ui);
                    return;
                }
                ui.label("Plan ID, current file revision (required for edits)");
                ui.text_edit_singleline(&mut self.entity);
                ui.text_edit_singleline(&mut self.revision);
                ui.label("Plan/task title and description");
                ui.text_edit_singleline(&mut self.plan_title);
                ui.text_edit_multiline(&mut self.description);
                ui.label("Plan task ID (for task edit/delete)");
                ui.text_edit_singleline(&mut self.plan_task);
                ui.horizontal_wrapped(|ui| {
                    for (title, op) in [("Create plan", "plan_create"), ("Update plan", "plan_update"),
                        ("Add plan task", "plan_task_create"), ("Edit plan task", "plan_task_edit"), ("Delete plan task", "plan_task_delete")] {
                        if ui.button(title).clicked() {
                            self.confirm(title, request(op, json!({"root": self.repo, "id": self.entity,
                                "title": self.plan_title, "description": self.description, "revision": self.revision,
                                "task_id": self.plan_task, "confirmed": true})));
                        }
                    }
                });
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_id_salt("plan_move").selected_text(&self.plan_status).show_ui(ui, |ui| {
                        for status in ["planned", "ready", "in_progress", "blocked"] {
                            ui.selectable_value(&mut self.plan_status, status.into(), status);
                        }
                    });
                    if ui.button("Move task").clicked() {
                        self.confirm("Move plan task", request("plan_task_move", json!({
                            "root": self.repo, "id": self.entity, "task_id": self.plan_task,
                            "revision": self.revision, "status": self.plan_status, "confirmed": true})));
                    }
                });
                ui.collapsing("Session briefing", |ui| {
                    ui.label("Agent ID");
                    ui.text_edit_singleline(&mut self.reason);
                    if ui.button("Load briefing").clicked() {
                        self.submit(
                            ctx,
                            "Session briefing".into(),
                            request(
                                "session_briefing",
                                json!({"id": self.reason, "confirmed": true}),
                            ),
                        );
                    }
                });
            }
            4 => {
                ui.horizontal_wrapped(|ui| {
                    for (title, action) in [
                        ("Register", "register"),
                        ("Reindex", "refresh"),
                        ("Pause", "pause"),
                        ("Resume", "resume"),
                        ("Unregister (keep data)", "unregister"),
                    ] {
                        if ui.button(title).clicked() {
                            self.confirm(
                                title,
                                request(
                                    "project",
                                    json!({"root": self.repo,
                                "action": action, "confirmed": true}),
                                ),
                            );
                        }
                    }
                });
                ui.horizontal_wrapped(|ui| {
                    for (title, action) in [
                        ("Pause all", "pause"),
                        ("Resume all", "resume"),
                        ("Cleanup missing", "cleanup_deleted"),
                    ] {
                        if ui.button(title).clicked() {
                            self.confirm(
                                title,
                                request(
                                    "global_preprocess",
                                    json!({"action": action, "confirmed": true}),
                                ),
                            );
                        }
                    }
                });
            }
            5 => {
                if self.current() == "Worktrees" {
                    self.worktrees(ui);
                }
            }
            6 => {
<<<<<<< HEAD
                ui.label(
                    "Compare automatic and high-complexity model routes (runs inference twice)",
                );
=======
                if self.current() == "Telemetry report" {
                    ui.horizontal(|ui| {
                        ui.label("Reporting window (days)");
                        ui.add(egui::DragValue::new(&mut self.telemetry_days).range(1..=365));
                        if ui.button("Refresh report").clicked() {
                            self.submit(ctx, "Telemetry report".into(), telemetry_report_request(self.telemetry_days));
                        }
                    });
                    return;
                }
                ui.label("Compare automatic and high-complexity model routes (runs inference twice)");
>>>>>>> origin/feat/verified-execution-engine
                ui.text_edit_multiline(&mut self.prompt);
                if ui.button("Compare models").clicked() {
                    self.confirm(
                        "Run two model requests",
                        request("compare", json!({"prompt": self.prompt})),
                    );
                }
            }
            7 => {
                ui.horizontal_wrapped(|ui| {
                    for action in MAINTENANCE {
                        if ui.button(*action).clicked() {
                            self.confirm(
                                action,
                                request(
                                    "maintenance",
                                    json!({"action": action, "confirmed": true}),
                                ),
                            );
                        }
                    }
                });
            }
            8 => {
                if self.current() == "Updates" {
                    ui.small("Managed installations only. The Hub checks the exact release candidate again before scheduling the update and restart.");
                    if ui.button("Check for updates").clicked() {
                        self.confirm(
                            "Updates",
                            request("update_check", json!({"confirmed": true})),
                        );
                    }
                    ui.label(format!(
                        "Candidate: {} / {}",
                        self.update_version, self.update_revision
                    ));
                    if ui
                        .add_enabled(
                            !self.update_version.is_empty() && self.update_revision.len() == 40,
                            egui::Button::new("Install reviewed candidate"),
                        )
                        .clicked()
                    {
                        self.confirm("Install reviewed release and restart Hub", request("update_install", json!({
                            "version": self.update_version, "revision": self.update_revision, "confirmed": true})));
                    }
                    return;
                }
                let has_snapshot = self.snapshot.is_some();
                let (current_profile, current_mode, bool_settings) = self.snapshot.as_ref()
                    .map(|snapshot| (
                        setting_string(snapshot, "hardware.profile").unwrap_or("unavailable").to_owned(),
                        setting_string(snapshot, "telemetry.mode").unwrap_or("unavailable").to_owned(),
                        OPERATOR_BOOL_SETTINGS.iter().map(|(label, key)| (*label, *key, setting_bool(snapshot, key))).collect::<Vec<_>>(),
                    ))
                    .unwrap_or_else(|| (
                        "unavailable".to_owned(),
                        "unavailable".to_owned(),
                        OPERATOR_BOOL_SETTINGS.iter().map(|(label, key)| (*label, *key, None)).collect(),
                    ));
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_id_salt("hardware_profile")
                        .selected_text(&current_profile)
                        .show_ui(ui, |ui| {
                            for profile in ["auto", "cpu", "integrated", "low", "balanced", "medium", "high", "max"] {
                                if ui.selectable_label(current_profile == profile, profile).clicked()
                                    && current_profile != profile {
                                    self.confirm("Apply hardware profile", request("setting", json!({
                                        "key": "hardware.profile", "value": profile, "confirmed": true})));
                                }
                            }
                        });
                    ui.label(format!("Telemetry: {current_mode}"));
                    for (title, mode) in [("Off", "off"), ("Minimal", "minimal"), ("Detailed", "full")] {
                        if ui.button(title).clicked() && current_mode != mode {
                            self.confirm(&format!("Set telemetry to {title} (detailed mode may retain sensitive request content)"),
                                request("telemetry", json!({"mode": mode, "confirmed": true})));
                        }
                    }
                });
                if has_snapshot {
                    ui.separator();
                    ui.label("Saved operator settings · values from the last refresh");
                    ui.horizontal_wrapped(|ui| {
                        for (label, key, value) in bool_settings {
                            match value {
                                Some(current) => {
                                    let mut enabled = current;
                                    if ui.checkbox(&mut enabled, label).changed() {
                                        self.confirm(&format!("Save {label}"), request("setting", json!({
                                            "key": key, "value": enabled, "confirmed": true})));
                                    }
                                }
                                None => { ui.label(format!("{label}: unavailable")); }
                            }
                        }
                    });
                } else {
                    ui.label("Refresh Settings to load the active configuration.");
                }
                if ui.button("Reset configuration overrides").clicked() {
                    self.confirm("Reset configuration overrides", request("config_reset", json!({"confirmed": true})));
                }
            }
            9 => {
                if self.current() == "Activity" {
                    let previous = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Activity")
                        .and_then(|snapshot| activity_page_target(snapshot, false));
                    let next = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Activity")
                        .and_then(|snapshot| activity_page_target(snapshot, true));
                    ui.horizontal(|ui| {
                        if ui.add_enabled(self.busy.is_none() && previous.is_some(), egui::Button::new("Older activity")).clicked() {
                            self.activity_after = 0;
                            self.activity_before = previous;
                            self.refresh(ctx);
                        }
                        if ui.add_enabled(self.busy.is_none() && next.is_some(), egui::Button::new("Newer activity")).clicked() {
                            self.activity_after = next.unwrap_or(0);
                            self.activity_before = None;
                            self.refresh(ctx);
                        }
                        if let Some(snapshot) = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Activity") {
                            let first = snapshot["events"].as_array().and_then(|events| events.first())
                                .and_then(|event| event["seq"].as_i64()).unwrap_or(0);
                            let last = snapshot["events"].as_array().and_then(|events| events.last())
                                .and_then(|event| event["seq"].as_i64()).unwrap_or(0);
                            ui.label(format!("Showing {first}–{last} · retained {}–{}",
                                snapshot["oldest"].as_i64().unwrap_or(0),
                                snapshot["cursor"].as_i64().unwrap_or(0)));
                        }
                    });
                }
                if self.current() == "Agent event stream" {
                    ui.label("Scoped agent event stream ID (repository root required)");
                    if ui.text_edit_singleline(&mut self.stream_id).changed() {
                        self.event_cursor = 0;
                        self.clear_response();
                    }
                    ui.horizontal_wrapped(|ui| {
                        ui.label("Resume after sequence");
                        if ui.add(egui::DragValue::new(&mut self.event_cursor).range(0..=i64::MAX)).changed() { self.auto_live = false; self.live_events.clear(); }
                        if ui.button("Read history page").clicked() { self.auto_live = false; self.live_events.clear(); self.refresh(ctx); }
                        if ui.button("Collect live SSE (5 seconds)").clicked() {
                            self.submit(ctx, "Agent event stream".into(), request("event_stream",
                                json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
                        }
                    });
                    ui.small("Retention gaps and cursor resets are reported in Raw fields. Live follow is opt-in, pauses when hidden or unfocused, and retains at most 500 records.");
                }
            }
            10 => {
                ui.label(
                    "ZIP file path (export requires a new file; import requires repository root)",
                );
                ui.text_edit_singleline(&mut self.archive_path);
                ui.horizontal_wrapped(|ui| {
                    for (title, op) in [
                        ("Export project", "bundle_export"),
                        ("Import project", "bundle_import"),
                        ("Export encrypted diagnostics", "diagnostics_export"),
                    ] {
                        if ui.button(title).clicked() {
                            self.confirm(
                                title,
                                request(
                                    op,
                                    json!({"file": self.archive_path,
                                "root": self.repo, "confirmed": true}),
                                ),
                            );
                        }
                    }
                });
>>>>>>> origin/feat/git-change-intelligence
            }
            11 => {
                ui.label("Commit planning and explicitly approved local Git transactions.");
                ui.horizontal_wrapped(|ui| {
                    ui.label("View");
                    if egui::ComboBox::from_id_salt("change_mode")
                        .selected_text(&self.change_mode)
                        .show_ui(ui, |ui| {
                            let mut changed = false;
                            for mode in ["summary", "details", "semantic", "pr", "release"] {
                                changed |= ui
                                    .selectable_value(&mut self.change_mode, mode.into(), mode)
                                    .changed();
                            }
                            changed
                        })
                        .inner
                        .unwrap_or(false)
                    {
                        self.change_offset = 0;
                        self.change_expected.clear();
                        self.clear_response();
                    }
                    ui.label("Base (optional)");
                    if ui.text_edit_singleline(&mut self.change_base).changed() {
                        self.change_offset = 0;
                        self.change_expected.clear();
                        self.clear_response();
                    }
                    ui.label("Head");
                    if ui.text_edit_singleline(&mut self.change_head).changed() {
                        self.change_offset = 0;
                        self.change_expected.clear();
                        self.clear_response();
                    }
                });
                ui.label("Optional repository-relative file (details)");
                if ui.text_edit_singleline(&mut self.entity).changed() {
                    self.change_offset = 0;
                    self.change_expected.clear();
                    self.clear_response();
                }
                ui.horizontal_wrapped(|ui| {
                    if ui.button("Refresh plan").clicked() {
                        self.change_offset = 0;
                        self.change_expected.clear();
                        self.refresh(ctx);
                    }
                    if ui
                        .add_enabled(
                            !self.repo.trim().is_empty(),
                            egui::Button::new("List repository worktrees"),
                        )
                        .clicked()
                    {
                        self.submit(
                            ctx,
                            "Git worktrees".into(),
                            request("worktrees", json!({"root": self.repo})),
                        );
                    }
                    let revision = self
                        .snapshot
                        .as_ref()
                        .and_then(|v| v["observed_change_set_id"].as_str())
                        .unwrap_or("")
                        .to_owned();
                    let next = self
                        .snapshot
                        .as_ref()
                        .and_then(|v| v["next_offset"].as_i64());
                    if ui
                        .add_enabled(
                            next.is_some() && !revision.is_empty(),
                            egui::Button::new("Next groups"),
                        )
                        .clicked()
                    {
                        if let Some(offset) = next {
                            self.change_offset = offset;
                            self.change_expected = revision;
                            self.refresh(ctx);
                        }
                    }
                });
                ui.small("For PR/release choose the explicit base. Semantic mode uses local advisory messages only. Refresh after any repository edit.");
                ui.separator();
                ui.collapsing("Stage and commit reviewed changes", |ui| {
                    ui.small("Local only. No push. Confirm the exact paths, revision and tree; a successful transaction is not proof of verification.");
                    ui.label("Select observed repository paths");
                    if self.change_path_catalog.is_empty() {
                        ui.small("Refresh Details to load paths and selectable hunks.");
                    }
                    let path_catalog = self.change_path_catalog.clone();
                    let mut selection_changed = false;
                    egui::ScrollArea::vertical().max_height(160.0).show(ui, |ui| {
                        for (path, status) in &path_catalog {
                            let mut selected = self.selected_change_paths.contains(path);
                            if ui.checkbox(&mut selected, format!("{status}  {path}")).changed() {
                                if selected {
                                    self.selected_change_paths.insert(path.clone());
                                } else {
                                    self.selected_change_paths.remove(path);
                                    self.change_stage_hunks.remove(path);
                                }
                                selection_changed = true;
                            }
                        }
                    });
                    let paths: Vec<String> = self.selected_change_paths.iter().cloned().collect();
                    let multiple_paths = paths.len() != 1;
                    if multiple_paths && paths.len() > 1 {
                        ui.small("Partial staging selects hunks from one path at a time.");
                    }
                    let unstaged_hunks = self.change_unstaged_hunk_catalog.clone();
                    for path in &paths {
                        if let Some(ids) = unstaged_hunks.get(path) {
                            ui.collapsing(format!("Unstaged hunks: {path}"), |ui| {
                                for (index, id) in ids.iter().enumerate() {
                                    let mut selected = self.change_stage_hunks.get(path)
                                        .is_some_and(|items| items.contains(id));
                                    if ui.add_enabled_ui(!multiple_paths, |ui| {
                                        ui.checkbox(&mut selected, format!("Hunk {} ({})", index + 1, &id[..8]))
                                    }).inner.changed() {
                                        let items = self.change_stage_hunks.entry(path.clone()).or_default();
                                        if selected { items.insert(id.clone()); } else { items.remove(id); }
                                        if items.is_empty() { self.change_stage_hunks.remove(path); }
                                        selection_changed = true;
                                    }
                                }
                            });
                        }
                    }
                    if selection_changed {
                        self.change_sequence_steps.clear();
                        self.change_preview_digest.clear();
                        self.change_tree.clear();
                    }
                    ui.horizontal_wrapped(|ui| {
                        ui.label("Observed change-set ID");
                        ui.monospace(if self.change_revision.is_empty() { "unknown" } else { &self.change_revision });
                    });
                    ui.horizontal_wrapped(|ui| {
                        ui.label("Approved tree ID");
                        ui.monospace(if self.change_tree.is_empty() { "unknown" } else { &self.change_tree });
                    });
                    if ui.checkbox(&mut self.change_mixed, "Explicitly leave remaining hunks unstaged").changed() {
                        self.change_preview_digest.clear();
                    }
                    let hunks = selected_stage_hunks(
                        &self.selected_change_paths,
                        &self.change_stage_hunks,
                    );
                    let ready = !paths.is_empty() && self.change_revision.len() == 64
                        && hunks.is_some();
                    let tree_ready = self.change_tree.len() == 40 || self.change_tree.len() == 64;
                    let payload = |action: &str, confirmed: bool| request("change_transaction", json!({
                        "action": action, "root": self.repo, "paths": paths, "hunk_ids": hunks.clone().unwrap_or_default(),
                        "expected_revision": self.change_revision, "expected_tree": self.change_tree,
                        "allow_mixed_staged": self.change_mixed, "confirmed": confirmed
                    }));
                    let preview = payload("stage-preview", false);
                    let stage = payload("stage-apply", true);
                    ui.horizontal_wrapped(|ui| {
                        if ui.add_enabled(ready, egui::Button::new("Preview staging")).clicked() {
                            self.submit(ctx, "Stage preview".into(), preview);
                        }
                        if ui.add_enabled(ready && tree_ready, egui::Button::new("Apply reviewed staging")).clicked() {
                            self.confirm("Apply reviewed staging", stage);
                        }
                    });
                    ui.small("After staging, refresh the plan and use the new observed revision and staged tree ID. Publish only through the verified sequence panel below.");
                });
                ui.collapsing("Review and assign observed atoms", |ui| {
                    ui.small("Local declarations only; not authenticated ownership or verification. Use the observed revision above.");
                    ui.label("Actor");
                    ui.text_edit_singleline(&mut self.change_annotation_actor);
                    ui.label("Optional task ID");
                    ui.text_edit_singleline(&mut self.change_annotation_task);
                    egui::ComboBox::from_id_salt("change_annotation_status")
                        .selected_text(&self.change_annotation_status)
                        .show_ui(ui, |ui| {
                            for status in ["assigned", "reviewed", "needs_review", "withdrawn"] {
                                ui.selectable_value(&mut self.change_annotation_status, status.into(), status);
                            }
                        });
                    let atom_options = self.snapshot.as_ref()
                        .map(annotation_atom_catalog).unwrap_or_default();
                    ui.small("Choose up to 64 atoms from the displayed observation.");
                    for (id, path, scope) in atom_options {
                        let mut selected = self.selected_annotation_atoms.contains(&id);
                        let enabled = selected || self.selected_annotation_atoms.len() < 64;
                        if ui.add_enabled_ui(enabled, |ui| {
                            ui.checkbox(&mut selected, format!("{path} [{scope}] ({})", &id[..8]))
                        }).inner.changed() {
                            if selected { self.selected_annotation_atoms.insert(id); }
                            else { self.selected_annotation_atoms.remove(&id); }
                        }
                    }
                    let record = review_annotation_record(
                        &self.selected_annotation_atoms,
                        &self.change_annotation_actor,
                        &self.change_annotation_task,
                        &self.change_annotation_status,
                    );
                    if ui.add_enabled(record.is_some() && self.change_revision.len() == 64, egui::Button::new("Record declaration")).clicked() {
                        if let Some(record) = record {
                            self.confirm("Record local review declaration", request("change_transaction", json!({
                                "action": "annotate", "root": self.repo, "expected_revision": self.change_revision,
                                "record": record, "confirmed": true
                            })));
                        }
                    }
                });
                ui.collapsing("Ordered staged commit sequence", |ui| {
                    ui.small("Use the exact staged paths, revision and tree above. Preview first. Inspect receipt status or explicitly run configured git_commit policy checks. For other local checks use hubctl sequence-verify. Checks run as your OS user, not in a security sandbox.");
                    if ui.button("Suggest sequence from staged changes").clicked() {
                        self.submit(ctx, "Sequence suggestion".into(), request("change_transaction", json!({
                            "action": "sequence-suggest", "root": self.repo
                        })));
                    }
                    if ui.button("Load displayed suggestion").clicked() {
                        if let Some(value) = self.snapshot.as_ref() {
                            if let (Some(sequence), Some(paths), Some(revision), Some(tree)) = (
                                value["sequence"].as_array(), value["selected_paths"].as_array(),
                                value["observed_change_set_id"].as_str(), value["tree_oid"].as_str()
                            ) {
                                self.change_sequence_steps = sequence_steps(&Value::Array(sequence.clone()));
                                self.selected_change_paths = paths.iter().filter_map(Value::as_str).map(str::to_owned).collect();
                                self.change_revision = revision.into();
                                self.change_tree = tree.into();
                                self.change_preview_digest.clear();
                            }
                        }
                    }
                    let mut sequence_changed = false;
                    if ui.button("Add commit step").clicked() {
                        self.change_sequence_steps.push(CommitStepUi {
                            paths: Vec::new(), hunks: BTreeMap::new(),
                            message: "chore: reviewed changes".into(),
                        });
                        sequence_changed = true;
                    }
                    ui.small("Select whole staged paths or assign each observed staged hunk to one step. Load Details to enable hunk selection.");
                    if let Some(rows) = self.snapshot.as_ref().and_then(|value| value["atom_accounting"].as_array()) {
                        ui.collapsing("Change atom accounting", |ui| {
                            for row in rows {
                                let path = row["path"].as_str().unwrap_or("unknown path");
                                let scope = row["scope"].as_str().unwrap_or("unknown scope");
                                let disposition = row["disposition"].as_str().unwrap_or("unknown");
                                ui.label(format!("{path} · {scope} · {disposition}"));
                                if let Some(atom_id) = row["atom_id"].as_str() {
                                    ui.monospace(atom_id);
                                }
                                if let Some(reason) = row["reason"].as_str() {
                                    ui.small(format!("Reason: {reason}"));
                                }
                                if let Some(steps) = row["step_numbers"].as_array() {
                                    let numbers = steps.iter().filter_map(Value::as_u64)
                                        .map(|number| number.to_string()).collect::<Vec<_>>().join(", ");
                                    ui.small(format!("Commit steps: {numbers}"));
                                }
                                if let Some(hunks) = row["hunk_ids"].as_array() {
                                    for hunk in hunks.iter().filter_map(Value::as_str) {
                                        ui.monospace(hunk);
                                    }
                                }
                            }
                        });
                    }
                    let selected_paths: Vec<String> = self.selected_change_paths.iter().cloned().collect();
                    let mut remove_step = None;
                    let mut move_step = None;
                    for step_index in 0..self.change_sequence_steps.len() {
                        ui.group(|ui| {
                            ui.horizontal(|ui| {
                                ui.strong(format!("Commit {}", step_index + 1));
                                if ui.add_enabled(step_index > 0, egui::Button::new("Move up")).clicked() {
                                    move_step = Some((step_index, step_index - 1));
                                }
                                if ui.add_enabled(step_index + 1 < self.change_sequence_steps.len(),
                                    egui::Button::new("Move down")).clicked() {
                                    move_step = Some((step_index, step_index + 1));
                                }
                                if ui.button("Remove").clicked() {
                                    remove_step = Some(step_index);
                                }
                            });
                            let mut message = self.change_sequence_steps[step_index].message.clone();
                            if ui.text_edit_singleline(&mut message).changed() {
                                self.change_sequence_steps[step_index].message = message;
                                sequence_changed = true;
                            }
                            for path in &selected_paths {
                                let mut whole = self.change_sequence_steps[step_index].paths.contains(path);
                                let whole_here = whole;
                                let assigned_elsewhere = self.change_sequence_steps.iter().enumerate().any(|(owner, step)| {
                                    owner != step_index && (step.paths.contains(path) || step.hunks.contains_key(path))
                                });
                                let response = ui.add_enabled_ui(!assigned_elsewhere || whole_here, |ui| {
                                    ui.checkbox(&mut whole, format!("Whole file: {path}"))
                                });
                                if response.inner.changed() {
                                    if whole {
                                        for step in &mut self.change_sequence_steps {
                                            step.paths.retain(|item| item != path);
                                            step.hunks.remove(path);
                                        }
                                        self.change_sequence_steps[step_index].paths.push(path.clone());
                                    } else {
                                        self.change_sequence_steps[step_index].paths.retain(|item| item != path);
                                    }
                                    sequence_changed = true;
                                }
                                if let Some(ids) = self.change_staged_hunk_catalog.get(path).cloned() {
                                    for (hunk_index, hunk_id) in ids.iter().enumerate() {
                                        let assigned_elsewhere = self.change_sequence_steps.iter().enumerate().any(|(owner, step)| {
                                            owner != step_index && (step.paths.contains(path)
                                                || step.hunks.get(path).is_some_and(|items| items.contains(hunk_id)))
                                        });
                                        let whole_here = self.change_sequence_steps[step_index].paths.contains(path);
                                        let mut selected = self.change_sequence_steps[step_index].hunks.get(path)
                                            .is_some_and(|items| items.contains(hunk_id));
                                        let response = ui.add_enabled_ui(!assigned_elsewhere && !whole_here, |ui| {
                                            ui.checkbox(&mut selected, format!("Hunk {} ({})", hunk_index + 1, &hunk_id[..8]))
                                        });
                                        if response.inner.changed() {
                                            if selected {
                                                for step in &mut self.change_sequence_steps {
                                                    step.paths.retain(|item| item != path);
                                                }
                                                self.change_sequence_steps[step_index].hunks
                                                    .entry(path.clone()).or_default().push(hunk_id.clone());
                                            } else if let Some(items) = self.change_sequence_steps[step_index].hunks.get_mut(path) {
                                                items.retain(|item| item != hunk_id);
                                                if items.is_empty() {
                                                    self.change_sequence_steps[step_index].hunks.remove(path);
                                                }
                                            }
                                            sequence_changed = true;
                                        }
                                    }
                                }
                            }
                        });
                    }
                    if let Some(index) = remove_step {
                        self.change_sequence_steps.remove(index);
                        sequence_changed = true;
                    } else if let Some((from, to)) = move_step {
                        self.change_sequence_steps.swap(from, to);
                        sequence_changed = true;
                    }
                    if sequence_changed {
                        self.change_preview_digest.clear();
                    }
                    ui.horizontal_wrapped(|ui| {
                        ui.label("Reviewed preview digest");
                        ui.monospace(if self.change_preview_digest.is_empty() { "not previewed" } else { &self.change_preview_digest });
                    });
                    if ui.button("Resolve configured verification policy").clicked() {
                        self.submit(ctx, "Project verification policy".into(), request("change_transaction", json!({
                            "action": "verification-policy", "root": self.repo
                        })));
                    }
                    if ui.button("Load displayed policy manifest template").clicked() {
                        if let Some(value) = self.snapshot.as_ref().and_then(|v| v.get("verification_manifest")) {
                            self.change_verification_commands = verification_commands(value);
                            self.change_verification_environment = value["environment_id"].as_str().unwrap_or("").into();
                            self.change_preview_digest.clear();
                        }
                    }
                    ui.small("Supply the actual environment capsule SHA-256; the template never generates or certifies it.");
                    ui.label("Environment capsule SHA-256");
                    if ui.text_edit_singleline(&mut self.change_verification_environment).changed() {
                        self.change_preview_digest.clear();
                    }
                    let mut manifest_changed = false;
                    if ui.add_enabled(self.change_verification_commands.len() < 4,
                        egui::Button::new("Add verification command")).clicked() {
                        self.change_verification_commands.push(vec![String::new()]);
                        manifest_changed = true;
                    }
                    let mut remove_command = None;
                    for command_index in 0..self.change_verification_commands.len() {
                        ui.group(|ui| {
                            ui.horizontal(|ui| {
                                ui.strong(format!("Command {}", command_index + 1));
                                if ui.button("Remove command").clicked() {
                                    remove_command = Some(command_index);
                                }
                            });
                            for argument_index in 0..self.change_verification_commands[command_index].len() {
                                let mut argument = self.change_verification_commands[command_index][argument_index].clone();
                                ui.horizontal(|ui| {
                                    ui.label(if argument_index == 0 { "Executable" } else { "Argument" });
                                    if ui.text_edit_singleline(&mut argument).changed() {
                                        self.change_verification_commands[command_index][argument_index] = argument;
                                        manifest_changed = true;
                                    }
                                    if argument_index > 0 && ui.button("Remove").clicked() {
                                        self.change_verification_commands[command_index].remove(argument_index);
                                        manifest_changed = true;
                                    }
                                });
                            }
                            if ui.add_enabled(self.change_verification_commands[command_index].len() < 32,
                                egui::Button::new("Add argument")).clicked() {
                                self.change_verification_commands[command_index].push(String::new());
                                manifest_changed = true;
                            }
                        });
                    }
                    if let Some(index) = remove_command {
                        self.change_verification_commands.remove(index);
                        manifest_changed = true;
                    }
                    if manifest_changed {
                        self.change_preview_digest.clear();
                    }
                    let sequence = json!(self.change_sequence_steps.iter().map(|step| json!({
                        "paths": step.paths, "hunks": step.hunks, "message": step.message
                    })).collect::<Vec<_>>());
                    let manifest = build_verification_manifest(
                        &self.change_verification_environment,
                        &self.change_verification_commands,
                    );
                    let paths: Vec<String> = self.selected_change_paths.iter().cloned().collect();
                    let sequence_ready = !self.change_sequence_steps.is_empty()
                        && self.change_sequence_steps.iter().all(|step| {
                            (!step.paths.is_empty() || !step.hunks.is_empty()) && !step.message.trim().is_empty()
                        });
                    let ready = !paths.is_empty() && self.change_revision.len() == 64
                        && (self.change_tree.len() == 40 || self.change_tree.len() == 64) && sequence_ready;
                    let common = json!({
                        "root": self.repo, "paths": paths, "expected_revision": self.change_revision,
                        "expected_tree": self.change_tree, "sequence": sequence,
                        "allow_mixed_staged": self.change_mixed
                    });
                    if ui.add_enabled(ready, egui::Button::new("Preview ordered commits")).clicked() {
                        let mut args = common.clone();
                        args["action"] = json!("sequence-preview");
                        self.submit(ctx, "Sequence preview".into(), request("change_transaction", args));
                    }
                    let verified_input = ready && manifest.is_some() && self.change_preview_digest.len() == 64;
                    if ui.add_enabled(verified_input, egui::Button::new("Inspect exact-tree receipt status")).clicked() {
                        let mut args = common.clone();
                        args["action"] = json!("sequence-status");
                        args["verification_manifest"] = json!(manifest.clone());
                        args["preview_digest"] = json!(self.change_preview_digest);
                        self.submit(ctx, "Verification receipt status".into(), request("change_transaction", args));
                    }
                    if ui.add_enabled(verified_input, egui::Button::new("Run configured project checks")).clicked() {
                        let mut args = common.clone();
                        args["action"] = json!("sequence-verify-policy");
                        args["verification_manifest"] = json!(manifest.clone());
                        args["preview_digest"] = json!(self.change_preview_digest);
                        args["confirmed"] = json!(true);
                        self.confirm("Run reviewed project policy commands as local user (not sandboxed)", request("change_transaction", args));
                    }
                    if ui.add_enabled(verified_input,
                        egui::Button::new("Publish verified sequence (no push)")).clicked() {
                        let mut args = common;
                        args["action"] = json!("sequence-apply");
                        args["verification_manifest"] = json!(manifest);
                        args["preview_digest"] = json!(self.change_preview_digest);
                        args["confirmed"] = json!(true);
                        self.confirm("Publish exact verified commit sequence (no push)", request("change_transaction", args));
                    }
                });
                ui.collapsing("Commit recovery", |ui| {
                    if ui.button("List recent local operations").clicked() {
                        self.submit(ctx, "Commit operations".into(), request("change_transaction",
                            json!({"action":"commit-list", "root": self.repo})));
                    }
                    ui.label("Operation ID");
                    ui.text_edit_singleline(&mut self.change_operation);
                    if ui.button("Inspect operation (no retry)").clicked() {
                        self.submit(ctx, "Commit inspection".into(), request("change_transaction",
                            json!({"action":"commit-inspect", "root": self.repo, "operation_id": self.change_operation})));
                    }
                    let reconcile_ready = self.snapshot.as_ref().is_some_and(|value| {
                        value["operation_id"].as_str() == Some(self.change_operation.as_str())
                            && value["state"] == "prepared"
                            && value["recovery_status"] == "candidate_is_branch_tip"
                    });
                    if ui.add_enabled(reconcile_ready, egui::Button::new("Reconcile published operation")).clicked() {
                        self.confirm("Mark the already-published candidate as complete (no Git retry)", request("change_transaction",
                            json!({"action":"commit-reconcile", "root": self.repo,
                                "operation_id": self.change_operation, "confirmed": true})));
                    }
                    ui.small("Reconciliation changes only the local journal, and only when inspection shows that exact candidate is already the branch tip.");
                });
            }
            _ => {}
        }
        args
    }
<<<<<<< HEAD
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
=======
    fn worktrees(&mut self, ui: &mut egui::Ui) {
        ui.label("Worktree path (release); repository root above");
        ui.text_edit_singleline(&mut self.entity);
        ui.horizontal(|ui| {
            for (title, op) in [
                ("Prune stale worktrees", "worktree_prune"),
                ("Release worktree", "worktree_release"),
            ] {
                if ui.button(title).clicked() {
                    self.confirm(
                        title,
                        request(
                            op,
                            json!({"root": self.repo, "id": self.entity, "confirmed": true}),
                        ),
                    );
                }
            }
        });
    }
}
impl eframe::App for Desktop {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.receive(ctx);
        // Only wake for health checks while focused, never continuously repaint an idle window.
        let focused = ctx.input(|i| i.focused);
        if self.auto_live
            && self.current() == "Agent event stream"
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
        {
            if self.last_live.elapsed() >= Duration::from_secs(1) {
                self.submit(ctx, "Agent event stream".into(), request("event_stream",
                    json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
            } else {
                ctx.request_repaint_after(
                    Duration::from_secs(1).saturating_sub(self.last_live.elapsed()),
                );
            }
        }
        if self.auto_probe
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
        {
            if self.last_probe.elapsed() >= Duration::from_secs(30) {
                self.last_probe = Instant::now();
                self.submit(ctx, "Check service".into(), request("probe", json!({})));
            } else {
                ctx.request_repaint_after(
                    Duration::from_secs(30).saturating_sub(self.last_probe.elapsed()),
                );
            }
        }
        if self.busy.is_some() && ctx.input(|i| i.viewport().close_requested()) {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            self.status = "An operation is in progress. Finish it before closing.".into();
        }
        egui::TopBottomPanel::top("toolbar").show(ctx, |ui| {
            ui.horizontal_wrapped(|ui| {
                ui.heading("Local AI Hub");
                ui.separator();
                ui.label(match self.service {
                    Some(true) => "Service online",
                    Some(false) => "Service unreachable — Start Hub",
                    None => "Service status unknown",
                });
                ui.add_enabled_ui(self.busy.is_none() && self.pending.is_none(), |ui| {
                    for (title, action) in [
                        ("Start Hub", "start"),
                        ("Stop", "stop"),
                        ("Restart", "restart"),
                    ] {
                        if ui.button(title).clicked() {
                            self.lifecycle(ctx, action);
                        }
                    }
                    if ui.button("Check status").clicked() {
                        self.submit(ctx, "Check service".into(), request("probe", json!({})));
                    }
                    egui::ComboBox::from_id_salt("mode")
                        .selected_text(&self.mode)
                        .show_ui(ui, |ui| {
                            for mode in ["active", "gaming", "maintenance", "preprocessing"] {
                                ui.selectable_value(&mut self.mode, mode.to_owned(), mode);
                            }
                        });
                    if ui.button("Apply mode").clicked() {
                        self.confirm(
                            "Change activity mode",
                            request("mode", json!({"mode": self.mode})),
                        );
                    }
                    if ui.button("Installation").clicked() {
                        self.installation_open = true;
                    }
                });
            });
            ui.horizontal_wrapped(|ui| {
                ui.checkbox(
                    &mut self.auto_probe,
                    "Check status automatically while focused",
                );
                if self.current() == "Agent event stream" {
                    ui.checkbox(&mut self.auto_live, "Follow live SSE while focused");
                }
                ui.label("Repository root");
                if ui
                    .add_enabled(
                        self.busy.is_none(),
                        egui::TextEdit::singleline(&mut self.repo).desired_width(400.0),
                    )
                    .changed()
                {
                    self.clear_response();
                    self.entity.clear();
                    self.revision.clear();
                    self.task_offset = 0;
                    self.change_offset = 0;
                    self.change_expected.clear();
                    self.event_cursor = 0;
                    self.update_version.clear();
                    self.update_revision.clear();
                }
            });
        });
        egui::TopBottomPanel::bottom("status").show(ctx, |ui| {
            if let Some(label) = &self.busy {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(format!("{label} — running"));
                    if let Some(cancel) = &self.busy_cancel {
                        if cancel.load(Ordering::Acquire) {
                            ui.label("Cancelling read-only observation…");
                        } else if ui.button("Cancel read-only observation").clicked() {
                            cancel.store(true, Ordering::Release);
                        }
                    }
                });
            } else {
                ui.label(&self.status);
            }
        });
        egui::SidePanel::left("navigation")
            .resizable(false)
            .default_width(170.0)
            .show(ctx, |ui| {
                ui.add_enabled_ui(self.busy.is_none() && self.pending.is_none(), |ui| {
                    for (index, (name, _)) in PAGES.iter().enumerate() {
                        if ui.selectable_label(self.page == index, *name).clicked()
                            && self.page != index
                        {
                            self.page = index;
                            self.view = 0;
                            self.clear_response();
                            self.entity.clear();
                            self.revision.clear();
                            self.change_offset = 0;
                            self.change_expected.clear();
                            self.filter.clear();
                        }
                    }
                });
            });
        egui::CentralPanel::default().show(ctx, |ui| {
            ui.heading(PAGES[self.page].0);
            ui.add_enabled_ui(self.busy.is_none() && self.pending.is_none(), |ui| {
                ui.horizontal_wrapped(|ui| {
                    for (index, view) in PAGES[self.page].1.iter().enumerate() {
                        if ui.selectable_label(self.view == index, *view).clicked() && self.view != index {
                            self.view = index; self.clear_response(); self.entity.clear(); self.revision.clear();
                        }
                    }
                    if ui.button("Load / refresh").clicked() { self.refresh(ctx); }
                });
                self.operations(ui, ctx);
            });
            ui.separator();
            ui.horizontal(|ui| {
                ui.label("Search response");
                if ui.text_edit_singleline(&mut self.filter).changed() { self.refilter(); }
                ui.label(format!("{} fields", self.visible.len()));
                ui.checkbox(&mut self.raw_view, "Raw fields");
            });
            if self.snapshot_view == "Git worktrees" && !self.raw_view {
                let paths = self.snapshot.as_ref().map(worktree_paths).unwrap_or_default();
                if !paths.is_empty() {
                    ui.heading("Select repository worktree");
                    for path in paths {
                        let selected = path == self.repo;
                        if ui.add_enabled(!selected && self.busy.is_none() && self.pending.is_none(),
                            egui::Button::new(path.clone()).selected(selected)).clicked() {
                            self.repo = path;
                            self.clear_response();
                            self.entity.clear();
                            self.revision.clear();
                            self.change_offset = 0;
                            self.change_expected.clear();
                            self.status = "Repository worktree selected; refreshing its Git changes.".into();
                            self.refresh(ctx);
                        }
                    }
                }
            }
            if self.rows.is_empty() { ui.label("Load this view to inspect data. No hidden screen is polled."); }
            if self.snapshot_view == "Trace detail" && !self.raw_view {
                if let Some(projection) = self.snapshot.as_ref().and_then(trace::trace) {
                    ui.heading("Retained trace");
                    ui.label(format!("{} · {}", records::display(&projection.session["action"]),
                        records::display(&projection.session["state"])));
                    egui::ScrollArea::vertical().id_salt("trace_primary").show(ui, |ui| {
                        for (label, value) in [("Input", projection.input), ("Output", projection.output)] {
                            ui.heading(format!("{label} — {}", trace::capture_state(value, "")));
                            if let Some(value) = value {
                                let safe = trace::sanitize(value);
                                let content = if let Some(text) = safe.as_str() { text.to_owned() }
                                    else { serde_json::to_string_pretty(&safe).unwrap_or_default() };
                                ui.label(content);
                            }
                        }
                        ui.collapsing(format!("Events ({})", projection.events.len()), |ui| {
                            for event in projection.events.iter().take(100) {
                                let title = format!("{} · {}", records::display(&event["seq"]), records::display(&event["event_type"]));
                                ui.collapsing(title, |ui| { ui.label(serde_json::to_string_pretty(&trace::sanitize(event)).unwrap_or_default()); });
                            }
                        });
                        ui.collapsing("Technical session details (redacted)", |ui| {
                            ui.label(serde_json::to_string_pretty(&trace::sanitize(projection.session)).unwrap_or_default());
                        });
                        ui.checkbox(&mut self.reveal_trace, "Show complete stored response as recorded (may contain sensitive material)");
                        if self.reveal_trace {
                            let raw = serde_json::to_string_pretty(self.snapshot.as_ref().unwrap()).unwrap_or_default();
                            if ui.button("Copy complete stored response").clicked() { ui.ctx().copy_text(raw.clone()); }
                            ui.label(raw);
                        }
                    });
>>>>>>> origin/feat/git-change-intelligence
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
<<<<<<< HEAD
            "Trace index" => request(
                "trace_page",
                json!({"offset": self.trace_offset, "kind": self.trace_kind, "state": self.trace_state, "action": self.trace_action, "request_id": self.trace_request_id, "min_duration_ms": self.trace_min_ms, "query": self.trace_query}),
            ),
            "Tasks" | "Run history" => request(
                "task_page",
                json!({"root": self.repo, "offset": self.task_offset, "limit": self.task_limit, "status": self.task_status, "query": self.task_query}),
            ),
            "Agent event stream" => request(
                "event_page",
                json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor}),
            ),
            "Activity" => self.current_read_request(),
            "Search workspaces" => {
                workspace_page_request(self.current_read_request(), self.workspace_page_offset)
=======
            if !self.raw_view && self.snapshot_view == self.current() {
                if let Some(snapshot) = &self.snapshot {
                    if self.current() == "Work Center" {
                        let target = egui::ScrollArea::vertical().id_salt("execution_status")
                            .show(ui, |ui| execution::render(ui, snapshot)).inner;
                        if let Some(target) = target {
                            if target.critic_review_requested {
                                self.submit(ctx, "Work Center".into(), request(
                                    "execution_critic_review",
                                    json!({"root": self.repo, "id": self.entity}),
                                ));
                            } else {
                                if let Some(offset) = target.obligation_offset {
                                    self.work_center_offset = offset;
                                }
                                if let Some(offset) = target.receipt_history_offset {
                                    self.work_center_receipt_offset = offset;
                                }
                                self.submit(ctx, "Work Center".into(),
                                    view_request("Work Center", &self.repo, &self.entity,
                                        self.work_center_offset, self.work_center_receipt_offset));
                            }
                        }
                        return;
                    }
                    if self.current() == "Plan execution" {
                        egui::ScrollArea::vertical().id_salt("execution_plan").show(ui, |ui| execution::render_plan(ui, snapshot));
                        return;
                    }
                    summary::render(ui, self.current(), snapshot);
                    if self.current() == "Plan board" {
                        if let Some(columns) = records::board_columns(snapshot) {
                            if let Some((total, declared, verified)) = records::progress(snapshot) {
                                ui.label(format!("{verified} verified complete / {total} tasks · {declared} declared done"));
                                if total > 0 { ui.add(egui::ProgressBar::new(verified as f32 / total as f32).show_percentage()); }
                            }
                            let mut selected = None;
                            let needle = self.filter.to_lowercase();
                            egui::ScrollArea::both().id_salt("kanban").show(ui, |ui| {
                                ui.horizontal_top(|ui| {
                                    for (state, cards) in columns {
                                        ui.vertical(|ui| {
                                            ui.set_min_width(175.0);
                                            ui.heading(format!("{state} ({})", cards.len()));
                                            for card in cards.iter().take(500) {
                                                if !needle.is_empty() && !card.to_string().to_lowercase().contains(&needle) { continue; }
                                                let title = records::display(&card["title"]);
                                                if ui.button(title.chars().take(80).collect::<String>()).clicked() { selected = Some(card.clone()); }
                                                ui.small(records::display(&card["task_id"]));
                                                if state == "done" && card["verified"].as_bool() != Some(true) {
                                                    ui.small("Declared, not verified");
                                                }
                                            }
                                            if cards.len() > 500 { ui.small("Display capped at 500 cards"); }
                                        });
                                        ui.separator();
                                    }
                                });
                            });
                            if let Some(card) = selected {
                                if let Some(id) = card["task_id"].as_str() { self.plan_task = id.to_owned(); }
                                if let Some(revision) = card["plan_file_revision"].as_str() { self.revision = revision.to_owned(); }
                                if let Some(revision) = card["plan_file_revision"].as_str() { self.steering_plan_revision = revision.to_owned(); }
                                if let Some(id) = card["plan_id"].as_str() { self.entity = id.to_owned(); }
                                if let Some(title) = card["title"].as_str() { self.plan_title = title.to_owned(); }
                                self.record_detail = Some(card);
                            }
                            return;
                        }
                    }
                    if self.current() == "Search workspaces" { ui.label("Read-only inventory. Unknown status is not proof of a missing index. No automatic removal."); }
                    if self.current() == "Endpoint analytics" { ui.label("Endpoint and MCP calls do not prove model execution. Select an explicit repository to scope counts."); }
                    if let Some(table) = records::records(self.current(), snapshot) {
                        let needle = self.filter.to_lowercase();
                        let filtered: Vec<&Value> = table.values.into_iter().filter(|item|
                            needle.is_empty() || item.to_string().to_lowercase().contains(&needle)).collect();
                        ui.label(format!("{} matching records (bounded response)", filtered.len()));
                        let mut selected = None;
                        egui::ScrollArea::horizontal().id_salt("records").show(ui, |ui| {
                            ui.horizontal(|ui| {
                                for column in table.columns {
                                    ui.add_sized([155.0, 24.0], egui::Label::new(*column));
                                }
                            });
                            let height = ui.text_style_height(&egui::TextStyle::Body) + 10.0;
                            egui::ScrollArea::vertical().id_salt("records_rows").show_rows(ui, height, filtered.len(), |ui, range| {
                                for index in range {
                                    let item = filtered[index];
                                    ui.horizontal(|ui| {
                                        for (col, field) in table.columns.iter().enumerate() {
                                            let value = if self.current() == "Trace index" { records::display(&trace::sanitize(&item[*field])) } else { records::display(&item[*field]) };
                                            let display: String = value.chars().take(32).collect();
                                            if col == 0 {
                                                if ui.add_sized([155.0, height], egui::Button::new(display)).clicked() { selected = Some(item.clone()); }
                                            } else {
                                                ui.add_sized([155.0, height], egui::Label::new(display));
                                            }
                                        }
                                    });
                                }
                            });
                        });
                        if let Some(item) = selected {
                            if let Some(id) = item["trace_id"].as_str().or_else(|| item["task_id"].as_str()).or_else(|| item["job_id"].as_str()).or_else(|| item["work_id"].as_str()).or_else(|| item["id"].as_str()) { self.entity = id.to_owned(); }
                            if self.current() == "Plans" {
                                if let Some(revision) = item["file_revision"].as_str() { self.revision = revision.to_owned(); }
                                if let Some(title) = item["title"].as_str() { self.plan_title = title.to_owned(); }
                            }
                            self.record_detail = Some(if self.current() == "Trace index" { trace::sanitize(&item) } else { item });
                        }
                        return;
                    }
                }
>>>>>>> origin/feat/verified-execution-engine
            }
            "Vision review" => {
                self.status = "Choose an image and enter a prompt first.".into();
                return;
            }
            _ => self.current_read_request(),
        };
        self.submit(ctx, view.into(), data);
    }
}

#[cfg(test)]
mod workspace_paging_tests {
    use super::workspace_page_request;
    use crate::contracts::view_request;

    #[test]
    fn desktop_workspace_read_requests_a_bounded_stable_page() {
        let request = workspace_page_request(view_request("Search workspaces", "", ""), 200);

        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["view"], "Search workspaces");
        assert_eq!(request["args"]["limit"], 100);
        assert_eq!(request["args"]["offset"], 200);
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
<<<<<<< HEAD
                let mut minimize = false;
                input.events.retain(|event| {
                    let consumed = matches!(event, egui::Event::Key {
                        key: egui::Key::M, pressed: true, modifiers, ..
                    } if modifiers.matches_exact(egui::Modifiers::MAC_CMD));
                    minimize |= consumed;
                    !consumed
=======
            });
        });
        if let Some(record) = &self.record_detail {
            let mut open = true;
            egui::Window::new("Record detail")
                .open(&mut open)
                .show(ctx, |ui| {
                    let text = serde_json::to_string_pretty(record).unwrap_or_default();
                    if ui.button("Copy record").clicked() {
                        ui.ctx().copy_text(text.clone());
                    }
                    egui::ScrollArea::both().max_height(500.0).show(ui, |ui| {
                        ui.label(text);
                    });
                });
            if !open {
                self.record_detail = None;
            }
        }
        if let Some(index) = self.detail {
            let mut open = true;
            if let Some(row) = self.rows.get(index) {
                egui::Window::new("Field detail")
                    .open(&mut open)
                    .resizable(true)
                    .show(ctx, |ui| {
                        ui.label(&row.path);
                        if ui.button("Copy value").clicked() {
                            ui.ctx().copy_text(row.value.clone());
                        }
                        egui::ScrollArea::both().show(ui, |ui| {
                            ui.label(&row.value);
                        });
                    });
            }
            if !open {
                self.detail = None;
            }
        }
        if self.pending.is_some() {
            let mut decision = None;
            egui::Window::new("Confirm operation").collapsible(false).resizable(true).default_width(560.0).show(ctx, |ui| {
                ui.label(&self.pending.as_ref().unwrap().label);
                ui.label("This operation may change Hub state. Verify the selected repository and target.");
                let args = &self.pending.as_ref().unwrap().payload["args"];
                for key in ["root", "id", "task_id", "action", "file", "revision", "version", "key", "status", "scope", "kind", "expected_revision", "expected_tree", "preview_digest"] {
                    if let Some(value) = args[key].as_str() { ui.label(format!("{key}: {value}")); }
                }
                if self.pending.as_ref().unwrap().payload["op"].as_str() == Some("change_transaction") {
                    ui.separator();
                    ui.label("Exact reviewed operation (including paths, messages and selected hunks):");
                    egui::ScrollArea::vertical().max_height(320.0).show(ui, |ui| {
                        for key in ["paths", "hunk_ids", "message", "sequence", "record", "allow_mixed_staged", "verification_manifest"] {
                            if let Some(value) = args.get(key) {
                                ui.label(key);
                                let display = serde_json::to_string_pretty(value).unwrap_or_default();
                                ui.monospace(display);
                            }
                        }
                    });
                }
                ui.horizontal(|ui| {
                    if ui.button("Cancel").clicked() { decision = Some(false); }
                    if ui.button("Confirm").clicked() { decision = Some(true); }
>>>>>>> origin/feat/git-change-intelligence
                });
                minimize
            });
<<<<<<< HEAD
            if minimize {
                ui.ctx()
                    .send_viewport_cmd(egui::ViewportCommand::Minimized(true));
            }
        }),
    );
}

fn native_options() -> eframe::NativeOptions {
    eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1200.0, 760.0])
            .with_min_inner_size([800.0, 500.0]),
        renderer: eframe::Renderer::Glow,
        ..Default::default()
=======
            if let Some(accepted) = decision {
                if let Some(pending) = self.pending.take() {
                    if accepted {
                        invalidate_commit_preview_for_operation(
                            &mut self.change_preview_digest,
                            &pending.label,
                        );
                        self.submit(ctx, pending.label, pending.payload);
                    }
                }
            }
        }
        if self.installation_open {
            let mut open = true;
            let mut apply = false;
            egui::Window::new("Hub installation").open(&mut open).show(ctx, |ui| {
                ui.label("Trusted Hub checkout (contains tools/hubctl.py)");
                ui.text_edit_singleline(&mut self.root_input);
                ui.label("Python interpreter used by that Hub installation");
                ui.text_edit_singleline(&mut self.python_input);
                ui.label("Config path (optional)");
                ui.text_edit_singleline(&mut self.config_input);
                ui.label("Only select installations and interpreters you trust. No credentials are saved by this GUI.");
                if ui.button("Apply for this session").clicked() { apply = true; }
            });
            if apply {
                self.install = Install {
                    root: PathBuf::from(&self.root_input),
                    python: PathBuf::from(&self.python_input),
                    config: (!self.config_input.trim().is_empty())
                        .then(|| PathBuf::from(&self.config_input)),
                };
                self.service = None;
                self.clear_response();
                self.entity.clear();
                self.revision.clear();
                self.last_probe = Instant::now() - Duration::from_secs(30);
                open = false;
            }
            self.installation_open = open;
        }
>>>>>>> origin/feat/git-change-intelligence
    }
}

fn main() -> eframe::Result<()> {
<<<<<<< HEAD
    let options = native_options();
    eframe::run_native(
        "Local AI Hub",
        options,
        Box::new(|cc| Ok(Box::new(Desktop::from_creation_context(cc)))),
=======
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1200.0, 760.0])
            .with_min_inner_size([800.0, 500.0]),
        renderer: eframe::Renderer::Glow,
        ..Default::default()
    };
    eframe::run_native(
        "Local AI Hub",
        options,
        Box::new(|_cc| Ok(Box::new(Desktop::new()))),
>>>>>>> origin/feat/git-change-intelligence
    )
}

#[cfg(test)]
mod request_history_tests;
#[cfg(test)]
mod tests;
#[cfg(test)]
mod bounded_adapter_tests {
    use super::*;

    #[test]
<<<<<<< HEAD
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
=======
    fn scoped_views_are_named_operations() {
<<<<<<< HEAD
        assert_eq!(
            view_request("Plan board", "/repo", "plan_1"),
            json!({"op":"plan_board","args":{"view":"Plan board","root":"/repo","id":"plan_1"}})
>>>>>>> origin/feat/git-change-intelligence
        );
=======
        assert_eq!(view_request("Work Center", "/repo", "task_1", 24, 12),
            json!({"op":"execution_status","args":{"view":"Work Center","root":"/repo","id":"task_1","obligation_offset":24,"obligation_limit":12,"receipt_history_offset":12,"receipt_history_limit":12}}));
        assert_eq!(view_request("Plan execution", "/repo", "plan_1", 64, 0),
            json!({"op":"execution_plan","args":{"view":"Plan execution","root":"/repo","id":"plan_1","task_offset":64,"task_limit":64}}));
        assert_eq!(view_request("Plan board", "/repo", "plan_1", 64, 0),
            json!({"op":"plan_board","args":{"view":"Plan board","root":"/repo","id":"plan_1"}}));
>>>>>>> origin/feat/verified-execution-engine
    }

    // The test executable acts as a deliberately nonresponsive child; no
    // shell, Python dependency, or platform-specific sleep executable.
    #[test]
<<<<<<< HEAD
    fn adapter_fixture_child() {
        if std::env::var_os("LAH_TEST_HUNG_ADAPTER").is_some() {
            thread::sleep(Duration::from_secs(10));
        }
=======
    fn work_center_history_opens_the_task_event_stream() {
        assert_eq!(task_event_stream(" task_1 "), "task:task_1");
        let (page, view) = view_location("Agent event stream").expect("event stream view exists");
        assert_eq!(PAGES[page].1[view], "Agent event stream");
    }
    #[test]
    fn telemetry_report_requests_the_selected_window() {
        assert_eq!(telemetry_report_request(7), request("telemetry_report", json!({"days":7})));
    }
    #[test]
    fn work_center_task_actions_use_the_confirmed_scoped_bridge_request() {
        assert_eq!(work_center_task_action("/repo", "task_1", "complete", "verified"),
            request("task", json!({"root":"/repo", "id":"task_1", "action":"complete",
                "reason":"verified", "confirmed":true})));
    }
    #[test]
    fn work_center_graph_revision_uses_the_displayed_compare_and_swap_revision() {
        assert_eq!(work_center_graph_revision("/repo", "task_1", 4, "scope changed", "{\"add_criteria\":[]}"),
            request("execution_graph_revise", json!({"root":"/repo", "id":"task_1",
                "expected_revision":4, "reason":"scope changed", "patch":"{\"add_criteria\":[]}", "confirmed":true})));
    }
    #[test]
    fn work_center_plan_steering_forwards_the_spec_and_both_cas_revisions() {
        assert_eq!(work_center_plan_steering("/repo", "task_1", "steer_1", "docs/spec.md",
            "updated spec", "criterion one\ncriterion two", &"a".repeat(64), &"b".repeat(64),
            "clarified scope", "{}"), request("execution_plan_steer", json!({
                "root":"/repo", "id":"task_1", "steering_id":"steer_1",
                "spec_rel_path":"docs/spec.md", "spec_content":"updated spec",
                "acceptance_criteria":"criterion one\ncriterion two",
                "expected_revision":"a".repeat(64), "expected_spec_revision":"b".repeat(64),
                "summary":"clarified scope", "execution_patch":"{}", "confirmed":true
            })));
    }
    #[test]
    fn work_center_problem_reports_require_explicit_repository_sharing_choice() {
        assert_eq!(work_center_problem_report("/repo", "task_1", "issue-1", "Missing evidence",
            "Review artifacts", true), request("execution_problem_report", json!({"root":"/repo",
                "id":"task_1", "problem_id":"issue-1", "title":"Missing evidence",
                "criterion":"Review artifacts", "share_repository":true, "confirmed":true})));
    }
    #[test]
    fn work_center_critic_review_uses_the_scoped_task_and_repository() {
        assert_eq!(request("execution_critic_review", json!({"root":"/repo", "id":"task_1"})),
            json!({"op":"execution_critic_review", "args":{"root":"/repo", "id":"task_1"}}));
    }
    #[test]
    fn work_center_problem_disposition_forwards_reviewer_signature_for_hub_verification() {
        assert_eq!(work_center_problem_disposition("/repo", "task_1", "issue-1", "decision-1",
            "defer", "Awaiting reproduction", "reviewer-1", "BASE64"),
            request("execution_problem_disposition", json!({"root":"/repo", "id":"task_1",
                "problem_id":"issue-1", "decision_id":"decision-1", "decision":"defer",
                "reason":"Awaiting reproduction", "reviewer_id":"reviewer-1", "signature":"BASE64", "confirmed":true})));
    }
    #[test]
    fn knowledge_publication_apply_is_bound_to_reviewed_digest_and_operation() {
        assert_eq!(work_center_knowledge_publication("/repo", "task_1", "issue-1", "", "digest",
            "publish-1", true), request("execution_knowledge_publication", json!({"root":"/repo",
                "id":"task_1", "problem_id":"issue-1", "expected_revision":"", "action":"apply",
                "preview_digest":"digest", "operation_id":"publish-1", "confirmed":true})));
    }
    #[test]
    fn work_center_completion_attempt_requires_server_ready_projection() {
        assert!(work_center_completion_ready(&json!({"success":true,"completion":{"complete":true,
            "execution":{"ready_for_completion_attempt":true}}})));
        assert!(!work_center_completion_ready(&json!({"success":false,"completion":{"complete":true,
            "execution":{"ready_for_completion_attempt":true}}})));
        assert!(!work_center_completion_ready(&json!({"success":true,"completion":{"complete":false,
            "execution":{"ready_for_completion_attempt":true}}})));
        assert!(!work_center_completion_ready(&json!({"success":true,"completion":{"complete":true,
            "execution":{"ready_for_completion_attempt":false}}})));
    }
    #[test]
    fn plan_paging_rejects_changed_or_missing_snapshot_identity() {
        let original = json!({"execution":{"execution_snapshot_id":"snapshot-a"}});
        let same = json!({"execution":{"execution_snapshot_id":"snapshot-a"}});
        let changed = json!({"execution":{"execution_snapshot_id":"snapshot-b"}});
        let missing = json!({"execution":{}});
        assert!(!plan_snapshot_changed(&original, &same));
        assert!(plan_snapshot_changed(&original, &changed));
        assert!(plan_snapshot_changed(&original, &missing));
    }
    #[test]
    fn work_center_paging_rejects_changed_or_missing_snapshot_identity() {
        let original = json!({"completion":{"execution":{"obligation_page":{"snapshot_id":"snapshot-a"}}},"receipt_history":{"snapshot_id":"history-a"}});
        let same = json!({"completion":{"execution":{"obligation_page":{"snapshot_id":"snapshot-a"}}},"receipt_history":{"snapshot_id":"history-a"}});
        let changed = json!({"completion":{"execution":{"obligation_page":{"snapshot_id":"snapshot-b"}}},"receipt_history":{"snapshot_id":"history-a"}});
        let changed_history = json!({"completion":{"execution":{"obligation_page":{"snapshot_id":"snapshot-a"}}},"receipt_history":{"snapshot_id":"history-b"}});
        let missing = json!({"completion":{"execution":{"obligation_page":{}}},"receipt_history":{"snapshot_id":"history-a"}});
        assert!(!work_center_snapshot_changed(&original, &same));
        assert!(work_center_snapshot_changed(&original, &changed));
        assert!(work_center_snapshot_changed(&original, &changed_history));
        assert!(work_center_snapshot_changed(&original, &missing));
    }
    #[test]
    fn rows_are_bounded() {
        let mut rows = Vec::new();
        flatten(&json!(vec![1; MAX_ROWS + 10]), "", 0, &mut rows);
        assert_eq!(rows.len(), MAX_ROWS);
>>>>>>> origin/feat/verified-execution-engine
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
    fn user_status_uses_operation_labels_without_request_ids() {
        let mismatch = identity_mismatch_status("Plan board");
        let previous_view = retained_result_status("Plan board", "completed successfully", false);
        let previous_scope = retained_result_status("Plan board", "failed", true);

        assert!(mismatch.contains("Plan board") && mismatch.contains("outcome unknown"));
        assert!(previous_view.contains("previous view; result retained"));
        assert!(previous_scope.contains("previous repository scope; result retained"));
        for message in [mismatch, previous_view, previous_scope] {
            assert!(!message.contains("request "));
        }
    }
    #[test]
    fn settings_forms_read_only_typed_values_from_redacted_config() {
        let snapshot = json!({"config":{
            "hardware":{"profile":"high"},
            "telemetry":{"mode":"minimal"},
            "features":{"repo":true,"agent_os":false}
        }});
        assert_eq!(setting_string(&snapshot, "hardware.profile"), Some("high"));
        assert_eq!(setting_string(&snapshot, "telemetry.mode"), Some("minimal"));
        assert_eq!(setting_bool(&snapshot, "features.repo"), Some(true));
        assert_eq!(setting_bool(&snapshot, "features.agent_os"), Some(false));
        assert_eq!(setting_bool(&snapshot, "features.rag"), None);
    }
    #[test]
    fn settings_form_covers_the_operator_boolean_override_allowlist() {
        let keys: Vec<&str> = OPERATOR_BOOL_SETTINGS.iter().map(|(_, key)| *key).collect();
        for key in [
            "preprocessing.enabled", "code_intelligence.enabled", "code_intelligence.serena_enabled",
            "features.status", "features.repo", "features.tasks", "features.rag", "features.commands",
            "features.coord", "features.artifacts", "features.code_intelligence", "features.preprocessing",
            "features.subagents", "features.agent_os", "features.work_orchestrator",
        ] {
            assert!(keys.contains(&key), "missing setting control: {key}");
        }
    }
    #[test]
    fn trace_index_paging_uses_server_total_and_page_size() {
        assert_eq!(view_request("Trace index", "", "", 200, 0)["args"]["offset"], 200);
        let page = json!({"offset":100,"limit":100,"total":245});
        assert_eq!(trace_page_target(&json!({"offset":0,"limit":100,"total":245}), false), None);
        assert_eq!(trace_page_target(&page, false), Some(0));
        assert_eq!(trace_page_target(&page, true), Some(200));
        let last = json!({"offset":200,"limit":100,"total":245});
        assert_eq!(trace_page_target(&last, true), None);
        assert_eq!(trace_page_target(&last, false), Some(100));
        assert_eq!(trace_page_target(&json!({"offset":0,"total":1}), true), None);
    }
    #[test]
    fn activity_paging_sends_exactly_one_sequence_cursor() {
        assert_eq!(activity_page_request(0, None), request("activity_page", json!({"after":0,"limit":50})));
        assert_eq!(activity_page_request(0, Some(25)), request("activity_page", json!({"before":25,"limit":50})));
        assert_eq!(activity_page_request(25, None), request("activity_page", json!({"after":25,"limit":50})));
    }
    #[test]
    fn activity_page_targets_follow_retention_and_server_cursor() {
        let middle = json!({"oldest":1,"cursor":5,"events":[{"seq":2},{"seq":3}]});
        assert_eq!(activity_page_target(&middle, false), Some(2));
        assert_eq!(activity_page_target(&middle, true), Some(3));
        let oldest = json!({"oldest":1,"cursor":5,"events":[{"seq":1},{"seq":2}]});
        assert_eq!(activity_page_target(&oldest, false), None);
        assert_eq!(activity_page_target(&oldest, true), Some(2));
        let latest = json!({"oldest":1,"cursor":5,"events":[{"seq":4},{"seq":5}]});
        assert_eq!(activity_page_target(&latest, false), Some(4));
        assert_eq!(activity_page_target(&latest, true), None);
        assert_eq!(activity_page_target(&json!({"oldest":1,"cursor":5,"events":[]}), false), None);
    }
}
