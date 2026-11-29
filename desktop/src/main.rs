#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

mod records;
mod trace;
mod summary;
mod execution;

use eframe::egui;
use serde_json::{json, Value};
use std::{
    io::Write,
    path::PathBuf,
    process::{Command, Stdio},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

const PAGES: &[(&str, &[&str])] = &[
    ("Overview", &["Overview", "Hardware", "GPU"]),
    ("Requests", &["Requests", "Active requests", "Async jobs", "Work orders", "Trace index", "Endpoint analytics"]),
    ("Tasks", &["Tasks", "Memory", "Incidents", "Vision review", "Work Center", "Plan execution"]),
    ("Coordination", &["Plans", "Plan board", "Semaphores", "File leases", "Worktrees"]),
    ("Projects", &["Projects", "Project config"]),
    ("Commands", &["Commands", "Worktrees"]),
    ("Models & search", &["Models & search", "Search workspaces", "Model inventory", "Resident inventory", "Benchmark", "Telemetry report", "Laya"]),
    ("Service health", &["Runtime health", "Service health", "Diagnostics", "Audit"]),
    ("Settings", &["Settings", "Settings — activity mode", "Updates"]),
    ("Activity", &["Activity", "Agent event stream"]),
    ("Transfers", &["Search workspaces"]),
];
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
const MAINTENANCE: &[&str] = &[
    "Optimize databases", "Purge expired cache (7 days)", "Cleanup stale agent state",
    "Purge detailed traces", "Reset all statistics",
];
const MAX_ROWS: usize = 12_000;

#[derive(Clone)]
struct Install {
    root: PathBuf,
    python: PathBuf,
    config: Option<PathBuf>,
}
impl Install {
    fn from_env() -> Self {
        let root = std::env::var_os("LOCAL_AI_HUB_ROOT").map(PathBuf::from)
            .or_else(|| std::env::current_dir().ok()).unwrap_or_default();
        let venv = root.join(if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" });
        let python = std::env::var_os("LOCAL_AI_DESKTOP_PYTHON").map(PathBuf::from)
            .unwrap_or_else(|| if venv.is_file() { venv } else { PathBuf::from(if cfg!(windows) { "python.exe" } else { "python3" }) });
        Self { root, python, config: std::env::var_os("LOCAL_AI_CONFIG").map(PathBuf::from) }
    }

    fn call(&self, request: &Value) -> Result<Value, String> {
        let root = self.root.canonicalize().map_err(|e| format!("Hub installation: {e}"))?;
        let adapter = root.join("tools/desktop.py");
        if !adapter.is_file() || !root.join("tools/hubctl.py").is_file() {
            return Err("Select a trusted Local AI Hub source checkout containing tools/desktop.py and tools/hubctl.py.".into());
        }
        let mut command = Command::new(&self.python);
        command.arg(&adapter).arg("--bridge").current_dir(root)
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
        if let Some(config) = &self.config {
            command.arg("--config").arg(config);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let bytes = serde_json::to_vec(request).map_err(|e| e.to_string())?;
        if bytes.len() > 65_536 { return Err("Request too large".into()); }
        let mut child = command.spawn().map_err(|e| format!("Cannot launch Hub adapter: {e}"))?;
        let written = child.stdin.take().ok_or_else(|| "Missing adapter stdin".to_string())
            .and_then(|mut pipe| pipe.write_all(&bytes).map_err(|e| e.to_string()));
        if let Err(error) = written {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
        let output = child.wait_with_output().map_err(|e| e.to_string())?;
        if !output.status.success() { return Err(format!("Adapter exited: {}", output.status)); }
        if output.stdout.len() > 8_100_000 { return Err("Adapter response exceeds limit".into()); }
        let envelope: Value = serde_json::from_slice(&output.stdout)
            .map_err(|_| "Invalid adapter response; check Python installation and Hub dependencies.".to_string())?;
        if envelope["ok"].as_bool() != Some(true) {
            return Err(envelope["error"].as_str().unwrap_or("Unknown adapter failure").to_owned());
        }
        Ok(envelope["result"].clone())
    }
}

#[derive(Clone)]
struct Row { path: String, value: String }
fn flatten(value: &Value, path: &str, depth: usize, rows: &mut Vec<Row>) {
    if rows.len() >= MAX_ROWS { return; }
    if depth >= 16 {
        rows.push(Row { path: path.into(), value: "[Nested data omitted]".into() });
        return;
    }
    match value {
        Value::Object(items) if !items.is_empty() => {
            for (key, item) in items {
                let next = if path.is_empty() { key.clone() } else { format!("{path}.{key}") };
                flatten(item, &next, depth + 1, rows);
                if rows.len() >= MAX_ROWS { break; }
            }
        }
        Value::Array(items) if !items.is_empty() => {
            for (index, item) in items.iter().enumerate() {
                flatten(item, &format!("{path}[{index}]"), depth + 1, rows);
                if rows.len() >= MAX_ROWS { break; }
            }
        }
        _ => {
            let value = value.as_str().map(str::to_owned).unwrap_or_else(|| value.to_string());
            rows.push(Row { path: path.into(), value });
        }
    }
}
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
}
struct Pending { label: String, payload: Value }
struct Completed { label: String, result: Result<Value, String>, probe: bool, live: bool }
struct Desktop {
    install: Install,
    page: usize,
    view: usize,
    repo: String,
    entity: String,
    reason: String,
    prompt: String,
    mode: String,
    goal: String,
    criteria: String,
    memory_key: String,
    memory_value: String,
    memory_scope: String,
    memory_kind: String,
    memory_scope_id: String,
    task_scope: String,
    task_session_id: String,
    task_risk: String,
    incident_kind: String,
    incident_message: String,
    plan_title: String,
    revision: String,
    plan_task: String,
    description: String,
    archive_path: String,
    semaphore: String,
    capacity: i64,
    trace_cursor: i64,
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
    stream_id: String,
    event_cursor: i64,
    live_events: Vec<Value>,
    auto_live: bool,
    last_live: Instant,
    update_version: String,
    update_revision: String,
    plan_status: String,
    vision_path: String,
    filter: String,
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
            config_input: install.config.as_ref().map(|p| p.to_string_lossy().into_owned()).unwrap_or_default(),
            install, page: 0, view: 0, repo: String::new(), entity: String::new(),
            reason: String::new(), prompt: String::new(), mode: "active".into(), goal: String::new(), criteria: String::new(), memory_key: String::new(), memory_value: String::new(), memory_scope: "repository".into(), memory_kind: "fact".into(), memory_scope_id: String::new(), task_scope: "task".into(), task_session_id: String::new(), task_risk: "normal".into(), incident_kind: String::new(), incident_message: String::new(), plan_title: String::new(), revision: String::new(), plan_task: String::new(), description: String::new(), archive_path: String::new(), semaphore: String::new(), capacity: 1, trace_cursor: 0, trace_offset: 0, telemetry_days: 7, activity_after: 0, activity_before: None, task_offset: 0, work_center_offset: 0, work_center_receipt_offset: 0, plan_task_offset: 0, task_query: String::new(), graph_patch: "{}".into(), steering_id: String::new(), steering_spec_path: String::new(), steering_spec_content: String::new(), steering_criteria: String::new(), steering_plan_revision: String::new(), steering_spec_revision: String::new(), steering_summary: String::new(), steering_execution_patch: String::new(), problem_id: String::new(), problem_title: String::new(), problem_criterion: String::new(), share_problem: false, disposition_id: String::new(), disposition_decision_id: String::new(), disposition_action: "defer".into(), disposition_reason: String::new(), disposition_reviewer: String::new(), disposition_signature: String::new(), publication_revision: String::new(), publication_digest: String::new(), publication_operation_id: String::new(), publication_preview: None, stream_id: String::new(), event_cursor: 0, live_events: Vec::new(), auto_live: false, last_live: Instant::now(), update_version: String::new(), update_revision: String::new(), plan_status: "planned".into(), vision_path: String::new(), filter: String::new(),
            rows: Vec::new(), snapshot: None, snapshot_view: String::new(), raw_view: false, reveal_trace: false, record_detail: None, visible: Vec::new(), detail: None, pending: None, busy: None,
            receiver: None, status: "Desktop ready. Check the Hub installation and service.".into(),
            service: None, last_probe: Instant::now() - Duration::from_secs(30),
            auto_probe: true, installation_open: false,
        }
    }
    fn current(&self) -> &'static str { PAGES[self.page].1[self.view] }
    fn submit(&mut self, ctx: &egui::Context, label: String, payload: Value) {
        if self.busy.is_some() { return; }
        let probe = payload["op"] == "probe";
        let live = payload["op"] == "event_stream";
        self.busy = Some(label.clone());
        let install = self.install.clone();
        let (tx, rx) = mpsc::channel();
        self.receiver = Some(rx);
        let ctx = ctx.clone();
        thread::spawn(move || {
            let result = install.call(&payload);
            let _ = tx.send(Completed { label, result, probe, live });
            ctx.request_repaint();
        });
    }
    fn confirm(&mut self, label: &str, payload: Value) {
        self.pending = Some(Pending { label: label.to_owned(), payload });
    }
    fn refilter(&mut self) {
        let needle = self.filter.to_lowercase();
        self.visible = self.rows.iter().enumerate().filter_map(|(i, row)| {
            (needle.is_empty() || row.path.to_lowercase().contains(&needle) ||
             row.value.to_lowercase().contains(&needle)).then_some(i)
        }).collect();
    }
    fn receive(&mut self, ctx: &egui::Context) {
        let result = self.receiver.as_ref().map(|rx| rx.try_recv());
        match result {
            Some(Ok(done)) => {
                self.receiver = None;
                self.busy = None;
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
                    Ok(mut value) => {
                        if done.live {
                            self.last_live = Instant::now();
                            if value["controls"].as_array().is_some_and(|controls| controls.iter().any(|c|
                                matches!(c["kind"].as_str(), Some("cursor_reset" | "replay_cursor_reset")))) {
                                self.live_events.clear();
                            }
                            if let Some(events) = value["events"].as_array() {
                                records::merge_events(&mut self.live_events, events, 500);
                            }
                            value["events"] = Value::Array(self.live_events.clone());
                            value["desktop_event_buffer_limit"] = json!(500);
                        }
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
                        }
                        if done.label == "Updates" {
                            self.update_version = value.pointer("/check/target_version").and_then(Value::as_str).unwrap_or("").into();
                            self.update_revision = value.pointer("/check/revision").and_then(Value::as_str).unwrap_or("").into();
                        }
                        if done.label == "Agent event stream" {
                            if let Some(cursor) = value["next_seq"].as_i64() { self.event_cursor = cursor; }
                        }
                        self.snapshot = Some(value);
                        self.snapshot_view = done.label.clone();
                        self.refilter();
                        self.status = format!("{}: response received{}", done.label,
                            if self.rows.len() >= MAX_ROWS { " (display capped)" } else { "" });
                        self.last_probe = Instant::now() - Duration::from_secs(30);
                    }
                    Err(error) => { if done.live { self.auto_live = false; self.last_live = Instant::now(); }
                        self.status = format!("{}: {error} (previous response, if any, is not fresh)", done.label); }
                }
            }
            Some(Err(mpsc::TryRecvError::Disconnected)) => {
                self.busy = None; self.receiver = None;
                self.status = "Operation worker disconnected; outcome unknown.".into();
            }
            _ => {}
        }
    }
    fn lifecycle(&mut self, ctx: &egui::Context, action: &str) {
        let data = request("lifecycle", json!({"action": action}));
        if action == "start" { self.submit(ctx, "Start Hub".into(), data); }
        else { self.confirm(&format!("{action} Hub (may interrupt active work)"), data); }
    }
    fn clear_response(&mut self) {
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
    }
    fn refresh(&mut self, ctx: &egui::Context) {
        let view = self.current();
        let data = match view {
            "Updates" => request("update_status", json!({})),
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
        };
        self.submit(ctx, view.into(), data);
    }
    fn operations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        match self.page {
            1 => {
                if matches!(self.current(), "Async jobs" | "Work orders") {
                    let async_job = self.current() == "Async jobs";
                    let op = if async_job { "async_job" } else { "work_order" };
                    ui.label(if async_job { "Async job ID" } else { "Work order ID" });
                    ui.text_edit_singleline(&mut self.entity);
                    if !async_job { ui.label("Answer for continuation"); ui.text_edit_multiline(&mut self.reason); }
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
                            self.submit(ctx, "Trace detail".into(), request("trace_detail",
                                json!({"id": self.entity, "after": self.trace_cursor})));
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
                        egui::ComboBox::from_id_salt("memory_scope").selected_text(&self.memory_scope).show_ui(ui, |ui| {
                            for scope in ["global", "repository", "clone", "worktree", "branch", "task", "session"] {
                                ui.selectable_value(&mut self.memory_scope, scope.into(), scope);
                            }
                        });
                        egui::ComboBox::from_id_salt("memory_kind").selected_text(&self.memory_kind).show_ui(ui, |ui| {
                            for kind in ["fact", "decision", "convention", "gotcha", "hypothesis", "assumption", "playbook",
                                "capability_observation", "environment_capsule", "finding", "reusable_candidate", "contract_mapping",
                                "rejected_approach", "unknown", "validation"] {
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
                    if ui.text_edit_singleline(&mut self.task_query).changed() { self.task_offset = 0; }
                    if ui.button("Search tasks").clicked() { self.task_offset = 0; self.refresh(ctx); }
                    if ui.add_enabled(self.task_offset >= 100, egui::Button::new("Previous 100")).clicked() {
                        self.task_offset = self.task_offset.saturating_sub(100); self.refresh(ctx);
                    }
                    let more = self.snapshot_view == "Tasks" && self.snapshot.as_ref()
                        .is_some_and(|v| v["has_more"].as_bool().unwrap_or_else(|| v["tasks"].as_array().is_some_and(|a| a.len() == 100)));
                    if ui.add_enabled(more, egui::Button::new("Next 100")).clicked() {
                        self.task_offset = (self.task_offset + 100).min(i32::MAX as i64); self.refresh(ctx);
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
                    for (title, action) in [("Inspect", "get"), ("Complete", "complete"), ("Fail", "fail")] {
                        if ui.button(title).clicked() {
                            let data = request("task", json!({"root": self.repo, "id": self.entity,
                                "reason": self.reason, "action": action, "confirmed": true}));
                            if action == "get" { self.submit(ctx, title.into(), data); }
                            else { self.confirm(title, data); }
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
                        self.confirm("Release file lease", request("lease_release", json!({"id": self.entity, "confirmed": true})));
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
                        self.submit(ctx, "Session briefing".into(), request("session_briefing",
                            json!({"id": self.reason, "confirmed": true})));
                    }
                });
            }
            4 => {
                ui.horizontal_wrapped(|ui| {
                    for (title, action) in [("Register", "register"), ("Reindex", "refresh"),
                        ("Pause", "pause"), ("Resume", "resume"), ("Unregister (keep data)", "unregister")] {
                        if ui.button(title).clicked() {
                            self.confirm(title, request("project", json!({"root": self.repo,
                                "action": action, "confirmed": true})));
                        }
                    }
                });
                ui.horizontal_wrapped(|ui| {
                    for (title, action) in [("Pause all", "pause"), ("Resume all", "resume"), ("Cleanup missing", "cleanup_deleted")] {
                        if ui.button(title).clicked() {
                            self.confirm(title, request("global_preprocess", json!({"action": action, "confirmed": true})));
                        }
                    }
                });
            }
            5 => { if self.current() == "Worktrees" { self.worktrees(ui); } }
            6 => {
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
                ui.text_edit_multiline(&mut self.prompt);
                if ui.button("Compare models").clicked() {
                    self.confirm("Run two model requests", request("compare", json!({"prompt": self.prompt})));
                }
            }
            7 => {
                ui.horizontal_wrapped(|ui| {
                    for action in MAINTENANCE {
                        if ui.button(*action).clicked() {
                            self.confirm(action, request("maintenance", json!({"action": action, "confirmed": true})));
                        }
                    }
                });
            }
            8 => {
                if self.current() == "Updates" {
                    ui.small("Managed installations only. The Hub checks the exact release candidate again before scheduling the update and restart.");
                    if ui.button("Check for updates").clicked() {
                        self.confirm("Updates", request("update_check", json!({"confirmed": true})));
                    }
                    ui.label(format!("Candidate: {} / {}", self.update_version, self.update_revision));
                    if ui.add_enabled(!self.update_version.is_empty() && self.update_revision.len() == 40,
                        egui::Button::new("Install reviewed candidate")).clicked() {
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
                    if ui.text_edit_singleline(&mut self.stream_id).changed() { self.event_cursor = 0; self.clear_response(); }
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
                ui.label("ZIP file path (export requires a new file; import requires repository root)");
                ui.text_edit_singleline(&mut self.archive_path);
                ui.horizontal_wrapped(|ui| {
                    for (title, op) in [("Export project", "bundle_export"), ("Import project", "bundle_import"),
                        ("Export encrypted diagnostics", "diagnostics_export")] {
                        if ui.button(title).clicked() {
                            self.confirm(title, request(op, json!({"file": self.archive_path,
                                "root": self.repo, "confirmed": true})));
                        }
                    }
                });
            }
            _ => {}
        }
    }
    fn worktrees(&mut self, ui: &mut egui::Ui) {
        ui.label("Worktree path (release); repository root above");
        ui.text_edit_singleline(&mut self.entity);
        ui.horizontal(|ui| {
            for (title, op) in [("Prune stale worktrees", "worktree_prune"), ("Release worktree", "worktree_release")] {
                if ui.button(title).clicked() {
                    self.confirm(title, request(op, json!({"root": self.repo, "id": self.entity, "confirmed": true})));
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
        if self.auto_live && self.current() == "Agent event stream" && focused && self.busy.is_none()
            && self.pending.is_none() && !self.installation_open {
            if self.last_live.elapsed() >= Duration::from_secs(1) {
                self.submit(ctx, "Agent event stream".into(), request("event_stream",
                    json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
            } else {
                ctx.request_repaint_after(Duration::from_secs(1).saturating_sub(self.last_live.elapsed()));
            }
        }
        if self.auto_probe && focused && self.busy.is_none() && self.pending.is_none() && !self.installation_open {
            if self.last_probe.elapsed() >= Duration::from_secs(30) {
                self.last_probe = Instant::now();
                self.submit(ctx, "Check service".into(), request("probe", json!({})));
            } else {
                ctx.request_repaint_after(Duration::from_secs(30).saturating_sub(self.last_probe.elapsed()));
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
                ui.label(match self.service { Some(true) => "Service online", Some(false) => "Service unreachable — Start Hub", None => "Service status unknown" });
                ui.add_enabled_ui(self.busy.is_none() && self.pending.is_none(), |ui| {
                    for (title, action) in [("Start Hub", "start"), ("Stop", "stop"), ("Restart", "restart")] {
                        if ui.button(title).clicked() { self.lifecycle(ctx, action); }
                    }
                    if ui.button("Check status").clicked() { self.submit(ctx, "Check service".into(), request("probe", json!({}))); }
                    egui::ComboBox::from_id_salt("mode").selected_text(&self.mode).show_ui(ui, |ui| {
                        for mode in ["active", "gaming", "maintenance", "preprocessing"] {
                            ui.selectable_value(&mut self.mode, mode.to_owned(), mode);
                        }
                    });
                    if ui.button("Apply mode").clicked() {
                        self.confirm("Change activity mode", request("mode", json!({"mode": self.mode})));
                    }
                    if ui.button("Installation").clicked() { self.installation_open = true; }
                });
            });
            ui.horizontal_wrapped(|ui| {
                ui.checkbox(&mut self.auto_probe, "Check status automatically while focused");
                if self.current() == "Agent event stream" { ui.checkbox(&mut self.auto_live, "Follow live SSE while focused"); }
                ui.label("Repository root");
                if ui.add_enabled(self.busy.is_none(), egui::TextEdit::singleline(&mut self.repo).desired_width(400.0)).changed() { self.clear_response(); self.entity.clear(); self.revision.clear(); self.task_offset = 0; self.event_cursor = 0; self.update_version.clear(); self.update_revision.clear(); }
            });
        });
        egui::TopBottomPanel::bottom("status").show(ctx, |ui| {
            if let Some(label) = &self.busy { ui.horizontal(|ui| { ui.spinner(); ui.label(format!("{label} — running")); }); }
            else { ui.label(&self.status); }
        });
        egui::SidePanel::left("navigation").resizable(false).default_width(170.0).show(ctx, |ui| {
            ui.add_enabled_ui(self.busy.is_none() && self.pending.is_none(), |ui| {
                for (index, (name, _)) in PAGES.iter().enumerate() {
                    if ui.selectable_label(self.page == index, *name).clicked() && self.page != index {
                        self.page = index; self.view = 0; self.clear_response(); self.entity.clear(); self.revision.clear();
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
                    return;
                }
            }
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
            }
            let row_height = ui.text_style_height(&egui::TextStyle::Body) + 8.0;
            egui::ScrollArea::vertical().id_salt("response").show_rows(ui, row_height, self.visible.len(), |ui, range| {
                for pos in range {
                    let index = self.visible[pos];
                    let row = &self.rows[index];
                    ui.horizontal(|ui| {
                        let path: String = row.path.chars().take(100).collect();
                        let preview: String = row.value.chars().take(180).collect();
                        if ui.selectable_label(self.detail == Some(index), path).clicked() { self.detail = Some(index); }
                        ui.label(preview.replace(['\n', '\r'], " "));
                    });
                }
            });
        });
        if let Some(record) = &self.record_detail {
            let mut open = true;
            egui::Window::new("Record detail").open(&mut open).show(ctx, |ui| {
                let text = serde_json::to_string_pretty(record).unwrap_or_default();
                if ui.button("Copy record").clicked() { ui.ctx().copy_text(text.clone()); }
                egui::ScrollArea::both().max_height(500.0).show(ui, |ui| { ui.label(text); });
            });
            if !open { self.record_detail = None; }
        }
        if let Some(index) = self.detail {
            let mut open = true;
            if let Some(row) = self.rows.get(index) {
                egui::Window::new("Field detail").open(&mut open).resizable(true).show(ctx, |ui| {
                    ui.label(&row.path);
                    if ui.button("Copy value").clicked() { ui.ctx().copy_text(row.value.clone()); }
                    egui::ScrollArea::both().show(ui, |ui| { ui.label(&row.value); });
                });
            }
            if !open { self.detail = None; }
        }
        if self.pending.is_some() {
            let mut decision = None;
            egui::Window::new("Confirm operation").collapsible(false).resizable(false).show(ctx, |ui| {
                ui.label(&self.pending.as_ref().unwrap().label);
                ui.label("This operation may change Hub state. Verify the selected repository and target.");
                let args = &self.pending.as_ref().unwrap().payload["args"];
                for key in ["root", "id", "task_id", "action", "file", "revision", "version", "key", "status", "scope", "kind"] {
                    if let Some(value) = args[key].as_str() { ui.label(format!("{key}: {value}")); }
                }
                ui.horizontal(|ui| {
                    if ui.button("Cancel").clicked() { decision = Some(false); }
                    if ui.button("Confirm").clicked() { decision = Some(true); }
                });
            });
            if let Some(accepted) = decision {
                if let Some(pending) = self.pending.take() {
                    if accepted { self.submit(ctx, pending.label, pending.payload); }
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
                self.install = Install { root: PathBuf::from(&self.root_input),
                    python: PathBuf::from(&self.python_input),
                    config: (!self.config_input.trim().is_empty()).then(|| PathBuf::from(&self.config_input)) };
                self.service = None; self.clear_response(); self.entity.clear(); self.revision.clear();
                self.last_probe = Instant::now() - Duration::from_secs(30);
                open = false;
            }
            self.installation_open = open;
        }
    }
}

fn main() -> eframe::Result<()> {
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1200.0, 760.0]).with_min_inner_size([800.0, 500.0]),
        renderer: eframe::Renderer::Glow,
        ..Default::default()
    };
    eframe::run_native("Local AI Hub", options, Box::new(|_cc| Ok(Box::new(Desktop::new()))))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn scoped_views_are_named_operations() {
        assert_eq!(view_request("Work Center", "/repo", "task_1", 24, 12),
            json!({"op":"execution_status","args":{"view":"Work Center","root":"/repo","id":"task_1","obligation_offset":24,"obligation_limit":12,"receipt_history_offset":12,"receipt_history_limit":12}}));
        assert_eq!(view_request("Plan execution", "/repo", "plan_1", 64, 0),
            json!({"op":"execution_plan","args":{"view":"Plan execution","root":"/repo","id":"plan_1","task_offset":64,"task_limit":64}}));
        assert_eq!(view_request("Plan board", "/repo", "plan_1", 64, 0),
            json!({"op":"plan_board","args":{"view":"Plan board","root":"/repo","id":"plan_1"}}));
    }
    #[test]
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
    }
    #[test]
    fn response_paths_are_stable() {
        let mut rows = Vec::new();
        flatten(&json!({"tasks":[{"id":"x"}]}), "", 0, &mut rows);
        assert_eq!(rows[0].path, "tasks[0].id");
        assert_eq!(rows[0].value, "x");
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
