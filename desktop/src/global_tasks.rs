//! Read-only cross-project task inventory. All task requests retain their explicit repository root.
use super::*;
use std::collections::BTreeSet;

#[path = "i18n/global_tasks.rs"]
mod translations;

const PAGE: i64 = 25;

// Coverage always refers to the source projects, never to the task counts.
// A missing project total has no fill, even if a preview contains records.
fn catalog_metrics(ui: &mut egui::Ui, values: &[(&str, String, Option<(usize, usize)>)]) {
    let columns = ((ui.available_width() / 170.0) as usize).clamp(1, values.len());
    for (row, group) in values.chunks(columns).enumerate() {
        ui.columns(columns, |cells| {
            for (index, (cell, (label, value, coverage))) in cells.iter_mut().zip(group).enumerate() {
                let series = row * columns + index;
                let color = theme::series_color(cell, series);
                theme::series_card(cell, series).inner_margin(10).show(cell, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.add(egui::Label::new(theme::title(value, 20.0).color(color)).wrap());
                    ui.add(egui::Label::new(egui::RichText::new(*label).size(13.0)).wrap());
                    if let Some((observed, total)) = coverage.filter(|(n, total)| *total > 0 && n <= total) {
                        theme::meter(ui, observed as f32 / total as f32, None, ui.available_width(), color);
                    }
                });
            }
        });
    }
}
const INCIDENT_PREVIEW_LIMIT: u64 = 25;
const LEASE_PREVIEW_LIMIT: u64 = 25;
const MAX_ROWS: usize = 250;
type Key = (u64, u64);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum CatalogKind { Tasks, RunHistory, WorkCenter, Incidents, FileLeases, Worktrees, ProjectConfig, SessionBriefing, TaskBlackboard, AgentEventStream, Changes, Knowledge, ManagedProcesses }

fn catalog_kind(view: &str) -> Option<CatalogKind> {
    match view {
        "Tasks" => Some(CatalogKind::Tasks),
        "Run history" => Some(CatalogKind::RunHistory),
        "Work Center" => Some(CatalogKind::WorkCenter),
        "Incidents" => Some(CatalogKind::Incidents),
        "File leases" => Some(CatalogKind::FileLeases),
        "Worktrees" => Some(CatalogKind::Worktrees),
        "Project config" => Some(CatalogKind::ProjectConfig),
        "Session briefing" => Some(CatalogKind::SessionBriefing),
        "Task blackboard" => Some(CatalogKind::TaskBlackboard),
        "Agent event stream" => Some(CatalogKind::AgentEventStream),
        "Changes & commits" => Some(CatalogKind::Changes),
        "Knowledge" => Some(CatalogKind::Knowledge),
        "Managed processes" => Some(CatalogKind::ManagedProcesses),
        _ => None,
    }
}

pub(super) fn catalog_view(view: &str) -> bool { catalog_kind(view).is_some() }

pub(super) fn catalog_root(root: &str) -> bool {
    !root.is_empty() && root.trim() == root && !root.chars().any(|ch| ch.is_control())
        && std::path::Path::new(root).is_absolute()
}

fn catalog_target(root: &str, id: &str, kind: CatalogKind) -> bool {
    catalog_root(root) && !id.is_empty() && id.trim() == id && !id.contains('\0')
        // Event streams allow 200 characters including the "task:" prefix.
        && id.chars().count() <= (if matches!(kind,CatalogKind::RunHistory | CatalogKind::AgentEventStream) { 195 } else { 200 })
}

fn task_detail_allowed(can_navigate: bool, filter_dirty: bool, project_error: bool, inventory_error: bool,
                       root: &str, id: &str) -> bool {
    can_navigate && !filter_dirty && !project_error && !inventory_error
        && catalog_target(root, id, CatalogKind::Tasks)
}

fn task_detail_button(ui: &mut egui::Ui, locale: crate::settings::Locale, id: &str,
                      enabled: bool, width: Option<f32>) -> egui::Response {
    let visible = text(&json!(id), 160);
    let button = egui::Button::new(visible.as_str()).truncate();
    let response = match width {
        Some(width) => ui.add_enabled_ui(enabled, |ui| ui.add_sized([width, 20.0], button)).inner,
        None => ui.add_enabled(enabled, button),
    };
    let label = format!("{}: {}", translations::text(locale, "Open task details"), visible);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, &label));
    response.on_hover_text(label)
}

fn catalog_page_request(root: &str, offset: i64, status: &str, query: &str, kind: CatalogKind) -> Option<Value> {
    if matches!(kind, CatalogKind::Incidents | CatalogKind::FileLeases | CatalogKind::Worktrees | CatalogKind::ProjectConfig | CatalogKind::SessionBriefing | CatalogKind::TaskBlackboard | CatalogKind::AgentEventStream | CatalogKind::Changes | CatalogKind::Knowledge | CatalogKind::ManagedProcesses) || (kind != CatalogKind::Tasks && !catalog_root(root)) {
        return None;
    }
    let mut args = json!({
        "root": root, "offset": offset, "limit": PAGE,
        "status": status, "query": query, "include_counts": kind == CatalogKind::Tasks,
    });
    if kind == CatalogKind::RunHistory {
        // Read recorded attempts without rebuilding their current projections.
        args["history"] = Value::Bool(true);
    }
    Some(request("task_page", args))
}

fn recorded_execution_contract(row: &Value) -> Option<bool> {
    let profile = row["contract"]["slo_profile"].as_object()?;
    match profile.get("verified_execution") {
        None => Some(false),
        Some(value) if value["version"].as_u64() == Some(1)
            && value["units"].as_object().is_some_and(|units| !units.is_empty()) => Some(true),
        _ => None,
    }
}

fn recorded_blocker_count(row: &Value) -> Option<usize> {
    let blockers = row["checkpoint"]["blockers"].as_array()?;
    blockers.iter().all(|blocker| blocker.as_str().is_some_and(|value|
        !value.trim().is_empty() && !value.contains('\0'))).then_some(blockers.len())
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct TaskRow {
    id: String,
    status: String,
    goal: String,
    next_action: String,
    owner: String,
    updated_at: Value,
    phase: String,
    blocker_count: Option<usize>,
    execution_contract: Option<bool>,
    stale: Option<bool>,
}

#[derive(Debug)]
struct Page {
    rows: Vec<TaskRow>,
    next: i64,
    more: bool,
    partial: bool,
    total: Option<u64>,
    active: Option<u64>,
}

#[derive(Debug)]
struct IncidentRow {
    id: String,
    operation_class: String,
    error_class: String,
    resolved: bool,
    ignored: bool,
    updated_at: Value,
}

#[derive(Debug)]
struct IncidentPreview {
    initialized: bool,
    complete: bool,
    capped: bool,
    checked: u64,
    invalid: u64,
    rows: Vec<IncidentRow>,
}

fn incident_preview_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("incident_list",
        json!({"root":root,"preview":true,"limit":INCIDENT_PREVIEW_LIMIT})))
}

fn canonical_project_id(value: &Value) -> Option<&str> {
    let id = value.as_str()?;
    (id.len() == 36 && id.bytes().enumerate().all(|(index, ch)| {
        if matches!(index, 8 | 13 | 18 | 23) { ch == b'-' }
        else { ch.is_ascii_digit() || (b'a'..=b'f').contains(&ch) }
    })).then_some(id)
}

fn incident_preview(value: &Value, root: &str) -> Option<IncidentPreview> {
    if !catalog_root(root) || value["success"] != true || value["scope"] != "repository"
        || value["root"].as_str() != Some(root) || value["limit"].as_u64() != Some(INCIDENT_PREVIEW_LIMIT)
        || value["outcome_unknown"] == true || value.get("project_id").is_none() {
        return None;
    }
    let complete = value["complete"].as_bool()?;
    let capped = value["capped"].as_bool()?;
    let checked = value["checked_entries"].as_u64()?;
    let invalid = value["invalid_count"].as_u64()?;
    let rows = value["incidents"].as_array()?;
    if checked > INCIDENT_PREVIEW_LIMIT || invalid > checked
        || value["returned_count"].as_u64() != Some(rows.len() as u64)
        || (rows.len() as u64).checked_add(invalid)? != checked
        || (capped && checked != INCIDENT_PREVIEW_LIMIT) {
        return None;
    }
    if value["state"] == "not_initialized" {
        return (value["project_id"].is_null() && checked == 0 && !complete && !capped)
            .then_some(IncidentPreview { initialized: false, complete, capped, checked, invalid, rows: Vec::new() });
    }
    if value["state"] != "available" || complete != (!capped && invalid == 0) { return None; }
    let project_id = canonical_project_id(&value["project_id"])?;
    let mut ids = BTreeSet::new();
    let mut output = Vec::new();
    for row in rows {
        let id = row["incident_id"].as_str()?;
        if id.is_empty() || id.len() > 96 || !id.as_bytes()[0].is_ascii_lowercase()
            || !id.bytes().all(|ch| ch.is_ascii_lowercase() || ch.is_ascii_digit() || matches!(ch, b'_' | b'.' | b'-'))
            || row["project_id"].as_str() != Some(project_id) || !ids.insert(id) {
            return None;
        }
        let operation = row["operation_class"].as_str()?;
        if !matches!(operation, "agent" | "command" | "tool" | "mcp" | "verification") { return None; }
        let error = row["error_class"].as_str().filter(|v| !v.is_empty() && v.chars().count() <= 128)?;
        let updated_at = if row.get("updated_at")?.is_null() { Value::Null } else {
            let at = row["updated_at"].as_f64().filter(|n| n.is_finite() && *n >= 0.0)?;
            if at > 0.0 { row["updated_at"].clone() } else { Value::Null }
        };
        output.push(IncidentRow {
            id: id.into(), operation_class: operation.into(),
            error_class: text(&json!(error), 128),
            resolved: row["resolved"].as_bool()?, ignored: row["ignored"].as_bool()?, updated_at,
        });
    }
    Some(IncidentPreview { initialized: true, complete, capped, checked, invalid, rows: output })
}

#[derive(Debug)]
struct LeaseRow {
    id: String,
    owner: String,
    path: String,
    purpose: String,
    expires_at: Value,
}

#[derive(Debug)]
struct LeasePreview {
    observed_at: f64,
    complete: bool,
    capped: bool,
    checked: u64,
    invalid: u64,
    rows: Vec<LeaseRow>,
}

fn lease_preview_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("read",
        json!({"view":"File leases","root":root,"preview":true,"limit":LEASE_PREVIEW_LIMIT})))
}

fn lease_metadata(value: &Value, limit: usize) -> Option<&str> {
    value.as_str().filter(|v| !v.trim().is_empty() && v.chars().count() <= limit
        && !v.chars().any(|ch| ch.is_control()))
}

fn lease_preview(value: &Value, root: &str) -> Option<LeasePreview> {
    if !catalog_root(root) || value["success"] != true || value["scope"] != "physical_repository"
        || value["root"].as_str() != Some(root) || value["limit"].as_u64() != Some(LEASE_PREVIEW_LIMIT)
        || value["waits_included"] != false || value["outcome_unknown"] == true {
        return None;
    }
    let observed_at = value["observed_at"].as_f64().filter(|at| at.is_finite() && *at > 0.0)?;
    let complete = value["complete"].as_bool()?;
    let capped = value["capped"].as_bool()?;
    let checked = value["checked_rows"].as_u64()?;
    let invalid = value["invalid_count"].as_u64()?;
    let rows = value["leases"].as_array()?;
    if checked > LEASE_PREVIEW_LIMIT || invalid > checked
        || value["returned_count"].as_u64() != Some(rows.len() as u64)
        || (rows.len() as u64).checked_add(invalid)? != checked
        || (capped && checked != LEASE_PREVIEW_LIMIT) || complete != (!capped && invalid == 0) {
        return None;
    }
    let mut ids = BTreeSet::new();
    let mut output = Vec::new();
    for row in rows {
        let id = lease_metadata(&row["lease_id"], 128)?;
        let owner = lease_metadata(&row["owner"], 256)?;
        let path = lease_metadata(&row["path"], 1024)?;
        let purpose = lease_metadata(&row["purpose"], 256)?;
        let expires_at = row["expires_at"].as_f64()?;
        if row["root"].as_str() != Some(root) || !expires_at.is_finite() || expires_at <= observed_at
            || path.trim() != path || path.starts_with('/') || path.starts_with("..") || path.contains('\\')
            || path.as_bytes().get(1) == Some(&b':')
            || (path != "." && path.split('/').any(|part| matches!(part, "" | "." | "..")))
            || !ids.insert((id, path)) {
            return None;
        }
        output.push(LeaseRow {
            id: id.into(), owner: text(&json!(owner), 256), path: path.into(),
            purpose: text(&json!(purpose), 256), expires_at: row["expires_at"].clone(),
        });
    }
    Some(LeasePreview { observed_at, complete, capped, checked, invalid, rows: output })
}

#[derive(Debug)]
struct CheckoutPreview {
    available: Option<bool>,
    metadata_only: bool,
    linked_marker: Option<bool>,
    common_hint: Option<String>,
    branch: Option<String>,
    registry_stale: bool,
}

impl CheckoutPreview {
    fn usable(&self) -> bool { self.available == Some(true) && !self.metadata_only }
}

fn checkout_inventory(value: &Value) -> Result<(BTreeMap<String, Project>, Vec<(String, &'static str)>), &'static str> {
    if !inventory_prefetch::valid_inventory("Projects", value) {
        return Err("Registered checkout inventory unavailable or stale.");
    }
    let registry_stale = value["snapshot_stale"] == true || value["stale"] == true
        || value["desktop_read_source"] == "local_registry_hub_unavailable";
    let mut projects = BTreeMap::new();
    let mut excluded = Vec::new();
    for row in value["projects"].as_array().expect("validated inventory") {
        let Some(root) = row["root"].as_str().filter(|root| catalog_root(root)) else {
            excluded.push((text(&row["project"], 160), "Missing root identity"));
            continue;
        };
        if projects.contains_key(root) {
            excluded.push((root.into(), "Duplicate registered root"));
            continue;
        }
        let available = row["root_available"].as_bool();
        let metadata_only = row["content_state"] == "metadata_only_alias";
        let common_hint = row["git_common_dir"].as_str().filter(|path| catalog_root(path)).map(str::to_owned);
        // The Projects metadata reader may return false for a missing/malformed Git
        // marker or a non-Git directory. A false marker is NOT proof of a primary checkout.
        let linked_marker = if available == Some(true) && !metadata_only && common_hint.is_some() {
            row["is_worktree"].as_bool()
        } else { None };
        let branch = row["branch"].as_str().filter(|v| !v.trim().is_empty())
            .map(|v| text(&json!(v), 160)).filter(|v| !v.is_empty());
        let label = text(&row["project"], 160);
        let mut project = Project::new(if label.is_empty() {root.into()} else {label});
        project.loaded = true;
        project.partial = registry_stale || available != Some(true) || metadata_only || linked_marker.is_none();
        project.checkout_preview = Some(CheckoutPreview {
            available, metadata_only, linked_marker, common_hint, branch, registry_stale,
        });
        projects.insert(root.into(), project);
    }
    Ok((projects, excluded))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ConfigLayer { Present, Missing, Unknown, Nonregular, OverLimit }

impl ConfigLayer {
    fn parse(value: &Value) -> Option<Self> {
        match value.as_str()? {
            "present" => Some(Self::Present),
            "missing" => Some(Self::Missing),
            "unknown" => Some(Self::Unknown),
            "nonregular" => Some(Self::Nonregular),
            "over_limit" => Some(Self::OverLimit),
            _ => None,
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Present => "File marker present; contents not checked",
            Self::Missing => "No checkout-local file observed",
            Self::Unknown => "File metadata unknown",
            Self::Nonregular => "Nonregular or redirected file marker",
            Self::OverLimit => "File exceeds configuration size limit",
        }
    }
}

#[derive(Debug)]
struct ConfigPreview {
    project: ConfigLayer,
    worktree: ConfigLayer,
}

fn config_preview_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("project_config", json!({"root":root,"metadata_preview":true})))
}

fn config_preview(value: &Value, root: &str) -> Option<ConfigPreview> {
    if !catalog_root(root) || value["success"] != true || value["scope"] != "checkout_config_metadata"
        || value["root"].as_str() != Some(root) || value["effective_settings_checked"] != false
        || value.as_object()?.len() != 6 {
        return None;
    }
    Some(ConfigPreview { project: ConfigLayer::parse(&value["project_layer"])?,
                         worktree: ConfigLayer::parse(&value["worktree_layer"])? })
}

#[derive(Debug)]
struct BriefingRow {
    id: String,
    goal: String,
    status: String,
    phase: String,
}

#[derive(Debug)]
struct BriefingPreview {
    known: bool,
    complete: bool,
    more: Option<bool>,
    rows: Vec<BriefingRow>,
}

fn briefing_preview_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("session_briefing", json!({"root":root,"include":["active_tasks"]})))
}

fn briefing_preview(value: &Value, root: &str) -> Option<BriefingPreview> {
    if !catalog_root(root) || value["success"] != true || value["root"].as_str() != Some(root)
        || ["plans","board","board_summary","plan_board"].iter().any(|key| value.get(*key).is_some()) {
        return None;
    }
    let receipt=&value["active_tasks_preview"];
    if receipt["scope"] != "recorded_checkout_tasks" || receipt["limit"].as_u64() != Some(5) {
        return None;
    }
    let known=match receipt["state"].as_str()? { "loaded" => true, "unknown" => false, _ => return None };
    let complete=receipt["complete"].as_bool()?;
    let more=if receipt.get("has_more")?.is_null() { None } else { Some(receipt["has_more"].as_bool()?) };
    let rows=value["active_tasks"].as_array()?;
    if rows.len()>5 || receipt["returned_count"].as_u64()!=Some(rows.len() as u64)
        || (complete && (!known || more!=Some(false)))
        || (more==Some(true) && rows.len()!=5)
        || (!known && (!rows.is_empty() || complete || more.is_some())) {
        return None;
    }
    let mut ids=BTreeSet::new();
    let mut output=Vec::new();
    for row in rows {
        let id=row["task_id"].as_str().filter(|id| catalog_target(root,id,CatalogKind::SessionBriefing))?;
        let status=row["status"].as_str()?;
        if !ids.insert(id) || !matches!(status,"planned"|"active"|"waiting"|"verifying") {
            return None;
        }
        output.push(BriefingRow {id:id.into(),goal:text(&row["goal"],320),
            status:status.into(),phase:text(&row["phase"],100)});
    }
    Some(BriefingPreview {known,complete,more,rows:output})
}

#[derive(Debug)]
struct BoardSectionPreview {
    name: String,
    version: u64,
    timestamp: Value,
}

#[derive(Debug)]
struct BoardTaskPreview {
    id: String,
    status: String,
    checked: u64,
    invalid: u64,
    more: bool,
    complete: bool,
    sections: Vec<BoardSectionPreview>,
}

#[derive(Debug)]
struct BoardPreview {
    checked: u64,
    invalid: u64,
    more: bool,
    complete: bool,
    tasks: Vec<BoardTaskPreview>,
}

fn board_preview_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("task_page",json!({"root":root,"board_metadata_preview":true})))
}

fn board_preview(value: &Value, root: &str) -> Option<BoardPreview> {
    if !catalog_root(root) || value["success"] != true || value["root"].as_str() != Some(root)
        || value["scope"] != "recorded_checkout_board_metadata"
        || value["task_limit"].as_u64()!=Some(5) || value["section_limit"].as_u64()!=Some(3)
        || value.as_object()?.len()!=10 {
        return None;
    }
    let tasks=value["tasks"].as_array()?;
    let checked=value["checked_tasks"].as_u64()?;
    let invalid=value["invalid_tasks"].as_u64()?;
    let more=value["more_tasks"].as_bool()?;
    let complete=value["complete"].as_bool()?;
    if checked>5 || invalid>checked || (tasks.len() as u64).checked_add(invalid)?!=checked
        || (more && checked!=5) {
        return None;
    }
    let mut ids=BTreeSet::new();
    let mut parsed=Vec::new();
    for task in tasks {
        let id=task["task_id"].as_str().filter(|id|catalog_target(root,id,CatalogKind::TaskBlackboard))?;
        let status=task["status"].as_str().filter(|status|!status.is_empty() && status.len()<=64)?;
        if !ids.insert(id) || task.as_object()?.len()!=8 { return None; }
        let rows=task["sections"].as_array()?;
        let checked=task["checked_sections"].as_u64()?;
        let invalid=task["invalid_sections"].as_u64()?;
        let more=task["more_sections"].as_bool()?;
        let complete=task["sections_complete"].as_bool()?;
        if checked>3 || invalid>checked || (rows.len() as u64).checked_add(invalid)?!=checked
            || (more && checked!=3) || complete!=(!more && invalid==0) {
            return None;
        }
        let mut names=BTreeSet::new();
        let mut sections=Vec::new();
        for row in rows {
            let name=row["section"].as_str().filter(|name| !name.is_empty() && name.trim()==*name
                && name.chars().count()<=200 && !name.chars().any(|ch|ch.is_control()))?;
            let version=row["version"].as_u64().filter(|v|*v>0)?;
            let timestamp=row["timestamp"].as_f64().filter(|v|v.is_finite() && *v>0.0)?;
            if !names.insert(name) || row.as_object()?.len()!=3 { return None; }
            sections.push(BoardSectionPreview {name:text(&json!(name),200),version,timestamp:json!(timestamp)});
        }
        parsed.push(BoardTaskPreview {id:id.into(),status:status.into(),checked,invalid,more,complete,sections});
    }
    if complete!=(!more && invalid==0 && parsed.iter().all(|task|task.complete)) { return None; }
    Some(BoardPreview {checked,invalid,more,complete,tasks:parsed})
}

#[derive(Debug)]
struct EventMark {
    sequence: u64,
    kind: String,
    timestamp: Value,
}

#[derive(Debug)]
struct EventTaskPreview {
    id: String,
    status: String,
    more_proven: bool,
    events: Vec<EventMark>,
}

#[derive(Debug)]
struct EventPreview {
    checked: u64,
    invalid: u64,
    more: bool,
    task_sample_complete: bool,
    tasks: Vec<EventTaskPreview>,
}

fn event_metadata_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("task_page",json!({"root":root,"event_metadata_preview":true})))
}

fn event_metadata_preview(value: &Value, root: &str) -> Option<EventPreview> {
    if !catalog_root(root) || value["success"] != true || value["root"].as_str()!=Some(root)
        || value["scope"]!="recorded_checkout_event_metadata" || value["task_limit"].as_u64()!=Some(5)
        || value["event_scan_limit"].as_u64()!=Some(10) || value["event_limit"].as_u64()!=Some(3)
        || value.as_object()?.len()!=11 {
        return None;
    }
    let tasks=value["tasks"].as_array()?;
    let checked=value["checked_tasks"].as_u64()?;
    let invalid=value["invalid_tasks"].as_u64()?;
    let more=value["more_tasks"].as_bool()?;
    let task_sample_complete=value["task_sample_complete"].as_bool()?;
    if checked>5 || invalid>checked || (tasks.len() as u64).checked_add(invalid)?!=checked
        || (more && checked!=5) || task_sample_complete!=(!more && invalid==0) {
        return None;
    }
    let mut ids=BTreeSet::new();
    let mut parsed=Vec::new();
    for task in tasks {
        let id=task["task_id"].as_str().filter(|id|catalog_target(root,id,CatalogKind::Tasks))?;
        let status=task["status"].as_str().filter(|v|!v.is_empty() && v.len()<=64)?;
        let rows=task["events"].as_array()?;
        let more_proven=task["more_proven_in_sample"].as_bool()?;
        if !ids.insert(id) || task.as_object()?.len()!=5 || rows.len()>3
            || (more_proven && rows.len()!=3) || (!rows.is_empty() && !catalog_target(root,id,CatalogKind::AgentEventStream)) {
            return None;
        }
        let mut previous=None;
        let mut events=Vec::new();
        for row in rows {
            let sequence=row["sequence"].as_u64().filter(|v|*v>0)?;
            let kind=row["kind"].as_str().filter(|v|matches!(*v,"task.created"|"task.checkpointed"))?;
            let timestamp=row["created_at"].as_f64().filter(|v|v.is_finite() && *v>0.0)?;
            if row.as_object()?.len()!=3 || previous.is_some_and(|last|last<=sequence) { return None; }
            previous=Some(sequence);
            events.push(EventMark {sequence,kind:kind.into(),timestamp:json!(timestamp)});
        }
        parsed.push(EventTaskPreview {id:id.into(),status:status.into(),more_proven,events});
    }
    Some(EventPreview {checked,invalid,more,task_sample_complete,tasks:parsed})
}

#[derive(Debug)]
struct GitObservation {
    observed_at: Value,
    head: Option<String>,
    initial: bool,
    dirty: bool,
    changed_paths: Option<u64>,
    truncated: bool,
}

#[derive(Debug)]
enum ChangePreview { Unknown, Observed(GitObservation) }

fn cached_changes_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("read",json!({
        "view":"Changes & commits","root":root,"cached_git_metadata":true})))
}

fn cached_changes_preview(value: &Value, root: &str) -> Option<ChangePreview> {
    if !catalog_root(root) || value["success"] != true || value["root"].as_str()!=Some(root)
        || value["scope"]!="recorded_root_git_observation" || value["current_state_checked"]!=false
        || value.as_object()?.len()!=11 {
        return None;
    }
    for key in ["observed_at","head","head_state","dirty","changed_paths","fingerprint_truncated"] {
        value.get(key)?;
    }
    if value["state"]=="unknown" {
        return (value["head_state"]=="unknown" && ["observed_at","head","dirty","changed_paths","fingerprint_truncated"]
            .iter().all(|key|value[*key].is_null())).then_some(ChangePreview::Unknown);
    }
    if value["state"]!="observed" { return None; }
    let timestamp=value["observed_at"].as_f64().filter(|v|v.is_finite() && *v>0.0)?;
    let (head,initial)=match value["head_state"].as_str()? {
        "known" => (Some(value["head"].as_str().filter(|head|matches!(head.len(),40|64)
            && head.bytes().all(|ch|ch.is_ascii_digit() || (b'a'..=b'f').contains(&ch)))?.into()),false),
        "initial" if value["head"].is_null() => (None,true),
        _=>return None,
    };
    let dirty=value["dirty"].as_bool()?;
    let changed_paths=if value["changed_paths"].is_null() { None } else {Some(value["changed_paths"].as_u64()?)};
    if (!dirty && changed_paths!=Some(0)) || (dirty && changed_paths==Some(0)) { return None; }
    let truncated=value["fingerprint_truncated"].as_bool()?;
    Some(ChangePreview::Observed(GitObservation {observed_at:json!(timestamp),head,initial,dirty,changed_paths,truncated}))
}

#[derive(Debug)]
struct DeclarationRow { id:String, layer:String }

#[derive(Debug)]
struct DeclarationKind {
    kind:String, state:String, checked:u64, invalid:u64, capped:bool, deferred:bool,
    complete:bool, rows:Vec<DeclarationRow>,
}

#[derive(Debug)]
struct BusinessDeclarationSample {
    records:u64, review_markers_recorded:u64, complete:bool,
}

#[derive(Debug)]
struct KnowledgePreview {
    initialized:bool, mode:Option<String>, checked:u64, invalid:u64,
    complete:bool, kinds:Vec<DeclarationKind>, business:Option<BusinessDeclarationSample>,
}

fn knowledge_metadata_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("read",json!({
        "view":"Knowledge","root":root,"knowledge_metadata_preview":true})))
}

fn declaration_kind_label(kind: &str) -> Option<&'static str> {
    Some(match kind {
        "requirement"=>"Requirements","process"=>"Processes","entity"=>"Entities","feature"=>"Features",
        "business_rule"=>"Business rules","observation"=>"Observations","integration"=>"Integrations",
        "glossary"=>"Glossary","runbook"=>"Runbooks","finding"=>"Findings","review"=>"Reviews",
        _=>return None,
    })
}

fn declaration_layer_label(layer:&str)->Option<&'static str> {
    Some(match layer {"intended"=>"Intended declaration","observed"=>"Observed declaration",
        "interpretation"=>"Interpretation declaration",_=>return None})
}

fn knowledge_metadata_preview(value: &Value, root: &str) -> Option<KnowledgePreview> {
    if !catalog_root(root) || value["success"]!=true || value["root"].as_str()!=Some(root)
        || value["scope"]!="declared_knowledge_metadata" || value["record_limit"].as_u64()!=Some(12)
        || value["kind_limit"].as_u64()!=Some(2) || value.as_object()?.len()!=13 {
        return None;
    }
    let kinds=value["kinds"].as_array()?;
    let checked=value["checked_records"].as_u64()?;
    let invalid=value["invalid_records"].as_u64()?;
    let complete=value["complete"].as_bool()?;
    if checked>12 || invalid>checked { return None; }
    if value["state"]=="not_initialized" {
        return (value["project_id"].is_null() && value["mode"].is_null() && kinds.is_empty()
            && value.get("business_declaration_sample").is_some_and(Value::is_null)
            && checked==0 && invalid==0 && !complete).then_some(KnowledgePreview {
                initialized:false,mode:None,checked,invalid,complete,kinds:Vec::new(),business:None});
    }
    if value["state"]!="available" || canonical_project_id(&value["project_id"]).is_none() || kinds.len()!=11 {
        return None;
    }
    let mode=value["mode"].as_str().filter(|v|matches!(*v,"shared"|"review_only"|"read_only"))?;
    let mut names=BTreeSet::new();
    let mut parsed=Vec::new();
    for group in kinds {
        let kind=group["kind"].as_str()?;
        declaration_kind_label(kind)?;
        let state=group["state"].as_str().filter(|v|matches!(*v,"available"|"missing"|"unknown"))?;
        let checked=group["checked"].as_u64()?;
        let invalid=group["invalid"].as_u64()?;
        let capped=group["capped"].as_bool()?;
        let deferred=group["deferred"].as_bool()?;
        let complete=group["complete"].as_bool()?;
        let rows=group["records"].as_array()?;
        if !names.insert(kind) || group.as_object()?.len()!=8 || checked>2 || invalid>checked
            || (rows.len() as u64).checked_add(invalid)?!=checked
            || (state!="available" && (checked!=0 || capped || deferred))
            || complete!=(state!="unknown" && !capped && !deferred && invalid==0) {
            return None;
        }
        let mut ids=BTreeSet::new();
        let mut records=Vec::new();
        for row in rows {
            let id=row["record_id"].as_str().filter(|id|!id.is_empty() && id.len()<=96
                && id.as_bytes()[0].is_ascii_lowercase() && !id.ends_with('.')
                && id.bytes().all(|ch|ch.is_ascii_lowercase() || ch.is_ascii_digit() || matches!(ch,b'_'|b'.'|b'-')))?;
            let layer=row["layer"].as_str()?;
            declaration_layer_label(layer)?;
            if !ids.insert(id) || row.as_object()?.len()!=2 { return None; }
            records.push(DeclarationRow {id:id.into(),layer:layer.into()});
        }
        parsed.push(DeclarationKind {kind:kind.into(),state:state.into(),checked,invalid,capped,deferred,complete,rows:records});
    }
    if checked!=parsed.iter().map(|kind|kind.checked).sum::<u64>()
        || invalid!=parsed.iter().map(|kind|kind.invalid).sum::<u64>()
        || complete!=parsed.iter().all(|kind|kind.complete) { return None; }
    let sample=&value["business_declaration_sample"];
    if sample.as_object()?.len()!=3 { return None; }
    let records=sample["records"].as_u64()?;
    let review_markers_recorded=sample["review_markers_recorded"].as_u64()?;
    let business_complete=sample["complete"].as_bool()?;
    // The six canonical kinds are business declarations; only the backend
    // can classify observations by domain without exposing their contents.
    let mut minimum=0u64;
    let mut observation_count=0u64;
    let mut expected_business_complete=true;
    for kind in &parsed {
        match kind.kind.as_str() {
            "requirement"|"process"|"entity"|"feature"|"business_rule"|"integration" => {
                minimum+=kind.rows.len() as u64;
                expected_business_complete &= kind.complete;
            }
            "observation" => {
                observation_count=kind.rows.len() as u64;
                expected_business_complete &= kind.complete;
            }
            _=>{}
        }
    }
    if records<minimum || records>minimum+observation_count || review_markers_recorded>records
        || business_complete!=expected_business_complete { return None; }
    Some(KnowledgePreview {initialized:true,mode:Some(mode.into()),checked,invalid,complete,kinds:parsed,
        business:Some(BusinessDeclarationSample {records,review_markers_recorded,complete:business_complete})})
}

#[derive(Debug)]
struct ProcessMark {
    id:String, started_at:Value, expires_at:Value, cleanup:String,
}

#[derive(Debug)]
struct ProcessTaskPreview {
    id:String, status:String, more_proven:bool, processes:Vec<ProcessMark>,
}

#[derive(Debug)]
struct ManagedPreview {
    checked:u64, invalid:u64, more:bool, task_sample_complete:bool,
    registry_observed:bool, registry_sample_limited:bool, tasks:Vec<ProcessTaskPreview>,
}

fn managed_metadata_request(root: &str) -> Option<Value> {
    catalog_root(root).then(|| request("task_page",json!({
        "root":root,"managed_process_metadata_preview":true})))
}

fn managed_metadata_preview(value: &Value, root: &str) -> Option<ManagedPreview> {
    if !catalog_root(root) || value["success"]!=true || value["root"].as_str()!=Some(root)
        || value["scope"]!="recorded_checkout_process_metadata" || value["live_status_checked"]!=false
        || value["task_limit"].as_u64()!=Some(5) || value["process_limit"].as_u64()!=Some(3)
        || value["registry_scan_limit"].as_u64()!=Some(128) || value.as_object()?.len()!=14 {
        return None;
    }
    let tasks=value["tasks"].as_array()?;
    let checked=value["checked_tasks"].as_u64()?;
    let invalid=value["invalid_tasks"].as_u64()?;
    let more=value["more_tasks"].as_bool()?;
    let task_sample_complete=value["task_sample_complete"].as_bool()?;
    let registry_observed=value["registry_observed"].as_bool()?;
    let registry_sample_limited=value["registry_sample_limited"].as_bool()?;
    if checked>5 || invalid>checked || (tasks.len() as u64).checked_add(invalid)?!=checked
        || (more && checked!=5) || task_sample_complete!=(!more && invalid==0)
        || (registry_sample_limited && !registry_observed) { return None; }
    let mut ids=BTreeSet::new();
    let mut daemon_ids=BTreeSet::new();
    let mut parsed=Vec::new();
    for task in tasks {
        let id=task["task_id"].as_str().filter(|id|catalog_target(root,id,CatalogKind::ManagedProcesses))?;
        let status=task["status"].as_str().filter(|v|!v.is_empty() && v.len()<=64)?;
        let rows=task["processes"].as_array()?;
        let more_proven=task["more_proven_in_sample"].as_bool()?;
        if !ids.insert(id) || task.as_object()?.len()!=4 || rows.len()>3
            || (more_proven && rows.len()!=3) || (!registry_observed && !rows.is_empty()) {
            return None;
        }
        let mut processes=Vec::new();
        for row in rows {
            let daemon_id=row["daemon_id"].as_str().filter(|v|v.len()==36 && v.starts_with("dmn_")
                && v.as_bytes()[4..].iter().all(|ch|ch.is_ascii_digit() || (b'a'..=b'f').contains(ch)))?;
            let started=row["started_at"].as_f64().filter(|v|v.is_finite() && *v>0.0)?;
            let expires=row["expires_at"].as_f64().filter(|v|v.is_finite() && *v>=started)?;
            let cleanup=row["recorded_cleanup"].as_str().filter(|v|matches!(*v,"confirmed"|"unconfirmed"|"not_measured"))?;
            if !daemon_ids.insert(daemon_id) || row.as_object()?.len()!=4 { return None; }
            processes.push(ProcessMark {id:daemon_id.into(),started_at:json!(started),expires_at:json!(expires),cleanup:cleanup.into()});
        }
        parsed.push(ProcessTaskPreview {id:id.into(),status:status.into(),more_proven,processes});
    }
    Some(ManagedPreview {checked,invalid,more,task_sample_complete,registry_observed,registry_sample_limited,tasks:parsed})
}

#[derive(Debug)]
struct Project {
    label: String,
    rows: Vec<TaskRow>,
    incident_preview: Option<IncidentPreview>,
    lease_preview: Option<LeasePreview>,
    checkout_preview: Option<CheckoutPreview>,
    config_preview: Option<ConfigPreview>,
    briefing_preview: Option<BriefingPreview>,
    board_preview: Option<BoardPreview>,
    event_preview: Option<EventPreview>,
    change_preview: Option<ChangePreview>,
    knowledge_preview: Option<KnowledgePreview>,
    managed_preview: Option<ManagedPreview>,
    window_start: i64,
    next: i64,
    more: bool,
    partial: bool,
    loaded: bool,
    total: Option<u64>,
    active: Option<u64>,
    error: Option<String>,
}

fn observed_project_task_counts(projects: &BTreeMap<String, Project>) -> [(Option<u64>, usize); 2] {
    // These are sums of observed repository counts, not a deduplicated
    // universe of tasks. Each field has its own coverage.
    let mut result: [(Option<u64>, usize); 2] = [(None, 0), (None, 0)];
    for (root, project) in projects {
        if !catalog_root(root) || !project.loaded || project.error.is_some() {
            continue;
        }
        for (aggregate, value) in result.iter_mut().zip([project.total, project.active]) {
            if let Some(value) = value {
                aggregate.0 = if aggregate.1 == 0 { Some(value) }
                    else { aggregate.0.and_then(|total| total.checked_add(value)) };
                aggregate.1 += 1;
            }
        }
    }
    result
}

impl Project {
    fn new(label: String) -> Self {
        Self {
            label,
            rows: Vec::new(),
            incident_preview: None,
            lease_preview: None,
            checkout_preview: None,
            config_preview: None,
            briefing_preview: None,
            board_preview: None,
            event_preview: None,
            change_preview: None,
            knowledge_preview: None,
            managed_preview: None,
            window_start: 0,
            next: 0,
            more: false,
            partial: false,
            loaded: false,
            total: None,
            active: None,
            error: None,
        }
    }

    fn adopt(&mut self, page: Page, offset: i64) {
        let replace = offset < self.window_start || (offset == self.next && self.rows.len() + page.rows.len() > MAX_ROWS);
        if (!replace && offset != self.next)
            || (!replace && page
                .rows
                .iter()
                .any(|row| self.rows.iter().any(|old| old.id == row.id)))
        {
            self.error =
                Some("Task page overlaps or no longer matches the loaded inventory.".to_owned());
            self.partial = true;
            self.more = false;
            return;
        }
        if replace {
            self.rows.clear();
            self.window_start = offset;
            self.partial = false;
        }
        self.rows.extend(page.rows);
        self.next = page.next;
        self.more = page.more;
        self.partial |= page.partial;
        self.total = page.total;
        self.active = page.active;
        self.loaded = true;
        self.error = None;
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Job {
    Inventory,
    CheckoutInventory,
    Page { root: String, offset: i64 },
    IncidentPreview { root: String },
    LeasePreview { root: String },
    ConfigPreview { root: String },
    BriefingPreview { root: String },
    BoardPreview { root: String },
    EventPreview { root: String },
    ChangePreview { root: String },
    KnowledgePreview { root: String },
    ManagedPreview { root: String },
}

struct Running {
    key: Key,
    job: Job,
    receiver: mpsc::Receiver<Result<Value, String>>,
}

// Coverage belongs to the exact authorized, assembled registry receipt, not
// to the visible/available row count or a retained local snapshot.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct RegistryCoverage {
    registered: u64,
    invalid: u64,
}

fn registry_coverage(value: &Value) -> Option<RegistryCoverage> {
    if value["success"] != true || value["scope"] != "all_projects"
        || value["summary_scope"] != "assembled"
        || value["revision_scope"] != "authorized_registered_roots"
        || value["offset"].as_u64() != Some(0) || !value.get("next_offset")?.is_null()
        || records::preprocessing_status_stale(value) || value["stale"] == true
        || value["desktop_read_source"] == "local_registry_hub_unavailable"
    {
        return None;
    }
    let revision = value["inventory_revision"].as_str()?;
    if revision.len() != 64 || !revision.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
        return None;
    }
    let total = value["total_projects"].as_u64()?;
    let registered = value["registered_count"].as_u64()?;
    let invalid = value["invalid_count"].as_u64()?;
    (total == value["projects"].as_array()?.len() as u64
        && total.checked_add(invalid) == Some(registered))
        .then_some(RegistryCoverage { registered, invalid })
}

pub(super) fn registered_inventory_invalid_count(value: &Value) -> Option<u64> {
    registry_coverage(value).map(|coverage| coverage.invalid)
}

fn empty_registry_label(coverage: Option<RegistryCoverage>) -> &'static str {
    match coverage {
        Some(RegistryCoverage { registered: 0, .. }) => "No registered projects.",
        Some(RegistryCoverage { registered, invalid }) if registered == invalid =>
            "No valid project registrations.",
        _ => "No project rows loaded.",
    }
}

#[derive(Default)]
pub(super) struct State {
    key: Option<Key>,
    query: String,
    status: String,
    applied_query: String,
    applied_status: String,
    requested_query: String,
    requested_status: String,
    projects: BTreeMap<String, Project>,
    excluded: Vec<(String, &'static str)>,
    queue: VecDeque<Job>,
    running: Option<Running>,
    attempted: bool,
    inventory_loaded: bool,
    registry_coverage: Option<RegistryCoverage>,
    inventory_error: Option<String>,
    cancelled: bool,
}

fn text(value: &Value, limit: usize) -> String {
    let sanitized = inspector::sanitized_record(value);
    sanitized
        .as_str()
        .unwrap_or_default()
        .chars()
        .take(limit)
        .collect()
}

fn safe_error(error: &str) -> String {
    feedback::Failure::new("Tasks", error).detail().to_owned()
}

fn inventory(
    value: &Value,
) -> Result<(BTreeMap<String, Project>, Vec<(String, &'static str)>), &'static str> {
    if !inventory_prefetch::valid_inventory("Projects", value) || value["stale"] == true {
        return Err("Project inventory unavailable or stale.");
    }
    let mut projects = BTreeMap::new();
    let mut excluded = Vec::new();
    let mut seen = BTreeSet::new();
    for row in value["projects"].as_array().expect("validated inventory") {
        let root = row["root"].as_str().filter(|root| !root.trim().is_empty());
        let display = root
            .map(str::to_owned)
            .unwrap_or_else(|| text(&row["project"], 160));
        let reason = match (
            root,
            row["root_available"].as_bool(),
            row["content_state"].as_str(),
            row["status"].as_str(),
        ) {
            (None, _, _, _) => Some("Missing root identity"),
            (Some(root), _, _, _) if !seen.insert(root.to_owned()) => {
                Some("Duplicate registered root")
            }
            (_, _, Some("metadata_only_alias"), _) => Some("Metadata only"),
            (_, Some(false), _, _) | (_, _, _, Some("missing")) => Some("Missing folder"),
            (_, Some(true), Some("indexed" | "empty" | "pending"), status)
                if status != Some("unavailable") =>
            {
                None
            }
            _ => Some("Availability not confirmed"),
        };
        if let Some(reason) = reason {
            excluded.push((display, reason));
        } else if let Some(root) = root {
            let label = text(&row["project"], 160);
            projects.insert(
                root.to_owned(),
                Project::new(if label.is_empty() {
                    root.to_owned()
                } else {
                    label
                }),
            );
        }
    }
    Ok((projects, excluded))
}

pub(super) fn registered_inventory(
    value: &Value,
) -> Result<(BTreeMap<String, String>, Vec<(String, &'static str)>), &'static str> {
    inventory(value).map(|(projects, excluded)| {
        (
            projects
                .into_iter()
                .map(|(root, project)| (root, project.label))
                .collect(),
            excluded,
        )
    })
}

fn page(value: &Value, root: &str, offset: i64) -> Result<Page, &'static str> {
    if value["success"] != true
        || value["root"].as_str() != Some(root)
        || value["offset"].as_i64() != Some(offset)
        || value["limit"].as_i64() != Some(PAGE)
    {
        return Err("Task page scope not confirmed.");
    }
    let rows = value["tasks"]
        .as_array()
        .filter(|rows| rows.len() <= PAGE as usize)
        .ok_or("Malformed task page.")?;
    let next = value["next_offset"]
        .as_i64()
        .filter(|next| *next >= offset && *next <= i32::MAX as i64)
        .ok_or("Invalid task continuation.")?;
    let more = value["has_more"]
        .as_bool()
        .ok_or("Unknown task continuation.")?;
    let partial = value["query_truncated"].as_bool().unwrap_or(true)
        || ((more || !rows.is_empty()) && next == offset);
    let mut ids = BTreeSet::new();
    let mut result = Vec::new();
    for row in rows {
        let id = row["task_id"]
            .as_str()
            .filter(|id| !id.is_empty() && id.len() <= 1024)
            .ok_or("Missing task identity.")?;
        if row["repo_root"].as_str() != Some(root) || !ids.insert(id) {
            return Err("Duplicate or foreign task identity.");
        }
        result.push(TaskRow {
            id: id.into(),
            status: text(&row["status"], 64),
            goal: text(&row["contract"]["goal"], 320),
            next_action: text(&row["checkpoint"]["next_action"], 240),
            owner: text(&row["owner"], 160),
            updated_at: if row["updated_at"].as_f64().is_some_and(|value| value.is_finite() && value > 0.0) {
                row["updated_at"].clone()
            } else {
                Value::Null
            },
            phase: text(&row["checkpoint"]["phase"], 100),
            blocker_count: recorded_blocker_count(row),
            execution_contract: recorded_execution_contract(row),
            stale: row["stale"].as_bool(),
        });
    }
    let counts = value["count_scope"].as_str() == Some("repository");
    let total = counts.then(|| value["total_count"].as_u64()).flatten();
    let active = counts.then(|| value["active_count"].as_u64()).flatten();
    // An active state is a subset of the recorded total. Neither count
    // can be treated as authoritative when a receipt contradicts itself.
    let (total, active) = match (total, active) {
        (Some(t), Some(a)) if a > t => (None, None),
        observed => observed,
    };
    Ok(Page {
        rows: result,
        next,
        more: more && next > offset,
        partial,
        total,
        active,
    })
}

impl State {
    pub(super) fn sync(&mut self, key: Option<Key>) {
        if self.key == key {
            return;
        }
        // A dispatched read cannot be undone. Keep its receiver until terminal;
        // never adopt its stale results or dispatch the rest of that batch.
        self.key = key;
        self.queue.clear();
        self.projects.clear();
        self.excluded.clear();
        self.attempted = false;
        self.inventory_loaded = false;
        self.registry_coverage = None;
        self.inventory_error = None;
        self.cancelled = false;
    }

    fn busy(&self) -> bool {
        self.running.is_some() || !self.queue.is_empty()
    }

    fn current_registry_coverage(&self, service_online: bool) -> Option<RegistryCoverage> {
        if !self.inventory_loaded || !service_online || self.inventory_error.is_some() {
            return None;
        }
        self.registry_coverage
    }

    fn start(&mut self) {
        if self.key.is_none() || self.busy() {
            return;
        }
        self.inventory_error = None;
        // A refresh retains rows until the new inventory arrives, but their
        // previous registration count cannot prove current registry coverage.
        self.registry_coverage = None;
        self.cancelled = false;
        self.attempted = true;
        self.requested_query = self.query.trim().to_owned();
        self.requested_status.clone_from(&self.status);
        self.queue.push_back(Job::Inventory);
    }

    fn cancel(&mut self) {
        self.queue.clear();
        self.cancelled = true;
    }

    fn dirty_filter(&self) -> bool {
        self.query.trim() != self.applied_query || self.status != self.applied_status
    }

    fn accept(&mut self, job: Job, result: Result<Value, String>) {
        match job {
            Job::CheckoutInventory => {
                if self.cancelled { return; }
                match result.and_then(|value| {
                    let coverage = registry_coverage(&value);
                    checkout_inventory(&value).map(|(projects, excluded)| (projects, excluded, coverage)).map_err(str::to_owned)
                }) {
                    Ok((projects, excluded, coverage)) => {
                        self.registry_coverage = coverage;
                        self.applied_query.clone_from(&self.requested_query);
                        self.applied_status.clone_from(&self.requested_status);
                        self.projects = projects;
                        self.excluded = excluded;
                        self.inventory_loaded = true;
                        // Registry metadata only: no per-root Git worktree commands.
                    }
                    Err(error) => self.inventory_error = Some(safe_error(&error)),
                }
            }
            Job::Inventory => {
                if self.cancelled { return; }
                match result.and_then(|value| {
                    let coverage = registry_coverage(&value);
                    inventory(&value).map(|(projects, excluded)| (projects, excluded, coverage)).map_err(str::to_owned)
                }) {
                    Ok((projects, excluded, coverage)) => {
                        self.registry_coverage = coverage;
                        self.applied_query.clone_from(&self.requested_query);
                        self.applied_status.clone_from(&self.requested_status);
                        self.projects = projects;
                        self.excluded = excluded;
                        self.inventory_loaded = true;
                        if !self.cancelled {
                            self.queue.extend(
                                self.projects
                                    .keys()
                                    .cloned()
                                    .map(|root| Job::Page { root, offset: 0 }),
                            );
                        }
                    }
                    Err(error) => self.inventory_error = Some(safe_error(&error)),
                }
            }
            Job::ManagedPreview { root } => {
                if let Some(project)=self.projects.get_mut(&root) {
                    match result.and_then(|value| managed_metadata_preview(&value,&root)
                        .ok_or_else(|| "Recorded process metadata scope or coverage not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial=!preview.task_sample_complete || !preview.registry_observed || preview.registry_sample_limited;
                            project.loaded=true;
                            project.more=false;
                            project.managed_preview=Some(preview);
                            project.error=None;
                        }
                        Err(error)=>project.error=Some(safe_error(&error)),
                    }
                }
            }
            Job::KnowledgePreview { root } => {
                if let Some(project)=self.projects.get_mut(&root) {
                    match result.and_then(|value| knowledge_metadata_preview(&value,&root)
                        .ok_or_else(|| "Declaration metadata scope or coverage not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial=!preview.complete;
                            project.loaded=true;
                            project.more=false;
                            project.knowledge_preview=Some(preview);
                            project.error=None;
                        }
                        Err(error)=>project.error=Some(safe_error(&error)),
                    }
                }
            }
            Job::ChangePreview { root } => {
                if let Some(project)=self.projects.get_mut(&root) {
                    match result.and_then(|value| cached_changes_preview(&value,&root)
                        .ok_or_else(|| "Cached Git observation scope or shape not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial=matches!(&preview,ChangePreview::Unknown);
                            project.loaded=true;
                            project.more=false;
                            project.change_preview=Some(preview);
                            project.error=None;
                        }
                        Err(error)=>project.error=Some(safe_error(&error)),
                    }
                }
            }
            Job::EventPreview { root } => {
                if let Some(project)=self.projects.get_mut(&root) {
                    match result.and_then(|value| event_metadata_preview(&value,&root)
                        .ok_or_else(|| "Task event metadata scope or coverage not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial=!preview.task_sample_complete;
                            project.loaded=true;
                            project.more=false;
                            project.event_preview=Some(preview);
                            project.error=None;
                        }
                        Err(error)=>project.error=Some(safe_error(&error)),
                    }
                }
            }
            Job::BoardPreview { root } => {
                if let Some(project)=self.projects.get_mut(&root) {
                    match result.and_then(|value| board_preview(&value,&root)
                        .ok_or_else(|| "Task board metadata scope or coverage not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial=!preview.complete;
                            project.loaded=true;
                            project.more=false;
                            project.board_preview=Some(preview);
                            project.error=None;
                        }
                        Err(error)=>project.error=Some(safe_error(&error)),
                    }
                }
            }
            Job::BriefingPreview { root } => {
                if let Some(project)=self.projects.get_mut(&root) {
                    match result.and_then(|value| briefing_preview(&value,&root)
                        .ok_or_else(|| "Active-task briefing metadata scope or shape not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial=!preview.complete;
                            project.loaded=true;
                            project.more=false;
                            project.briefing_preview=Some(preview);
                            project.error=None;
                        }
                        Err(error)=>project.error=Some(safe_error(&error)),
                    }
                }
            }
            Job::ConfigPreview { root } => {
                if let Some(project) = self.projects.get_mut(&root) {
                    match result.and_then(|value| config_preview(&value, &root)
                        .ok_or_else(|| "Project configuration metadata scope or shape not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial = preview.project == ConfigLayer::Unknown || preview.worktree == ConfigLayer::Unknown;
                            project.loaded = true;
                            project.more = false;
                            project.config_preview = Some(preview);
                            project.error = None;
                        }
                        Err(error) => project.error = Some(safe_error(&error)),
                    }
                }
            }
            Job::LeasePreview { root } => {
                if let Some(project) = self.projects.get_mut(&root) {
                    match result.and_then(|value| lease_preview(&value, &root)
                        .ok_or_else(|| "Physical lease preview scope or coverage not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial = !preview.complete;
                            project.loaded = true;
                            project.more = false;
                            project.lease_preview = Some(preview);
                            project.error = None;
                        }
                        Err(error) => project.error = Some(safe_error(&error)),
                    }
                }
            }
            Job::IncidentPreview { root } => {
                if let Some(project) = self.projects.get_mut(&root) {
                    match result.and_then(|value| incident_preview(&value, &root)
                        .ok_or_else(|| "Incident preview scope or coverage not confirmed.".to_owned())) {
                        Ok(preview) => {
                            project.partial = !preview.complete;
                            project.loaded = true;
                            project.more = false;
                            project.incident_preview = Some(preview);
                            project.error = None;
                        }
                        Err(error) => project.error = Some(safe_error(&error)),
                    }
                }
            }
            Job::Page { root, offset } => {
                if let Some(project) = self.projects.get_mut(&root) {
                    match result
                        .and_then(|value| page(&value, &root, offset).map_err(str::to_owned))
                    {
                        Ok(page) => project.adopt(page, offset),
                        Err(error) => project.error = Some(safe_error(&error)),
                    }
                }
            }
        }
    }

    fn receive(&mut self) {
        let Some(running) = self.running.as_ref() else {
            return;
        };
        let result = match running.receiver.try_recv() {
            Ok(result) => result,
            Err(mpsc::TryRecvError::Empty) => return,
            Err(mpsc::TryRecvError::Disconnected) => {
                Err("Task inventory read ended unexpectedly.".to_owned())
            }
        };
        let running = self.running.take().expect("pending read");
        if self.key == Some(running.key) {
            self.accept(running.job, result);
        }
    }

    fn dispatch(&mut self, install: Install, ctx: &egui::Context, kind: CatalogKind) {
        if self.running.is_some() || self.cancelled {
            return;
        }
        let Some(key) = self.key else {
            return;
        };
        let Some(job) = self.queue.pop_front() else {
            return;
        };
        let job = match job {
            Job::Inventory if kind == CatalogKind::Worktrees => Job::CheckoutInventory,
            Job::Page { root, offset: 0 } if kind == CatalogKind::Incidents => Job::IncidentPreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::FileLeases => Job::LeasePreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::ProjectConfig => Job::ConfigPreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::SessionBriefing => Job::BriefingPreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::TaskBlackboard => Job::BoardPreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::AgentEventStream => Job::EventPreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::Changes => Job::ChangePreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::Knowledge => Job::KnowledgePreview { root },
            Job::Page { root, offset: 0 } if kind == CatalogKind::ManagedProcesses => Job::ManagedPreview { root },
            other => other,
        };
        let payload = match &job {
            Job::Inventory | Job::CheckoutInventory => Some(view_request("Projects", "", "")),
            Job::IncidentPreview { root } => incident_preview_request(root),
            Job::LeasePreview { root } => lease_preview_request(root),
            Job::ConfigPreview { root } => config_preview_request(root),
            Job::BriefingPreview { root } => briefing_preview_request(root),
            Job::BoardPreview { root } => board_preview_request(root),
            Job::EventPreview { root } => event_metadata_request(root),
            Job::ChangePreview { root } => cached_changes_request(root),
            Job::KnowledgePreview { root } => knowledge_metadata_request(root),
            Job::ManagedPreview { root } => managed_metadata_request(root),
            Job::Page { root, offset } => catalog_page_request(
                root, *offset, &self.applied_status, &self.applied_query, kind,
            ),
        };
        let Some(payload) = payload else {
            self.accept(job, Err("Project root identity is not absolute.".into()));
            ctx.request_repaint();
            return;
        };
        let (sender, receiver) = mpsc::channel();
        self.running = Some(Running { key, job, receiver });
        let ctx = ctx.clone();
        thread::spawn(move || {
            let _ = sender.send(install.call(&payload, |_| {}));
            ctx.request_repaint();
        });
    }

    fn more(&mut self, root: &str) {
        if self.busy() || self.dirty_filter() || self.inventory_error.is_some() {
            return;
        }
        let Some(project) = self.projects.get(root) else {
            return;
        };
        if project.loaded && !project.more {
            return;
        }
        self.cancelled = false;
        self.queue.push_back(Job::Page {
            root: root.into(),
            offset: project.next,
        });
    }

    fn previous(&mut self, root: &str) {
        if self.busy() || self.dirty_filter() || self.inventory_error.is_some() { return; }
        let Some(project) = self.projects.get(root) else { return; };
        if project.window_start == 0 { return; }
        self.cancelled = false;
        self.queue.push_back(Job::Page {
            root: root.into(), offset: (project.window_start - PAGE).max(0),
        });
    }
}

pub(super) fn briefing_incomplete_label(locale: crate::settings::Locale) -> &'static str {
    translations::text(locale, "Active-task preview incomplete.")
}

fn global_tasks_exclusion_label(locale: crate::settings::Locale, reason: &'static str) -> &'static str {
    let display = match reason {
        "Missing root identity" => "Project path missing",
        "Duplicate registered root" => "Duplicate project path",
        "Batch limit; open project separately" => "Batch limit. Open project separately.",
        _ => reason,
    };
    translations::text(locale, display)
}

fn global_tasks_load_label(attempted: bool, filters_changed: bool) -> &'static str {
    if filters_changed {
        "Search all projects"
    } else if attempted {
        "Refresh"
    } else {
        "Load tasks"
    }
}

impl Desktop {
    fn global_tasks_key(&self) -> Option<Key> {
        (catalog_view(self.current()) && self.repo.trim().is_empty())
            .then_some((self.scope_id, self.view_id))
    }

    fn global_tasks_allowed(&self) -> bool {
        self.service == Some(true)
            && self.can_edit_context()
            && self.operations.is_empty()
            && !self.inventory_prefetch_pending()
    }

    pub(super) fn poll_global_tasks(&mut self, ctx: &egui::Context) {
        let key = self.global_tasks_key();
        self.global_tasks.sync(key);
        self.global_tasks.receive();
        #[cfg(test)]
        if self.test_transport.is_some() {
            return;
        }
        if key.is_some() && self.global_tasks_allowed() {
            if !self.global_tasks.attempted && !self.global_tasks.busy() {
                self.global_tasks.start();
            }
            if let Some(kind) = catalog_kind(self.current()) {
                self.global_tasks.dispatch(self.install.clone(), ctx, kind);
            }
        }
    }

    pub(super) fn refresh_global_tasks(&mut self, ctx: &egui::Context) {
        let key = self.global_tasks_key();
        self.global_tasks.sync(key);
        if self.global_tasks_allowed() {
            self.global_tasks.start();
        }
        self.poll_global_tasks(ctx);
    }

    pub(super) fn render_global_tasks(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.poll_global_tasks(ctx);
        let enabled = self.global_tasks_allowed();
        let service_online = self.service == Some(true);
        let can_navigate = self.can_navigate();
        let locale = self.locale;
        let kind = catalog_kind(self.current()).expect("global catalog view");
        let history = kind == CatalogKind::RunHistory;
        let work_center = kind == CatalogKind::WorkCenter;
        let incidents = kind == CatalogKind::Incidents;
        let file_leases = kind == CatalogKind::FileLeases;
        let worktrees = kind == CatalogKind::Worktrees;
        let project_config = kind == CatalogKind::ProjectConfig;
        let session_briefing = kind == CatalogKind::SessionBriefing;
        let task_blackboard = kind == CatalogKind::TaskBlackboard;
        let agent_event_stream = kind == CatalogKind::AgentEventStream;
        let changes = kind == CatalogKind::Changes;
        let knowledge = kind == CatalogKind::Knowledge;
        let managed = kind == CatalogKind::ManagedProcesses;
        let metadata_preview = incidents || file_leases || worktrees || project_config || session_briefing || task_blackboard || agent_event_stream || changes || knowledge || managed;
        let now = if history || work_center || metadata_preview {
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .ok().map(|time| time.as_secs_f64())
        } else { None };
        let state = &mut self.global_tasks;
        let t = |label| translations::text(locale, label);
        ui.heading(t(match kind {
            CatalogKind::RunHistory => "Run history across projects",
            CatalogKind::WorkCenter => "Work Center across projects",
            CatalogKind::Incidents => "Incidents across projects",
            CatalogKind::FileLeases => "File reservations across projects",
            CatalogKind::Worktrees => "Registered checkouts across projects",
            CatalogKind::ProjectConfig => "Configuration files across projects",
            CatalogKind::SessionBriefing => "Active-task briefing across projects",
            CatalogKind::TaskBlackboard => "Recorded task board metadata across projects",
            CatalogKind::AgentEventStream => "Scope-proven retained task events across projects",
            CatalogKind::Changes => "Last recorded Git changes across projects",
            CatalogKind::Knowledge => "Declared knowledge metadata across projects",
            CatalogKind::ManagedProcesses => "Recorded managed process metadata across projects",
            CatalogKind::Tasks => "Tasks across projects",
        }));
        ui.small(t(match kind {
            CatalogKind::RunHistory => "Recorded task states, including earlier revisions. Open a task to inspect its run events.",
            CatalogKind::WorkCenter => "Task state and next steps, not verified completion. Open a task's execution details to review its evidence.",
            CatalogKind::Incidents => "Metadata preview: up to 25 directory entries per project, not newest order or a global total. Open a project for its incident inventory and actions.",
            CatalogKind::FileLeases => "Recorded unexpired reservations for each exact checkout at observation. Bounded paths only; shared namespace and waits are not included. Open a project for its full coordination view.",
            CatalogKind::Worktrees => "Registry checkout metadata, not a verified list of all Git worktrees. Unregistered worktrees are not included. Open one project to read its full Git worktree list.",
            CatalogKind::ProjectConfig => "Checkout-local project and worktree file markers only. Contents, inherited settings and Git-common overrides are not checked. Open one project for its effective settings and editor.",
            CatalogKind::SessionBriefing => "Recorded active, planned, waiting and verifying tasks for each exact checkout, up to five. Open a project for its full plan and board briefing. This is not a global task total.",
            CatalogKind::TaskBlackboard => "Up to five recently updated recorded tasks per exact checkout and three section markers per task by name. Contents and older tasks are not checked. Open a task board for its shared notes.",
            CatalogKind::AgentEventStream => "Up to five recent recorded tasks per checkout. At most ten retained rows are checked per task; only creation and checkpoint events with their own exact scope evidence appear, up to three. Other events are not shown; this is not a live feed or event total.",
            CatalogKind::Changes => "Last successful Git observations already recorded by the Hub at registered root paths. Current changes and HEAD are not checked here; canonical Hub progress paths are excluded. Open a project to measure its current changes and inspect commits.",
            CatalogKind::Knowledge => "Bounded canonical declaration metadata, up to 12 records and two sampled entries per kind per checkout. Contents and source-generated drafts are not shown; source freshness, full coverage and RAG are not checked. Open project knowledge for declarations, evidence and search.",
            CatalogKind::ManagedProcesses => "Up to five recent recorded tasks per checkout and three checkout-bound process records per task from a bounded registry sample. Recovered or unverified records may be omitted. Live process status is not checked. Open a task's process view for current status.",
            CatalogKind::Tasks => "Open a project to edit its tasks.",
        }));
        ui.horizontal_wrapped(|ui| {
            if !metadata_preview {
                let label = ui.label(t("Search tasks"));
                ui.add(
                    egui::TextEdit::singleline(&mut state.query)
                        .char_limit(4096)
                        .desired_width(220.0),
                )
                .labelled_by(label.id);
                let label = ui.label(t("Status"));
                let selected = if state.status.is_empty() {
                    t("All statuses").to_owned()
                } else {
                    views::task_state_label(locale, &state.status)
                };
                egui::ComboBox::from_id_salt("global_task_status")
                    .selected_text(selected)
                    .show_ui(ui, |ui| {
                        ui.selectable_value(&mut state.status, String::new(), t("All statuses"));
                        for status in [
                            "draft",
                            "planned",
                            "active",
                            "verifying",
                            "waiting",
                            "blocked",
                            "failed",
                            "completed",
                            "cancelled",
                            "abandoned",
                        ] {
                            ui.selectable_value(
                                &mut state.status,
                                status.to_owned(),
                                views::task_state_label(locale, status),
                            );
                        }
                    })
                    .response
                    .labelled_by(label.id);
            }
            if ui
                .add_enabled(
                    enabled && !state.busy(),
                    egui::Button::new(t(if incidents {
                        if state.attempted { "Refresh" } else { "Load incidents" }
                    } else if file_leases {
                        if state.attempted { "Refresh" } else { "Load reservations" }
                    } else if worktrees {
                        if state.attempted { "Refresh" } else { "Load registered checkouts" }
                    } else if project_config {
                        if state.attempted { "Refresh" } else { "Load configuration metadata" }
                    } else if session_briefing {
                        if state.attempted { "Refresh" } else { "Load active-task briefings" }
                    } else if task_blackboard {
                        if state.attempted { "Refresh" } else { "Load task board metadata" }
                    } else if agent_event_stream {
                        if state.attempted { "Refresh" } else { "Load scope-proven event metadata" }
                    } else if changes {
                        if state.attempted { "Refresh recorded Git metadata" } else { "Load recorded Git metadata" }
                    } else if knowledge {
                        if state.attempted { "Refresh" } else { "Load declaration metadata" }
                    } else if managed {
                        if state.attempted { "Refresh" } else { "Load recorded process metadata" }
                    } else if history && !state.attempted && !state.dirty_filter() {
                        "Load history"
                    } else {
                        global_tasks_load_label(state.attempted, state.dirty_filter())
                    })),
                )
                .clicked()
            {
                state.start();
            }
            if ui
                .add_enabled(
                    state.busy() && !state.cancelled,
                    egui::Button::new(t("Stop loading")),
                )
                .on_hover_text(t("The current request finishes."))
                .clicked()
            {
                state.cancel();
            }
        });
        if !metadata_preview && state.dirty_filter() && state.attempted {
            ui.small(t("Filters not applied."));
        }
        if !enabled {
            ui.small(t("Hub unavailable or busy."));
        }
        if state.inventory_loaded && !service_online && state.inventory_error.is_none() {
            ui.small(t("Showing previous results. Refresh to confirm current data."));
        }
        if state.cancelled {
            ui.small(t("Loading stopped. Results may be incomplete."));
        }
        if let Some(error) = &state.inventory_error {
            ui.label(format!("{}: {}", t("Project inventory unavailable"), error));
            if state.inventory_loaded {
                ui.small(t("Showing previous results. Refresh to confirm current data."));
            }
        }
        if state.running.is_some() {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(t(if incidents { "Loading incidents" } else if file_leases { "Loading reservations" } else if worktrees { "Loading registered checkouts" } else if project_config { "Loading configuration metadata" } else if session_briefing { "Loading active-task briefings" } else if task_blackboard { "Loading task board metadata" } else if agent_event_stream { "Loading scope-proven event metadata" } else if changes { "Loading recorded Git metadata" } else if knowledge { "Loading declaration metadata" } else if managed { "Loading recorded process metadata" } else if history { "Loading history" } else { "Loading tasks" }));
            });
        } else if state.busy() {
            ui.small(t("Waiting for next project"));
        }
        let registry_coverage = state.current_registry_coverage(service_online);
        if state.inventory_loaded {
            match registry_coverage {
                Some(RegistryCoverage { invalid, .. }) if invalid > 0 => {
                    ui.small(t("Results exclude {invalid} invalid registrations.")
                        .replace("{invalid}", &invalid.to_string()));
                }
                None => { ui.small(t("Current registry coverage not confirmed.")); }
                _ => {}
            }
        }
        if state.inventory_loaded && worktrees {
            let stale_registry = state.projects.values().any(|project|
                project.checkout_preview.as_ref().is_some_and(|v| v.registry_stale));
            let linked = state.projects.values().filter(|project| project.checkout_preview.as_ref()
                .is_some_and(|checkout| checkout.usable() && !checkout.registry_stale
                    && checkout.linked_marker == Some(true))).count();
            let unknown = state.projects.values().filter(|project| project.checkout_preview.as_ref()
                .is_none_or(|checkout| checkout.registry_stale || checkout.linked_marker.is_none())).count();
            let linked_text = if stale_registry { t("Unknown").to_owned() } else { linked.to_string() };
            catalog_metrics(ui, &[
                (t("Registered roots shown"), state.projects.len().to_string(), None),
                (t("Linked markers reported"), linked_text, None),
                (t("Checkout classification unknown"), unknown.to_string(), None),
                (t("Excluded"), state.excluded.len().to_string(), None),
            ]);
            if stale_registry { ui.small(t("Registry metadata is stale or local only.")); }
            if state.projects.is_empty() && state.excluded.is_empty() {
                ui.label(t(empty_registry_label(registry_coverage)));
            }
        } else if state.inventory_loaded {
            let done = state
                .projects
                .values()
                .filter(|project| project.loaded || project.error.is_some())
                .count();
            let total = state.projects.len();
            let label = format!(
                "{}: {done}/{total} · {}: {}",
                t("Projects checked"),
                t("Excluded"),
                state.excluded.len()
            );
            if total > 0 {
                theme::meter(ui, done as f32 / total as f32, Some(&label), ui.available_width(), theme::accent(ui));
            } else {
                ui.label(label);
            }
            if total == 0 && state.excluded.is_empty() {
                ui.label(t(empty_registry_label(registry_coverage)));
            } else if total == 0 {
                ui.label(t("No available projects. See exclusions below."));
            }
            if done < total
                || state
                    .projects
                    .values()
                    .any(|p| p.error.is_some() || p.partial || p.more)
            {
                ui.small(t(
                    "Results are incomplete.",
                ));
            }
        }
        if state.inventory_loaded && kind == CatalogKind::Tasks && !state.projects.is_empty() {
            let [total, active] = observed_project_task_counts(&state.projects);
            let available = state.projects.len();
            let observed = |(sum, roots): (Option<u64>, usize)| {
                let value = sum.map(|n| n.to_string()).unwrap_or_else(|| t("Unknown").to_owned());
                format!("{value} ({roots}/{available})")
            };
            catalog_metrics(ui, &[
                (t("Observed total tasks"), observed(total), Some((total.1, available))),
                (t("Observed active tasks"), observed(active), Some((active.1, available))),
            ]);
            ui.small(t("Observed projects / available projects. Counts are unfiltered recorded states, not live agents."));
        }
        if state.inventory_loaded && project_config {
            let previews: Vec<_> = state.projects.values().filter_map(|project| project.config_preview.as_ref()).collect();
            let project_files = previews.iter().filter(|preview| preview.project == ConfigLayer::Present).count();
            let worktree_files = previews.iter().filter(|preview| preview.worktree == ConfigLayer::Present).count();
            catalog_metrics(ui, &[
                (t("Checkout metadata received"), format!("{}/{}", previews.len(), state.projects.len()), Some((previews.len(), state.projects.len()))),
                (t("Regular project files observed"), project_files.to_string(), None),
                (t("Regular worktree files observed"), worktree_files.to_string(), None),
            ]);
        }
        if state.inventory_loaded && session_briefing {
            let previews:Vec<_>=state.projects.values().filter_map(|project| project.briefing_preview.as_ref()).collect();
            let known=previews.iter().filter(|preview|preview.known).count();
            let rows:usize=previews.iter().map(|preview|preview.rows.len()).sum();
            catalog_metrics(ui, &[
                (t("Project briefings confirmed"), format!("{}/{}", known, state.projects.len()), Some((known, state.projects.len()))),
                (t("Loaded active-task previews"), rows.to_string(), None),
            ]);
        }
        if state.inventory_loaded && task_blackboard {
            let previews:Vec<_>=state.projects.values().filter_map(|project| project.board_preview.as_ref()).collect();
            let tasks:usize=previews.iter().map(|preview|preview.tasks.len()).sum();
            let sections:usize=previews.iter().flat_map(|preview|preview.tasks.iter())
                .map(|task|task.sections.len()).sum();
            catalog_metrics(ui, &[
                (t("Project board previews received"), format!("{}/{}", previews.len(), state.projects.len()), Some((previews.len(), state.projects.len()))),
                (t("Loaded recorded task candidates"), tasks.to_string(), None),
                (t("Section markers loaded"), sections.to_string(), None),
            ]);
        }
        if state.inventory_loaded && agent_event_stream {
            let previews:Vec<_>=state.projects.values().filter_map(|project| project.event_preview.as_ref()).collect();
            let tasks:usize=previews.iter().map(|preview|preview.tasks.len()).sum();
            let events:usize=previews.iter().flat_map(|preview|preview.tasks.iter()).map(|task|task.events.len()).sum();
            catalog_metrics(ui, &[
                (t("Project event previews received"), format!("{}/{}", previews.len(), state.projects.len()), Some((previews.len(), state.projects.len()))),
                (t("Loaded recorded task candidates"), tasks.to_string(), None),
                (t("Scope-proven event metadata loaded"), events.to_string(), None),
            ]);
        }
        if state.inventory_loaded && changes {
            let observations:Vec<_>=state.projects.values().filter_map(|project|match project.change_preview.as_ref() {
                Some(ChangePreview::Observed(observation))=>Some(observation),_=>None,
            }).collect();
            let dirty=observations.iter().filter(|obs|obs.dirty).count();
            let clean=observations.len()-dirty;
            catalog_metrics(ui, &[
                (t("Recorded Git observations"), format!("{}/{}", observations.len(), state.projects.len()), Some((observations.len(), state.projects.len()))),
                (t("Dirty when observed"), dirty.to_string(), None),
                (t("Clean when observed"), clean.to_string(), None),
            ]);
        }
        if state.inventory_loaded && knowledge {
            let previews:Vec<_>=state.projects.values().filter_map(|project|project.knowledge_preview.as_ref()).collect();
            let initialized=previews.iter().filter(|preview|preview.initialized).count();
            let records:usize=previews.iter().flat_map(|preview|preview.kinds.iter())
                .map(|kind|kind.rows.len()).sum();
            catalog_metrics(ui, &[
                (t("Project manifests verified"), format!("{}/{}", initialized, state.projects.len()), Some((initialized, state.projects.len()))),
                (t("Declaration metadata loaded"), records.to_string(), None),
            ]);
        }
        if state.inventory_loaded && managed {
            let previews:Vec<_>=state.projects.values().filter_map(|project|project.managed_preview.as_ref()).collect();
            let registry=previews.iter().filter(|preview|preview.registry_observed).count();
            let processes:usize=previews.iter().flat_map(|preview|preview.tasks.iter())
                .map(|task|task.processes.len()).sum();
            catalog_metrics(ui, &[
                (t("Project registry previews received"), format!("{}/{}", registry, state.projects.len()), Some((registry, state.projects.len()))),
                (t("Recorded process metadata loaded"), processes.to_string(), None),
            ]);
        }
        let mut open = None;
        let mut open_item = None;
        let mut more = None;
        let mut previous = None;
        let filter_dirty = !metadata_preview && state.dirty_filter();
        let busy = state.busy();
        for (root, project) in &state.projects {
            theme::card(ui).show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.strong(&project.label);
                    let project_open_allowed = can_navigate && (kind == CatalogKind::Tasks || catalog_root(root))
                        && (!worktrees || project.checkout_preview.as_ref().is_some_and(CheckoutPreview::usable));
                    if ui
                        .add_enabled(project_open_allowed, egui::Button::new(t(if incidents {
                            "Open project incidents"
                        } else if file_leases {
                            "Open project file reservations"
                        } else if worktrees {
                            "Open project worktrees"
                        } else if project_config {
                            "Open project configuration"
                        } else if session_briefing {
                            "Open full project briefing"
                        } else if changes {
                            "Open current project changes"
                        } else if knowledge {
                            "Open project knowledge"
                        } else if history {
                            "Open project run history"
                        } else {
                            "Open project tasks"
                        })))
                        .clicked()
                    {
                        open = Some(root.clone());
                    }
                });
                ui.small(root);
                if !project.loaded && project.error.is_none() {
                    ui.small(t("Not loaded"));
                }
                if let Some(error) = &project.error {
                    ui.label(format!("{}: {error}", t("Read failed")));
                }
                if let Some(checkout) = &project.checkout_preview {
                    if checkout.registry_stale { ui.small(t("Registry metadata is stale or local only.")); }
                    if checkout.metadata_only {
                        ui.small(t("Metadata-only registration; checkout not confirmed."));
                    } else {
                        match checkout.available {
                            Some(false) => { ui.small(t("Missing folder")); }
                            None => { ui.small(t("Availability not confirmed")); }
                            Some(true) => {
                                ui.label(t(match checkout.linked_marker {
                                    Some(true) => "Linked marker reported (metadata hint)",
                                    Some(false) => "No linked marker reported; primary status unverified",
                                    None => "Git checkout classification unknown",
                                }));
                            }
                        }
                    }
                    if let Some(common) = &checkout.common_hint {
                        ui.small(format!("{}: {}", t("Registry grouping hint"), common));
                    }
                    if let Some(branch) = &checkout.branch {
                        ui.small(format!("{}: {}", t("Reported branch"), branch));
                    }
                } else if let Some(preview) = &project.managed_preview {
                    ui.label(format!("{}: {} · {}: {}",t("Checked recent task candidates"),preview.checked,
                        t("Loaded recorded task candidates"),preview.tasks.len()));
                    if preview.invalid>0 { ui.small(format!("{}: {}",t("Invalid task metadata"),preview.invalid)); }
                    if preview.more { ui.small(t("Older recorded tasks not examined; open project tasks.")); }
                    if !preview.registry_observed { ui.small(t("Recorded process registry snapshot unavailable.")); }
                    if preview.registry_sample_limited { ui.small(t("Recorded process registry sample incomplete.")); }
                    if preview.tasks.is_empty() && preview.task_sample_complete { ui.small(t("No recorded task candidates.")); }
                    for task in &preview.tasks {
                        ui.push_id(("global_process_task",root,&task.id),|ui| {
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(&task.id);
                                ui.label(views::task_state_label(locale,&task.status));
                                if ui.add_enabled(can_navigate,egui::Button::new(t("Open task managed processes"))).clicked() {
                                    open_item=Some((root.clone(),task.id.clone(),"Managed processes"));
                                }
                            });
                            if task.processes.is_empty() {
                                ui.small(t("No checkout-bound process metadata proved in this sample. Live status unknown."));
                            }
                            if task.more_proven { ui.small(t("More recorded process metadata exists in the sample.")); }
                            for process in &task.processes {
                                let started=records::localized_relative_time(locale,"timestamp",&process.started_at,now)
                                    .unwrap_or_else(||t("Unknown").to_owned());
                                let expires=records::localized_relative_time(locale,"timestamp",&process.expires_at,now)
                                    .unwrap_or_else(||t("Unknown").to_owned());
                                ui.label(format!("{} · {}",process.id,t(match process.cleanup.as_str() {
                                    "confirmed"=>"Recorded cleanup confirmed","unconfirmed"=>"Recorded cleanup unconfirmed",
                                    _=>"Live process status not measured",
                                })));
                                ui.small(format!("{}: {} · {}: {}",t("Recorded start"),started,t("Recorded expiry"),expires));
                            }
                        });
                    }
                } else if let Some(preview) = &project.knowledge_preview {
                    if !preview.initialized {
                        ui.small(t("Canonical declaration manifest not observed."));
                    } else {
                        if let Some(mode)=&preview.mode {
                            ui.small(format!("{}: {}",t("Declared project mode"),mode));
                        }
                        let loaded:usize=preview.kinds.iter().map(|kind|kind.rows.len()).sum();
                        ui.label(format!("{}: {} · {}: {}",t("Checked declaration entries"),preview.checked,
                            t("Declaration metadata loaded"),loaded));
                        if preview.invalid>0 { ui.small(format!("{}: {}",t("Invalid declaration entries"),preview.invalid)); }
                        if loaded==0 && preview.complete { ui.small(t("No canonical declarations observed in checked directories.")); }
                        if let Some(business)=&preview.business {
                            ui.label(t("Business declarations in sample: {records}; with review marker: {reviewed}")
                                .replace("{records}",&business.records.to_string())
                                .replace("{reviewed}",&business.review_markers_recorded.to_string()));
                            ui.small(t(if business.complete {
                                "Business-kind declaration metadata checked completely; review freshness not checked."
                            } else {
                                "Business declaration sample incomplete; additional declarations may exist."
                            }));
                            ui.small(t("Review markers are recorded provenance, not proof of a current review."));
                        }
                        for kind in preview.kinds.iter().filter(|kind|!kind.rows.is_empty() || !kind.complete) {
                            ui.push_id(("global_knowledge_kind",root,&kind.kind),|ui| {
                                ui.strong(t(declaration_kind_label(&kind.kind).unwrap_or("Unknown")));
                                if kind.state=="unknown" { ui.small(t("Declaration directory unavailable.")); }
                                if kind.capped || kind.deferred { ui.small(t("Declaration sample incomplete.")); }
                                if kind.invalid>0 { ui.small(format!("{}: {}",t("Invalid declaration entries"),kind.invalid)); }
                                for row in &kind.rows {
                                    ui.label(format!("{} · {}",row.id,t(declaration_layer_label(&row.layer).unwrap_or("Unknown"))));
                                }
                            });
                        }
                    }
                } else if let Some(preview) = &project.change_preview {
                    match preview {
                        ChangePreview::Unknown => { ui.small(t("No verified cached Git observation. Current changes unknown.")); }
                        ChangePreview::Observed(observation) => {
                            let timestamp=records::localized_relative_time(locale,"timestamp",&observation.observed_at,now)
                                .unwrap_or_else(||t("Unknown").to_owned());
                            ui.small(format!("{}: {}",t("Observed"),timestamp));
                            ui.label(t(if observation.dirty { "Dirty when observed" } else { "Clean when observed" }));
                            ui.label(format!("{}: {}",t("Changed paths observed"),
                                observation.changed_paths.map(|n|n.to_string()).unwrap_or_else(||t("Unknown").to_owned())));
                            if let Some(head)=&observation.head { ui.small(format!("{}: {}",t("Recorded HEAD"),head)); }
                            else if observation.initial { ui.small(t("Initial checkout; no recorded commit.")); }
                            if observation.truncated { ui.small(t("Recorded fingerprint evidence was truncated.")); }
                        }
                    }
                } else if let Some(preview) = &project.event_preview {
                    ui.label(format!("{}: {} · {}: {}",t("Checked recent task candidates"),preview.checked,
                        t("Loaded recorded task candidates"),preview.tasks.len()));
                    if preview.invalid>0 { ui.small(format!("{}: {}",t("Invalid task metadata"),preview.invalid)); }
                    if preview.more { ui.small(t("Older recorded tasks not examined; open project tasks.")); }
                    if preview.tasks.is_empty() && preview.task_sample_complete { ui.small(t("No recorded task candidates.")); }
                    for task in &preview.tasks {
                        ui.push_id(("global_event_task",root,&task.id),|ui| {
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(&task.id);
                                ui.label(views::task_state_label(locale,&task.status));
                                // The ordinary task stream is an explicit scoped view, not a
                                // claim that its other events were proved by this preview.
                                if ui.add_enabled(can_navigate && catalog_target(root,&task.id,CatalogKind::AgentEventStream),
                                    egui::Button::new(t("Open scoped task stream"))).clicked() {
                                    open_item=Some((root.clone(),task.id.clone(),"Agent event stream"));
                                }
                            });
                            if task.events.is_empty() {
                                ui.small(t("No scope-proven event found in the bounded sample. Other events may exist."));
                            }
                            if task.more_proven { ui.small(t("More scope-proven metadata exists in the sample.")); }
                            for event in &task.events {
                                let timestamp=records::localized_relative_time(locale,"timestamp",&event.timestamp,now)
                                    .unwrap_or_else(||t("Unknown").to_owned());
                                ui.label(format!("{} {} · {} · {}",t("Recorded sequence"),event.sequence,event.kind,timestamp));
                            }
                        });
                    }
                } else if let Some(preview) = &project.board_preview {
                    ui.label(format!("{}: {} · {}: {}",t("Checked recent task candidates"),preview.checked,
                        t("Loaded recorded task candidates"),preview.tasks.len()));
                    if preview.invalid>0 { ui.small(format!("{}: {}",t("Invalid task metadata"),preview.invalid)); }
                    if preview.more { ui.small(t("Older recorded tasks not examined; open project tasks.")); }
                    if preview.tasks.is_empty() && preview.complete { ui.small(t("No recorded task candidates.")); }
                    for task in &preview.tasks {
                        ui.push_id(("global_board_task",root,&task.id),|ui| {
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(&task.id);
                                ui.label(views::task_state_label(locale,&task.status));
                                if ui.add_enabled(can_navigate,egui::Button::new(t("Open task board"))).clicked() {
                                    open_item=Some((root.clone(),task.id.clone(),"Task blackboard"));
                                }
                            });
                            ui.small(format!("{}: {} · {}: {}",t("Checked section markers"),task.checked,
                                t("Section markers loaded"),task.sections.len()));
                            if task.sections.is_empty() && task.complete { ui.small(t("No recorded board sections for this task.")); }
                            if task.invalid>0 { ui.small(format!("{}: {}",t("Invalid section metadata"),task.invalid)); }
                            if task.more { ui.small(t("More section markers exist; open task board.")); }
                            for section in &task.sections {
                                let timestamp=records::localized_relative_time(locale,"timestamp",&section.timestamp,now)
                                    .unwrap_or_else(||t("Unknown").to_owned());
                                ui.label(format!("{} · v{} · {}",section.name,section.version,timestamp));
                            }
                        });
                    }
                } else if let Some(preview) = &project.briefing_preview {
                    if !preview.known {
                        ui.small(t("Active-task briefing unavailable."));
                    } else if preview.rows.is_empty() && preview.complete {
                        ui.small(t("No active tasks in the recorded checkout preview."));
                    }
                    if !preview.complete {
                        ui.small(t(if preview.more==Some(true) { "More active tasks exist; open the project." }
                            else { "Active-task preview incomplete." }));
                    }
                    for row in &preview.rows {
                        ui.push_id(("global_briefing_task",root,&row.id),|ui| {
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(&row.id);
                                ui.label(views::task_state_label(locale,&row.status));
                                if ui.add_enabled(can_navigate,egui::Button::new(t("Open task details"))).clicked() {
                                    open_item=Some((root.clone(),row.id.clone(),"Tasks"));
                                }
                            });
                            if !row.goal.is_empty() { ui.label(&row.goal); }
                            if !row.phase.is_empty() { ui.small(format!("{}: {}",t("Recorded phase"),row.phase)); }
                        });
                    }
                } else if let Some(preview) = &project.config_preview {
                    ui.label(format!(".local-ai.toml: {}", t(preview.project.label())));
                    ui.label(format!(".local-ai.worktree.toml: {}", t(preview.worktree.label())));
                } else if let Some(preview) = &project.lease_preview {
                    let observed = records::localized_relative_time(locale, "timestamp", &json!(preview.observed_at), now)
                        .unwrap_or_else(|| t("Unknown").to_owned());
                    ui.label(format!("{}: {} · {}: {}", t("Checked reservation rows"), preview.checked,
                        t("Loaded reservation paths"), preview.rows.len()));
                    ui.small(format!("{}: {}", t("Observed"), observed));
                    if preview.capped { ui.small(t("Preview cap reached; unordered subset.")); }
                    if preview.invalid > 0 {
                        ui.small(format!("{}: {}", t("Invalid or unavailable entries"), preview.invalid));
                    }
                    if !preview.complete { ui.small(t("Checkout reservation preview incomplete.")); }
                    if preview.complete && preview.rows.is_empty() {
                        ui.small(t("No recorded unexpired reservations for this checkout at observation."));
                    }
                    for row in &preview.rows {
                        ui.push_id(("global_lease_row", root, &row.id, &row.path), |ui| {
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(&row.path);
                                ui.label(&row.owner);
                            });
                            let expiry = records::localized_relative_time(locale, "expires_at", &row.expires_at, Some(preview.observed_at))
                                .unwrap_or_else(|| t("Unknown").to_owned());
                            ui.small(format!("{} · {}: {}", row.id, t("Expiry at observation"), expiry));
                            if !row.purpose.is_empty() { ui.small(&row.purpose); }
                        });
                    }
                } else if let Some(preview) = &project.incident_preview {
                    if !preview.initialized {
                        ui.small(t("Project knowledge not initialized. Incident inventory not confirmed."));
                    } else {
                        ui.label(format!("{}: {} · {}: {}", t("Checked directory entries"), preview.checked,
                            t("Loaded incident records"), preview.rows.len()));
                        if preview.capped { ui.small(t("Preview cap reached; unordered subset.")); }
                        if preview.invalid > 0 {
                            ui.small(format!("{}: {}", t("Invalid or unavailable entries"), preview.invalid));
                        }
                        if !preview.complete { ui.small(t("Project incident preview incomplete.")); }
                        if preview.complete && preview.rows.is_empty() {
                            ui.small(t("No canonical incidents in this checked project."));
                        }
                        for row in &preview.rows {
                            ui.push_id(("global_incident_row", root, &row.id), |ui| {
                                ui.horizontal_wrapped(|ui| {
                                    ui.strong(&row.error_class);
                                    ui.label(t(if row.resolved { "Resolved" } else { "Unresolved" }));
                                    if row.ignored { ui.small(t("Ignored")); }
                                });
                                let updated = records::localized_relative_time(locale, "updated_at", &row.updated_at, now)
                                    .unwrap_or_else(|| t("Unknown").to_owned());
                                ui.small(format!("{} · {}: {} · {}: {}", row.id,
                                    t("Operation class"), row.operation_class, t("Recorded update"), updated));
                            });
                        }
                    }
                } else if project.loaded && !metadata_preview {
                    let count = |value: Option<u64>| {
                        value
                            .map(|value| value.to_string())
                            .unwrap_or_else(|| t("Unknown").to_owned())
                    };
                    if history {
                        // Task records are not a count of individual runs or current active work.
                        ui.label(format!("{}: {}", t("Loaded recorded tasks"), project.rows.len()));
                    } else if work_center {
                        let structured = project.rows.iter().filter(|row| row.execution_contract == Some(true)).count();
                        let unknown = project.rows.iter().filter(|row| row.execution_contract.is_none()).count();
                        ui.label(format!("{}: {} · {}: {}", t("Loaded tasks"), project.rows.len(),
                            t("Recorded structured contracts"), structured));
                        if unknown > 0 { ui.small(format!("{}: {}", t("Execution contract unknown"), unknown)); }
                    } else {
                        catalog_metrics(ui, &[
                            (t("Loaded tasks"), project.rows.len().to_string(), None),
                            (t("Total tasks"), count(project.total), None),
                            (t("Active tasks"), count(project.active), None),
                        ]);
                    }
                    if project.rows.is_empty()
                        && !project.partial
                        && !project.more
                        && project.error.is_none()
                    {
                        ui.small(t("No tasks match the applied filters."));
                    }
                    if project.partial {
                        ui.small(t("Project results incomplete."));
                    }
                    if history || work_center {
                        for row in &project.rows {
                            ui.push_id(("global_catalog_row", root, &row.id), |ui| {
                                let (destination, button) = if history {
                                    ("Run history", "Open run events")
                                } else if row.execution_contract == Some(true) {
                                    ("Work Center", "Open execution details")
                                } else {
                                    ("Tasks", "Open task details")
                                };
                                ui.horizontal_wrapped(|ui| {
                                    ui.strong(text(&json!(row.id), 160));
                                    ui.label(format!("{}: {}", t("Recorded state"), views::task_state_label(locale, &row.status)));
                                    if work_center {
                                        if row.stale == Some(true) { ui.small(t("Heartbeat expired")); }
                                        else if row.stale.is_none() { ui.small(t("Heartbeat unknown")); }
                                    }
                                    if ui.add_enabled(
                                        can_navigate && !filter_dirty && project.error.is_none()
                                            && state.inventory_error.is_none() && catalog_target(root, &row.id, kind),
                                        egui::Button::new(t(button)),
                                    ).clicked() {
                                        open_item = Some((root.clone(), row.id.clone(), destination));
                                    }
                                });
                                if !row.goal.is_empty() { ui.label(&row.goal); }
                                let updated = records::localized_relative_time(locale, "updated_at", &row.updated_at, now)
                                    .unwrap_or_else(|| t("Unknown").to_owned());
                                ui.small(format!("{}: {} · {}: {}", t("Recorded owner"),
                                    if row.owner.is_empty() { t("Unknown") } else { row.owner.as_str() },
                                    t("Recorded update"), updated));
                                if work_center {
                                    let blockers = row.blocker_count.map(|count| count.to_string()).unwrap_or_else(|| t("Unknown").to_owned());
                                    ui.small(format!("{}: {} · {}: {}", t("Recorded phase"),
                                        if row.phase.is_empty() { t("Unknown") } else { row.phase.as_str() },
                                        t("Recorded blockers"), blockers));
                                    if !row.next_action.is_empty() {
                                        ui.label(format!("{}: {}", t("Next action"), row.next_action));
                                    }
                                    ui.small(t(match row.execution_contract {
                                        Some(true) => "Structured execution contract recorded",
                                        Some(false) => "No structured execution contract",
                                        None => "Execution contract unknown",
                                    }));
                                }
                                ui.separator();
                            });
                        }
                    } else if ui.available_width() >= 700.0 {
                        let width = (ui.available_width() - 28.0).max(400.0);
                        egui::Grid::new(("global_task_rows", root))
                            .num_columns(4)
                            .striped(true)
                            .show(ui, |ui| {
                                for column in ["Task ID", "Status", "Goal", "Next action"] {
                                    ui.strong(t(column));
                                }
                                ui.end_row();
                                for row in &project.rows {
                                    let detail_allowed = task_detail_allowed(can_navigate, filter_dirty,
                                        project.error.is_some(), state.inventory_error.is_some(), root, &row.id);
                                    if ui.push_id(("global_task_details", root, &row.id), |ui| {
                                        task_detail_button(ui, locale, &row.id, detail_allowed, Some(width * 0.20))
                                    }).inner.clicked() {
                                        open_item = Some((root.clone(), row.id.clone(), "Tasks"));
                                    }
                                    let fields = [
                                        views::task_state_label(locale, &row.status),
                                        row.goal.clone(),
                                        row.next_action.clone(),
                                    ];
                                    for (value, fraction) in
                                        fields.iter().zip([0.18, 0.34, 0.28])
                                    {
                                        ui.add_sized(
                                            [width * fraction, 20.0],
                                            egui::Label::new(value).truncate(),
                                        )
                                        .on_hover_text(value);
                                    }
                                    ui.end_row();
                                }
                            });
                    } else {
                        for row in &project.rows {
                            ui.horizontal_wrapped(|ui| {
                                let detail_allowed = task_detail_allowed(can_navigate, filter_dirty,
                                    project.error.is_some(), state.inventory_error.is_some(), root, &row.id);
                                if ui.push_id(("global_task_details", root, &row.id), |ui| {
                                    task_detail_button(ui, locale, &row.id, detail_allowed, None)
                                }).inner.clicked() {
                                    open_item = Some((root.clone(), row.id.clone(), "Tasks"));
                                }
                                ui.label(views::task_state_label(locale, &row.status));
                            });
                            if !row.goal.is_empty() {
                                ui.label(&row.goal);
                            }
                            if !row.next_action.is_empty() {
                                ui.small(format!("{}: {}", t("Next action"), row.next_action));
                            }
                            ui.separator();
                        }
                    }
                }
                if project.window_start > 0 && ui
                    .add_enabled(enabled && !busy && !filter_dirty && state.inventory_error.is_none(), egui::Button::new(t("Previous tasks")))
                    .clicked()
                {
                    previous = Some(root.clone());
                }
                if project.more || !project.loaded {
                    if ui
                        .add_enabled(
                            enabled && !busy && !filter_dirty && state.inventory_error.is_none(),
                            egui::Button::new(t(if project.loaded {
                                "Load more"
                            } else {
                                "Load this project"
                            })),
                        )
                        .clicked()
                    {
                        more = Some(root.clone());
                    }
                }
            });
            ui.add_space(8.0);
        }
        if !state.excluded.is_empty() {
            ui.heading(t("Excluded projects"));
            for (root, reason) in &state.excluded {
                ui.label(format!("{root} · {}", global_tasks_exclusion_label(locale, *reason)));
            }
        }
        if let Some(root) = more {
            state.more(&root);
        }
        if let Some(root) = previous {
            state.previous(&root);
        }
        if let Some((root, id, destination)) = open_item {
            self.request_workspace_transition(ctx, drafts::Transition::ProjectItem {
                root, destination, id,
            });
        } else if let Some(root) = open {
            self.open_project_view(ctx, root, if incidents { "Incidents" } else if file_leases { "File leases" } else if worktrees { "Worktrees" } else if project_config { "Project config" } else if session_briefing { "Session briefing" } else if changes { "Changes & commits" } else if knowledge { "Knowledge" } else if history { "Run history" } else { "Tasks" });
        } else {
            self.poll_global_tasks(ctx);
        }
    }
}

#[cfg(test)]
#[test]
fn global_task_search_button_distinguishes_new_filters_from_refresh() {
    assert_eq!(global_tasks_load_label(false, false), "Load tasks");
    assert_eq!(global_tasks_load_label(true, false), "Refresh");
    assert_eq!(global_tasks_load_label(true, true), "Search all projects");
    assert_eq!(global_tasks_load_label(false, true), "Search all projects");
    assert_eq!(translations::text(crate::settings::Locale::Czech, "Search all projects"), "Hledat ve všech projektech");
    assert_eq!(global_tasks_exclusion_label(crate::settings::Locale::Czech, "Missing root identity"), "Chybí cesta projektu");
    assert_eq!(global_tasks_exclusion_label(crate::settings::Locale::English, "Duplicate registered root"), "Duplicate project path");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rootless_tasks_navigation_starts_inventory() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Tasks").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
    }

    #[test]
    fn rootless_run_history_navigation_starts_inventory_not_empty_root_request() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Run history").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert!(catalog_view("Tasks") && catalog_view("Run history"));
        assert!(catalog_view("Work Center"));
        assert!(catalog_view("Incidents"));
        assert!(catalog_view("Knowledge"));
    }

    #[test]
    fn history_page_request_preserves_explicit_root_and_uses_recorded_projection() {
        let root = std::env::temp_dir().join("history-project").to_string_lossy().into_owned();
        assert_eq!(catalog_page_request(&root, PAGE, "failed", "search", CatalogKind::RunHistory),
            Some(request("task_page", json!({"root":root,"offset":PAGE,"limit":PAGE,
                "status":"failed","query":"search","include_counts":false,"history":true}))));
        assert_eq!(catalog_page_request(&root, PAGE, "", "", CatalogKind::Tasks),
            Some(request("task_page", json!({"root":root,"offset":PAGE,"limit":PAGE,
                "status":"","query":"","include_counts":true}))));
        assert!(catalog_page_request("", 0, "", "", CatalogKind::RunHistory).is_none());
        assert!(catalog_page_request("relative", 0, "", "", CatalogKind::RunHistory).is_none());
        assert!(catalog_target(&root, "same-task", CatalogKind::RunHistory));
        assert!(!catalog_target("relative", "same-task", CatalogKind::RunHistory));
        assert!(!catalog_target(&root, " same-task", CatalogKind::RunHistory));
        assert!(!catalog_target(&root, &"x".repeat(196), CatalogKind::RunHistory));
        assert!(catalog_target(&root, &"x".repeat(195), CatalogKind::RunHistory));
    }

    #[test]
    fn run_history_opens_exact_owner_of_duplicate_cross_project_task_id() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Run history").unwrap();
        let key = app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted = true;
        app.global_tasks.inventory_loaded = true;
        let roots: Vec<String> = ["history-a", "history-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            let mut project = Project::new(root.clone());
            let mut value = task_page(root, "same-task", 0, false, false);
            value["tasks"][0]["owner"] = json!("synthetic-owner");
            value["tasks"][0]["updated_at"] = json!(1_700_000_000);
            project.adopt(page(&value, root, 0).unwrap(), 0);
            app.global_tasks.projects.insert(root.clone(), project);
        }
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1100.0))),
                events, ..Default::default()
            }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 { frame(&mut app, vec![]); }
        let tree = frame(&mut app, vec![]);
        let mut buttons: Vec<_> = tree.nodes.iter().filter(|(_, node)|
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open run events") && !node.is_disabled())
            .filter_map(|(_, node)| node.bounds()).collect();
        buttons.sort_by(|a, b| a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(), 2);
        let button = buttons[1];
        let pos = egui::pos2((button.x0 + button.x1) as f32 * 0.5, (button.y0 + button.y1) as f32 * 0.5);
        frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true, false] {
            frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.current(), "Run history");
        assert_eq!(app.repo, roots[1]);
        assert_eq!(app.entity, "same-task");
        let expected = request("event_page", json!({"root":roots[1],"stream":"task:same-task",
            "after":0,"history":true}));
        let operation = app.operations.last().expect("selected task event read admitted");
        assert_eq!(operation.key, request_operation_key(&expected).0);
        assert!(!operation.mutating);
    }

    #[test]
    fn global_task_catalog_opens_exact_task_owner_from_wide_and_compact_rows() {
        for width in [1440.0, 900.0] {
            let mut app = Desktop::ready_for_test();
            app.repo.clear();
            app.service = Some(true);
            (app.page, app.view) = view_destination("Tasks").unwrap();
            let key = app.global_tasks_key();
            app.global_tasks.sync(key);
            app.global_tasks.attempted = true;
            app.global_tasks.inventory_loaded = true;
            let roots: Vec<String> = ["task-owner-a", "task-owner-b"].into_iter().map(|name|
                std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
            for root in &roots {
                let mut project = Project::new(root.clone());
                let value = task_page(root, "same-task", 0, false, false);
                project.adopt(page(&value, root, 0).unwrap(), 0);
                app.global_tasks.projects.insert(root.clone(), project);
            }
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
                crate::run_ui_frame(&ctx, egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(width, 1100.0))),
                    events, ..Default::default()
                }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
            };
            for _ in 0..3 { frame(&mut app, vec![]); }
            let tree = frame(&mut app, vec![]);
            let mut buttons: Vec<_> = tree.nodes.iter().filter(|(_, node)|
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Open task details: same-task") && !node.is_disabled())
                .filter_map(|(_, node)| node.bounds()).collect();
            buttons.sort_by(|a, b| a.y0.total_cmp(&b.y0));
            assert_eq!(buttons.len(), 2);
            let button = buttons[1];
            let pos = egui::pos2((button.x0 + button.x1) as f32 * 0.5, (button.y0 + button.y1) as f32 * 0.5);
            frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
            for pressed in [true, false] {
                frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
                }]);
            }
            assert_eq!(app.current(), "Tasks");
            assert_eq!(app.repo, roots[1]);
            assert_eq!(app.entity, "same-task");
            let expected = request("task", json!({"root":roots[1],"id":"same-task","action":"get"}));
            assert_eq!(app.operations.len(), 1);
            let operation = app.operations.last().expect("selected task read admitted");
            assert_eq!(operation.key, request_operation_key(&expected).0);
            assert!(!operation.mutating);
        }
    }

    #[test]
    fn global_task_catalog_detail_action_rejects_dirty_filters_errors_and_invalid_targets() {
        let root = std::env::temp_dir().join("task-detail-owner").to_string_lossy().into_owned();
        assert!(task_detail_allowed(true, false, false, false, &root, "same-task"));
        for (navigate, dirty, project_error, inventory_error) in [
            (false, false, false, false), (true, true, false, false),
            (true, false, true, false), (true, false, false, true),
        ] {
            assert!(!task_detail_allowed(navigate, dirty, project_error, inventory_error, &root, "same-task"));
        }
        assert!(!task_detail_allowed(true, false, false, false, "", "same-task"));
        assert!(!task_detail_allowed(true, false, false, false, "relative", "same-task"));
        assert!(!task_detail_allowed(true, false, false, false, &root, " same-task"));
        assert!(!task_detail_allowed(true, false, false, false, &root, &"x".repeat(201)));
    }

    #[test]
    fn rootless_work_center_uses_task_summary_not_empty_root_execution() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Work Center").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        let root = std::env::temp_dir().join("work-center").to_string_lossy().into_owned();
        assert_eq!(catalog_page_request(&root, PAGE, "blocked", "next", CatalogKind::WorkCenter),
            Some(request("task_page", json!({"root":root,"offset":PAGE,"limit":PAGE,
                "status":"blocked","query":"next","include_counts":false}))));
        assert!(catalog_page_request("relative", 0, "", "", CatalogKind::WorkCenter).is_none());
        assert!(catalog_target(&root, &"x".repeat(200), CatalogKind::WorkCenter));
        assert!(!catalog_target(&root, &"x".repeat(201), CatalogKind::WorkCenter));
    }

    #[test]
    fn work_center_summary_distinguishes_recorded_contract_blockers_and_unknown() {
        let empty = json!({"contract":{"slo_profile":{}},"checkpoint":{"blockers":[]}});
        assert_eq!(recorded_execution_contract(&empty), Some(false));
        assert_eq!(recorded_blocker_count(&empty), Some(0));
        let present = json!({"contract":{"slo_profile":{"verified_execution":{
            "version":1,"units":{"criterion":{"evidence_type":"command"}}}}},
            "checkpoint":{"blockers":["one","two"]}});
        assert_eq!(recorded_execution_contract(&present), Some(true));
        assert_eq!(recorded_blocker_count(&present), Some(2));
        for malformed in [json!({}), json!({"contract":{"slo_profile":{"verified_execution":null}},
            "checkpoint":{"blockers":[null]}}), json!({"contract":{"slo_profile":{
            "verified_execution":{"version":1,"units":{}}}},"checkpoint":{"blockers":[" "]}})] {
            assert_eq!(recorded_execution_contract(&malformed), None);
            assert_eq!(recorded_blocker_count(&malformed), None);
        }
    }

    #[test]
    fn work_center_catalog_opens_one_exact_owner_detail_and_falls_back_to_task_contract() {
        for (button_label, destination, selected) in [
            ("Open execution details", "Work Center", 1usize),
            ("Open task details", "Tasks", 0usize),
        ] {
            let mut app = Desktop::ready_for_test();
            app.repo.clear();
            app.service = Some(true);
            (app.page, app.view) = view_destination("Work Center").unwrap();
            let key = app.global_tasks_key();
            app.global_tasks.sync(key);
            app.global_tasks.attempted = true;
            app.global_tasks.inventory_loaded = true;
            let roots: Vec<String> = ["work-a", "work-b"].into_iter().map(|name|
                std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
            for (index, root) in roots.iter().enumerate() {
                let mut project = Project::new(root.clone());
                let mut value = task_page(root, "same-task", 0, false, false);
                value["tasks"][0]["contract"]["slo_profile"] = if index == 1 {
                    json!({"verified_execution":{"version":1,"units":{"criterion":{"evidence_type":"command"}}}})
                } else { json!({}) };
                value["tasks"][0]["checkpoint"] = json!({"phase":"review","blockers":[],"next_action":"Review evidence"});
                value["tasks"][0]["stale"] = json!(false);
                project.adopt(page(&value, root, 0).unwrap(), 0);
                app.global_tasks.projects.insert(root.clone(), project);
            }
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
                crate::run_ui_frame(&ctx, egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1100.0))),
                    events, ..Default::default()
                }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
            };
            for _ in 0..3 { frame(&mut app, vec![]); }
            let tree = frame(&mut app, vec![]);
            let buttons: Vec<_> = tree.nodes.iter().filter(|(_, node)|
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(button_label) && !node.is_disabled())
                .filter_map(|(_, node)| node.bounds()).collect();
            assert_eq!(buttons.len(), 1);
            let button = buttons[0];
            let pos = egui::pos2((button.x0 + button.x1) as f32 * 0.5, (button.y0 + button.y1) as f32 * 0.5);
            frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
            for pressed in [true, false] {
                frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
                }]);
            }
            assert_eq!(app.current(), destination);
            assert_eq!(app.repo, roots[selected]);
            assert_eq!(app.entity, "same-task");
            let expected = if destination == "Work Center" {
                request("execution_status", json!({"view":"Work Center","root":roots[selected],"id":"same-task",
                    "obligation_offset":0,"obligation_limit":12,"receipt_history_offset":0,"receipt_history_limit":12}))
            } else {
                request("task", json!({"root":roots[selected],"id":"same-task","action":"get"}))
            };
            assert_eq!(app.operations.len(), 1);
            let operation = app.operations.last().expect("selected task read admitted");
            assert_eq!(operation.key, request_operation_key(&expected).0);
            assert!(!operation.mutating);
        }
    }

    fn incident_fixture(root: &str) -> Value {
        let project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb";
        json!({"success":true,"scope":"repository","root":root,"project_id":project_id,
            "state":"available","limit":INCIDENT_PREVIEW_LIMIT,"checked_entries":1,
            "returned_count":1,"invalid_count":0,"capped":false,"complete":true,
            "incidents":[{"incident_id":"inc-synthetic","project_id":project_id,
                "operation_class":"tool","error_class":"SyntheticError","resolved":false,
                "ignored":false,"updated_at":1_700_000_000}]})
    }

    #[test]
    fn rootless_incidents_use_only_bounded_scoped_preview() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Incidents").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        let root = std::env::temp_dir().join("incident-preview").to_string_lossy().into_owned();
        assert_eq!(incident_preview_request(&root), Some(request("incident_list",
            json!({"root":root,"preview":true,"limit":INCIDENT_PREVIEW_LIMIT}))));
        assert!(incident_preview_request("").is_none());
        assert!(incident_preview_request("relative").is_none());
        assert!(catalog_page_request(&root, 0, "", "", CatalogKind::Incidents).is_none());
    }

    #[test]
    fn incident_preview_binds_root_project_and_honest_coverage_no_pagination() {
        let root = std::env::temp_dir().join("incident-preview").to_string_lossy().into_owned();
        let valid = incident_fixture(&root);
        let complete = incident_preview(&valid, &root).unwrap();
        assert!(complete.complete && complete.initialized);
        assert_eq!(complete.rows.len(), 1);
        assert!(incident_preview(&valid, "/different-root").is_none());
        let mut wrong = valid.clone();
        wrong["incidents"][0]["project_id"] = json!("2c87f406-0385-4da9-bf44-e76c1e49b423");
        assert!(incident_preview(&wrong, &root).is_none());
        let mut capped = valid.clone();
        capped["checked_entries"] = json!(INCIDENT_PREVIEW_LIMIT);
        capped["invalid_count"] = json!(INCIDENT_PREVIEW_LIMIT - 1);
        capped["capped"] = json!(true);
        assert!(incident_preview(&capped, &root).is_none()); // fake complete
        capped["complete"] = json!(false);
        assert!(incident_preview(&capped, &root).unwrap().capped);
        let unknown = json!({"success":true,"scope":"repository","root":root,"project_id":null,
            "state":"not_initialized","limit":INCIDENT_PREVIEW_LIMIT,"checked_entries":0,
            "returned_count":0,"invalid_count":0,"capped":false,"complete":false,"incidents":[]});
        let uninitialized = incident_preview(&unknown, &root).unwrap();
        assert!(!uninitialized.initialized && !uninitialized.complete);
        let mut state = State::default();
        state.sync(Some((1,1)));
        state.projects.insert(root.clone(), Project::new("Preview".into()));
        state.accept(Job::IncidentPreview {root:root.clone()}, Ok(capped));
        assert!(state.projects[&root].loaded && state.projects[&root].partial);
        assert!(state.projects[&root].total.is_none());
        state.more(&root);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn incidents_catalog_opens_owning_project_not_arbitrary_sample_detail() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Incidents").unwrap();
        let key = app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted = true;
        app.global_tasks.inventory_loaded = true;
        let roots: Vec<String> = ["incidents-a", "incidents-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(), Project::new(root.clone()));
            app.global_tasks.accept(Job::IncidentPreview {root:root.clone()}, Ok(incident_fixture(root)));
        }
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1100.0))),
                events, ..Default::default()
            }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 { frame(&mut app, vec![]); }
        let tree = frame(&mut app, vec![]);
        let mut buttons: Vec<_> = tree.nodes.iter().filter(|(_, node)|
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project incidents") && !node.is_disabled())
            .filter_map(|(_, node)| node.bounds()).collect();
        buttons.sort_by(|a, b| a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(), 2);
        let button = buttons[1];
        let pos = egui::pos2((button.x0 + button.x1) as f32 * 0.5, (button.y0 + button.y1) as f32 * 0.5);
        frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true, false] {
            frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.current(), "Incidents");
        assert_eq!(app.repo, roots[1]);
        assert!(app.entity.is_empty());
        let expected = request("incident_list", json!({"root":roots[1],
            "status":app.incident_status,"limit":app.incident_limit}));
        let operation = app.operations.last().expect("selected project incident inventory read admitted");
        assert_eq!(operation.key, request_operation_key(&expected).0);
        assert!(!operation.mutating);
    }

    fn lease_fixture(root: &str) -> Value {
        json!({"success":true,"scope":"physical_repository","root":root,"limit":LEASE_PREVIEW_LIMIT,
            "observed_at":1_700_000_000,"waits_included":false,"checked_rows":2,
            "returned_count":2,"invalid_count":0,"capped":false,"complete":true,
            "leases":[{"lease_id":"lease_same","owner":"synthetic-agent","root":root,"path":"src/a.rs",
                "purpose":"Synthetic work","expires_at":1_700_000_100},
                {"lease_id":"lease_same","owner":"synthetic-agent","root":root,"path":"src/b.rs",
                "purpose":"Synthetic work","expires_at":1_700_000_100}]})
    }

    #[test]
    fn rootless_file_leases_use_only_physical_bounded_preview() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("File leases").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        let root = std::env::temp_dir().join("lease-preview").to_string_lossy().into_owned();
        assert_eq!(lease_preview_request(&root), Some(request("read",
            json!({"view":"File leases","root":root,"preview":true,"limit":LEASE_PREVIEW_LIMIT}))));
        assert!(lease_preview_request("relative").is_none());
        assert!(catalog_page_request(&root, 0, "", "", CatalogKind::FileLeases).is_none());
    }

    #[test]
    fn checkout_lease_preview_counts_paths_not_ids_and_rejects_foreign_or_expired_rows() {
        let root = std::env::temp_dir().join("lease-preview").to_string_lossy().into_owned();
        let valid = lease_fixture(&root);
        let preview = lease_preview(&valid, &root).unwrap();
        assert_eq!(preview.rows.len(), 2);
        assert_eq!(preview.rows[0].id, preview.rows[1].id);
        assert!(preview.complete);
        let mut wrong = valid.clone();
        wrong["leases"][1]["root"] = json!("foreign");
        assert!(lease_preview(&wrong, &root).is_none());
        wrong = valid.clone();
        wrong["leases"][1]["expires_at"] = json!(1_700_000_000);
        assert!(lease_preview(&wrong, &root).is_none());
        wrong = valid.clone();
        wrong["waits_included"] = json!(true);
        assert!(lease_preview(&wrong, &root).is_none());
        wrong = valid.clone();
        wrong["leases"][1]["path"] = json!("src/a.rs");
        assert!(lease_preview(&wrong, &root).is_none());
        let mut capped = valid.clone();
        capped["checked_rows"] = json!(LEASE_PREVIEW_LIMIT);
        capped["invalid_count"] = json!(LEASE_PREVIEW_LIMIT - 2);
        capped["capped"] = json!(true);
        assert!(lease_preview(&capped, &root).is_none());
        capped["complete"] = json!(false);
        assert!(lease_preview(&capped, &root).unwrap().capped);
        let mut state = State::default();
        state.sync(Some((1,1)));
        state.projects.insert(root.clone(), Project::new("Preview".into()));
        state.accept(Job::LeasePreview {root:root.clone()}, Ok(capped));
        assert!(state.projects[&root].partial && state.projects[&root].loaded);
        assert!(state.projects[&root].total.is_none());
        state.more(&root);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn lease_catalog_opens_exact_owning_project_not_a_release_action() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("File leases").unwrap();
        let key = app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted = true;
        app.global_tasks.inventory_loaded = true;
        let roots: Vec<String> = ["lease-a", "lease-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(), Project::new(root.clone()));
            app.global_tasks.accept(Job::LeasePreview {root:root.clone()}, Ok(lease_fixture(root)));
        }
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1100.0))),
                events, ..Default::default()
            }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 { frame(&mut app, vec![]); }
        let tree = frame(&mut app, vec![]);
        assert!(!tree.nodes.iter().any(|(_, node)| node.role() == egui::accesskit::Role::Button
            && node.label() == Some("Release lease")));
        let mut buttons: Vec<_> = tree.nodes.iter().filter(|(_, node)|
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project file reservations") && !node.is_disabled())
            .filter_map(|(_, node)| node.bounds()).collect();
        buttons.sort_by(|a, b| a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(), 2);
        let button = buttons[1];
        let pos = egui::pos2((button.x0 + button.x1) as f32 * 0.5, (button.y0 + button.y1) as f32 * 0.5);
        frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true, false] {
            frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.current(), "File leases");
        assert_eq!(app.repo, roots[1]);
        let operation = app.operations.last().expect("selected project file reservation read admitted");
        assert_eq!(operation.key, request_operation_key(&app.current_read_request()).0);
        assert!(!operation.mutating);
    }

    #[test]
    fn rootless_worktrees_load_registered_inventory_only() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Worktrees").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        let root = std::env::temp_dir().join("checkout").to_string_lossy().into_owned();
        assert!(catalog_page_request(&root, 0, "", "", CatalogKind::Worktrees).is_none());
    }

    #[test]
    fn registry_checkout_metadata_is_not_a_full_git_worktree_inventory() {
        let roots: Vec<String> = ["check-a", "check-b", "check-missing", "check-alias"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        let common = std::env::temp_dir().join("common.git").to_string_lossy().into_owned();
        let data = json!({"projects":[
            {"root":roots[0],"project":"Linked","root_available":true,"content_state":"indexed",
                "git_common_dir":common,"is_worktree":true},
            {"root":roots[1],"root_available":true,"content_state":"indexed","git_common_dir":roots[1],"is_worktree":false},
            {"root":roots[2],"root_available":false,"content_state":"unavailable","git_common_dir":common,"is_worktree":true},
            {"root":roots[3],"root_available":true,"content_state":"metadata_only_alias","git_common_dir":common,"is_worktree":true},
            {"root":roots[0],"root_available":true,"is_worktree":true},
            {"root":"relative","root_available":true}
        ]});
        let (projects, excluded) = checkout_inventory(&data).unwrap();
        assert_eq!(projects.len(), 4);
        assert_eq!(excluded.len(), 2);
        let linked = projects[&roots[0]].checkout_preview.as_ref().unwrap();
        assert_eq!(linked.linked_marker, Some(true));
        assert_eq!(linked.common_hint.as_deref(), Some(common.as_str()));
        assert!(linked.usable());
        assert_eq!(projects[&roots[1]].checkout_preview.as_ref().unwrap().linked_marker, Some(false));
        for root in &roots[2..] {
            let item = projects[root].checkout_preview.as_ref().unwrap();
            assert!(item.linked_marker.is_none() && !item.usable());
        }
        let mut state = State::default();
        state.sync(Some((1,1)));
        state.accept(Job::CheckoutInventory, Ok(data));
        assert!(state.inventory_loaded && state.queue.is_empty());
        state.more(&roots[0]);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn worktree_registry_opens_one_actual_scoped_worktree_inventory() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Worktrees").unwrap();
        let key = app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted = true;
        let roots: Vec<String> = ["checkout-a", "checkout-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        app.global_tasks.accept(Job::CheckoutInventory, Ok(json!({"projects":[
            {"root":roots[0],"root_available":true,"content_state":"indexed","git_common_dir":roots[0],"is_worktree":false},
            {"root":roots[1],"root_available":true,"content_state":"indexed","git_common_dir":roots[0],"is_worktree":true}
        ]})));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1100.0))),
                events, ..Default::default()
            }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 { frame(&mut app, vec![]); }
        let tree = frame(&mut app, vec![]);
        let mut buttons: Vec<_> = tree.nodes.iter().filter(|(_, node)|
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project worktrees") && !node.is_disabled())
            .filter_map(|(_, node)| node.bounds()).collect();
        buttons.sort_by(|a, b| a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(), 2);
        let button = buttons[1];
        let pos = egui::pos2((button.x0 + button.x1) as f32 * 0.5, (button.y0 + button.y1) as f32 * 0.5);
        frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true, false] {
            frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.current(), "Worktrees");
        assert_eq!(app.repo, roots[1]);
        let operation = app.operations.last().expect("explicit selected project worktree inventory read admitted");
        assert_eq!(operation.key, request_operation_key(&app.current_read_request()).0);
        assert!(!operation.mutating);
    }

    fn config_fixture(root: &str) -> Value {
        json!({"success":true,"scope":"checkout_config_metadata","root":root,
            "project_layer":"present","worktree_layer":"missing","effective_settings_checked":false})
    }

    #[test]
    fn rootless_project_config_reads_only_checkout_file_metadata() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Project config").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert_eq!(app.global_tasks.queue.pop_front(), Some(Job::Inventory));
        let root = std::env::temp_dir().join("config").to_string_lossy().into_owned();
        assert_eq!(config_preview_request(&root), Some(request("project_config", json!({
            "root":root,"metadata_preview":true}))));
        assert!(config_preview_request("relative").is_none());
        assert!(catalog_page_request(&root, 0, "", "", CatalogKind::ProjectConfig).is_none());
        app.global_tasks.accept(Job::Inventory, Ok(json!({"projects":[
            {"root":root,"root_available":true,"content_state":"indexed"}
        ]})));
        assert_eq!(app.global_tasks.queue.pop_front(), Some(Job::Page {root,offset:0}));
        assert!(app.global_tasks.queue.is_empty());
    }

    #[test]
    fn configuration_metadata_distinguishes_unverified_file_states_and_rejects_foreign_receipts() {
        let root = std::env::temp_dir().join("config").to_string_lossy().into_owned();
        let data = config_fixture(&root);
        let parsed = config_preview(&data, &root).unwrap();
        assert_eq!(parsed.project, ConfigLayer::Present);
        assert_eq!(parsed.worktree, ConfigLayer::Missing);
        for (marker, expected) in [("unknown",ConfigLayer::Unknown),("over_limit",ConfigLayer::OverLimit),
            ("nonregular",ConfigLayer::Nonregular)] {
            let mut receipt = data.clone();
            receipt["project_layer"] = json!(marker);
            assert_eq!(config_preview(&receipt,&root).unwrap().project, expected);
        }
        for (key, wrong) in [("root",json!("foreign")),("scope",json!("repository")),
            ("effective_settings_checked",json!(true)),("project_layer",json!("valid"))] {
            let mut receipt=data.clone();
            receipt[key]=wrong;
            assert!(config_preview(&receipt,&root).is_none());
        }
        let mut receipt=data.clone();
        receipt["settings"]=json!({});
        assert!(config_preview(&receipt,&root).is_none());
        let mut state=State::default();
        state.projects.insert(root.clone(),Project::new(root.clone()));
        let mut unknown=data.clone();
        unknown["worktree_layer"]=json!("unknown");
        state.accept(Job::ConfigPreview {root:root.clone()},Ok(unknown));
        assert!(state.projects[&root].partial && state.projects[&root].loaded);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn config_catalog_opens_exact_project_editor_only_on_explicit_button() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Project config").unwrap();
        let key = app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted = true;
        app.global_tasks.inventory_loaded = true;
        let roots: Vec<String> = ["config-a","config-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(),Project::new(root.clone()));
            app.global_tasks.accept(Job::ConfigPreview {root:root.clone()},Ok(config_fixture(root)));
        }
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1100.0))),
                events, ..Default::default()
            }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 { frame(&mut app,vec![]); }
        let tree=frame(&mut app,vec![]);
        let mut buttons:Vec<_>=tree.nodes.iter().filter(|(_,node)|
            node.role()==egui::accesskit::Role::Button
                && node.label()==Some("Open project configuration") && !node.is_disabled())
            .filter_map(|(_,node)|node.bounds()).collect();
        buttons.sort_by(|a,b|a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(),2);
        let button=buttons[1];
        let pos=egui::pos2((button.x0+button.x1) as f32 * 0.5,(button.y0+button.y1) as f32 * 0.5);
        frame(&mut app,vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true,false] {
            frame(&mut app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
                pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.current(),"Project config");
        assert_eq!(app.repo,roots[1]);
        let operation=app.operations.last().expect("explicit selected project editor inventory read admitted");
        assert_eq!(operation.key,request_operation_key(&app.current_read_request()).0);
        assert!(!operation.mutating);
    }

    fn briefing_fixture(root: &str) -> Value {
        json!({"success":true,"root":root,"active_tasks":[
            {"task_id":"same-task","goal":"Synthetic goal","status":"active","phase":"work"}],
            "active_tasks_preview":{"state":"loaded","scope":"recorded_checkout_tasks","limit":5,
                "complete":true,"returned_count":1,"has_more":false}})
    }

    #[test]
    fn rootless_session_briefing_reads_only_active_task_metadata() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Session briefing").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Inventory));
        let root=std::env::temp_dir().join("briefing").to_string_lossy().into_owned();
        assert_eq!(briefing_preview_request(&root),Some(request("session_briefing",json!({
            "root":root,"include":["active_tasks"]}))));
        assert!(briefing_preview_request("relative").is_none());
        assert!(catalog_page_request(&root,0,"","",CatalogKind::SessionBriefing).is_none());
        app.global_tasks.accept(Job::Inventory,Ok(json!({"projects":[
            {"root":root,"root_available":true,"content_state":"indexed"}
        ]})));
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Page {root,offset:0}));
        assert!(app.global_tasks.queue.is_empty());
    }

    #[test]
    fn briefing_preview_rejects_foreign_or_unbounded_rows_and_preserves_unknown() {
        let root=std::env::temp_dir().join("briefing").to_string_lossy().into_owned();
        let data=briefing_fixture(&root);
        let parsed=briefing_preview(&data,&root).unwrap();
        assert!(parsed.known && parsed.complete && parsed.rows.len()==1);
        let mut receipt=data.clone();
        receipt["root"]=json!("foreign");
        assert!(briefing_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["active_tasks"][0]["status"]=json!("completed");
        assert!(briefing_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["board"]=json!({});
        assert!(briefing_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["active_tasks"]=json!([]);
        receipt["active_tasks_preview"]=json!({"state":"unknown","scope":"recorded_checkout_tasks","limit":5,
            "complete":false,"returned_count":0,"has_more":null});
        let parsed=briefing_preview(&receipt,&root).unwrap();
        assert!(!parsed.known && !parsed.complete && parsed.rows.is_empty());
        let mut state=State::default();
        state.projects.insert(root.clone(),Project::new(root.clone()));
        state.accept(Job::BriefingPreview {root:root.clone()},Ok(receipt));
        assert!(state.projects[&root].partial && state.projects[&root].loaded);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn briefing_catalog_opens_exact_project_task_not_a_foreign_same_id() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Session briefing").unwrap();
        let key=app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted=true;
        app.global_tasks.inventory_loaded=true;
        let roots:Vec<String>=["briefing-a","briefing-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(),Project::new(root.clone()));
            app.global_tasks.accept(Job::BriefingPreview {root:root.clone()},Ok(briefing_fixture(root)));
        }
        let ctx=egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame=|app:&mut Desktop,events:Vec<egui::Event>| {
            crate::run_ui_frame(&ctx,egui::RawInput {
                screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1440.0,1100.0))),
                events,..Default::default()
            },|ui|app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 {frame(&mut app,vec![]);}
        let tree=frame(&mut app,vec![]);
        let mut buttons:Vec<_>=tree.nodes.iter().filter(|(_,node)|
            node.role()==egui::accesskit::Role::Button && node.label()==Some("Open task details") && !node.is_disabled())
            .filter_map(|(_,node)|node.bounds()).collect();
        buttons.sort_by(|a,b|a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(),2);
        let button=buttons[1];
        let pos=egui::pos2((button.x0+button.x1) as f32*0.5,(button.y0+button.y1) as f32*0.5);
        frame(&mut app,vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true,false] {frame(&mut app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
            pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
        }]);}
        assert_eq!(app.current(),"Tasks");
        assert_eq!(app.repo,roots[1]);
        assert_eq!(app.entity,"same-task");
        assert!(app.operations.iter().all(|op|!op.mutating));
    }

    fn board_fixture(root: &str) -> Value {
        json!({"success":true,"scope":"recorded_checkout_board_metadata","root":root,
            "task_limit":5,"section_limit":3,"checked_tasks":1,"invalid_tasks":0,"more_tasks":false,
            "complete":true,"tasks":[{"task_id":"same-task","status":"active","updated_at":1700000000,
                "sections":[{"section":"design","timestamp":1700000000,"version":2}],
                "checked_sections":1,"invalid_sections":0,"more_sections":false,"sections_complete":true}]})
    }

    #[test]
    fn rootless_task_blackboard_reads_only_recorded_checkout_metadata() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Task blackboard").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Inventory));
        let root=std::env::temp_dir().join("board").to_string_lossy().into_owned();
        assert_eq!(board_preview_request(&root),Some(request("task_page",json!({
            "root":root,"board_metadata_preview":true}))));
        assert!(board_preview_request("relative").is_none());
        assert!(catalog_page_request(&root,0,"","",CatalogKind::TaskBlackboard).is_none());
        app.global_tasks.accept(Job::Inventory,Ok(json!({"projects":[
            {"root":root,"root_available":true,"content_state":"indexed"}
        ]})));
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Page {root,offset:0}));
        assert!(app.global_tasks.queue.is_empty());
    }

    #[test]
    fn board_metadata_rejects_foreign_payload_or_false_coverage_and_keeps_empty_distinct() {
        let root=std::env::temp_dir().join("board").to_string_lossy().into_owned();
        let data=board_fixture(&root);
        let parsed=board_preview(&data,&root).unwrap();
        assert!(parsed.complete && parsed.tasks[0].sections[0].version==2);
        let mut receipt=data.clone();
        receipt["root"]=json!("foreign");
        assert!(board_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["tasks"][0]["sections"][0]["content"]=json!("not metadata");
        assert!(board_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["tasks"][0]["more_sections"]=json!(true);
        assert!(board_preview(&receipt,&root).is_none());
        let mut empty=data.clone();
        empty["tasks"][0]["sections"]=json!([]);
        empty["tasks"][0]["checked_sections"]=json!(0);
        let parsed=board_preview(&empty,&root).unwrap();
        assert!(parsed.complete && parsed.tasks[0].complete && parsed.tasks[0].sections.is_empty());
        let mut invalid=empty.clone();
        invalid["tasks"][0]["checked_sections"]=json!(1);
        invalid["tasks"][0]["invalid_sections"]=json!(1);
        invalid["tasks"][0]["sections_complete"]=json!(false);
        invalid["complete"]=json!(false);
        let mut state=State::default();
        state.projects.insert(root.clone(),Project::new(root.clone()));
        state.accept(Job::BoardPreview {root:root.clone()},Ok(invalid));
        assert!(state.projects[&root].partial && state.projects[&root].loaded);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn board_metadata_opens_exact_owning_task_board_not_same_id_in_other_project() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Task blackboard").unwrap();
        let key=app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted=true;
        app.global_tasks.inventory_loaded=true;
        let roots:Vec<String>=["board-a","board-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(),Project::new(root.clone()));
            app.global_tasks.accept(Job::BoardPreview {root:root.clone()},Ok(board_fixture(root)));
        }
        let ctx=egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame=|app:&mut Desktop,events:Vec<egui::Event>| {
            crate::run_ui_frame(&ctx,egui::RawInput {
                screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1440.0,1100.0))),
                events,..Default::default()
            },|ui|app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 {frame(&mut app,vec![]);}
        let tree=frame(&mut app,vec![]);
        let mut buttons:Vec<_>=tree.nodes.iter().filter(|(_,node)|
            node.role()==egui::accesskit::Role::Button && node.label()==Some("Open task board") && !node.is_disabled())
            .filter_map(|(_,node)|node.bounds()).collect();
        buttons.sort_by(|a,b|a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(),2);
        let button=buttons[1];
        let pos=egui::pos2((button.x0+button.x1) as f32*0.5,(button.y0+button.y1) as f32*0.5);
        frame(&mut app,vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true,false] {frame(&mut app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
            pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
        }]);}
        assert_eq!(app.current(),"Task blackboard");
        assert_eq!(app.repo,roots[1]);
        let expected=request("task_blackboard",json!({"root":roots[1],"task_id":"same-task","board_id":"","section":""}));
        assert_eq!(app.insight_request(),Some(expected.clone()));
        let operation=app.operations.last().expect("explicit selected board read admitted");
        assert_eq!(operation.key,request_operation_key(&expected).0);
        assert!(!operation.mutating);
    }

    fn event_metadata_fixture(root: &str) -> Value {
        json!({"success":true,"scope":"recorded_checkout_event_metadata","root":root,
            "task_limit":5,"event_scan_limit":10,"event_limit":3,"checked_tasks":1,"invalid_tasks":0,
            "more_tasks":false,"task_sample_complete":true,"tasks":[{"task_id":"same-task","status":"active",
            "updated_at":1700000000,"events":[{"sequence":4,"kind":"task.checkpointed","created_at":1700000000}],
            "more_proven_in_sample":false}]})
    }

    #[test]
    fn rootless_agent_events_use_metadata_and_never_auto_follow_empty_scope() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        app.auto_live=true;
        app.last_live=std::time::Instant::now()-std::time::Duration::from_secs(2);
        (app.page,app.view)=view_destination("Agent event stream").unwrap();
        let ctx=egui::Context::default();
        theme::install(&ctx);
        app.read_after_navigation(&ctx);
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Inventory));
        let root=std::env::temp_dir().join("events").to_string_lossy().into_owned();
        assert_eq!(event_metadata_request(&root),Some(request("task_page",json!({
            "root":root,"event_metadata_preview":true}))));
        assert!(event_metadata_request("relative").is_none());
        assert!(catalog_page_request(&root,0,"","",CatalogKind::AgentEventStream).is_none());
        app.global_tasks.accept(Job::Inventory,Ok(json!({"projects":[
            {"root":root,"root_available":true,"content_state":"indexed"}
        ]})));
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Page {root,offset:0}));
        let _ = crate::run_ui_frame(&ctx,egui::RawInput {focused:true,..Default::default()},|ui|app.render_ui(ui));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn event_metadata_rejects_unproven_kind_foreign_root_and_payload_without_inventing_empty_stream() {
        let root=std::env::temp_dir().join("events").to_string_lossy().into_owned();
        let data=event_metadata_fixture(&root);
        let parsed=event_metadata_preview(&data,&root).unwrap();
        assert_eq!(parsed.tasks[0].events[0].sequence,4);
        let mut receipt=data.clone();
        receipt["root"]=json!("foreign");
        assert!(event_metadata_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["tasks"][0]["events"][0]["kind"]=json!("task.heartbeat");
        assert!(event_metadata_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["tasks"][0]["events"][0]["payload"]=json!("not metadata");
        assert!(event_metadata_preview(&receipt,&root).is_none());
        let mut receipt=data.clone();
        receipt["tasks"][0]["events"].as_array_mut().unwrap().push(json!({
            "sequence":4,"kind":"task.created","created_at":1700000000}));
        assert!(event_metadata_preview(&receipt,&root).is_none());
        let mut empty=data.clone();
        empty["tasks"][0]["events"]=json!([]);
        let parsed=event_metadata_preview(&empty,&root).unwrap();
        assert!(parsed.task_sample_complete && parsed.tasks[0].events.is_empty());
        assert!(!parsed.tasks[0].more_proven);
    }

    #[test]
    fn event_metadata_opens_exact_scope_and_task_stream_only_on_explicit_click() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        app.auto_live=false;
        (app.page,app.view)=view_destination("Agent event stream").unwrap();
        let key=app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted=true;
        app.global_tasks.inventory_loaded=true;
        let roots:Vec<String>=["events-a","events-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(),Project::new(root.clone()));
            app.global_tasks.accept(Job::EventPreview {root:root.clone()},Ok(event_metadata_fixture(root)));
        }
        let ctx=egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame=|app:&mut Desktop,events:Vec<egui::Event>| {
            crate::run_ui_frame(&ctx,egui::RawInput {
                screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1440.0,1100.0))),
                events,..Default::default()
            },|ui|app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 {frame(&mut app,vec![]);}
        let tree=frame(&mut app,vec![]);
        let mut buttons:Vec<_>=tree.nodes.iter().filter(|(_,node)|
            node.role()==egui::accesskit::Role::Button && node.label()==Some("Open scoped task stream") && !node.is_disabled())
            .filter_map(|(_,node)|node.bounds()).collect();
        buttons.sort_by(|a,b|a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(),2);
        let button=buttons[1];
        let pos=egui::pos2((button.x0+button.x1) as f32*0.5,(button.y0+button.y1) as f32*0.5);
        frame(&mut app,vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true,false] {frame(&mut app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
            pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
        }]);}
        assert_eq!(app.current(),"Agent event stream");
        assert_eq!(app.repo,roots[1]);
        assert_eq!(app.stream_id,"task:same-task");
        assert_eq!(app.event_cursor,0);
        let expected=request("event_page",json!({"root":roots[1],"stream":"task:same-task","after":0}));
        let operation=app.operations.last().expect("explicit selected event stream read admitted");
        assert_eq!(operation.key,request_operation_key(&expected).0);
        assert!(!operation.mutating);
    }

    fn cached_changes_fixture(root: &str) -> Value {
        json!({"success":true,"scope":"recorded_root_git_observation","root":root,"state":"observed",
            "observed_at":1700000000,"head":"a".repeat(40),"head_state":"known","dirty":true,
            "changed_paths":3,"fingerprint_truncated":false,"current_state_checked":false})
    }

    #[test]
    fn rootless_changes_use_only_cached_git_metadata() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Changes & commits").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Inventory));
        let root=std::env::temp_dir().join("changes").to_string_lossy().into_owned();
        assert_eq!(cached_changes_request(&root),Some(request("read",json!({
            "view":"Changes & commits","root":root,"cached_git_metadata":true}))));
        assert!(cached_changes_request("relative").is_none());
        assert!(catalog_page_request(&root,0,"","",CatalogKind::Changes).is_none());
        app.global_tasks.accept(Job::Inventory,Ok(json!({"projects":[
            {"root":root,"root_available":true,"content_state":"indexed"}
        ]})));
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Page {root,offset:0}));
        assert!(app.global_tasks.queue.is_empty());
    }

    #[test]
    fn cached_git_observation_never_treats_unknown_as_clean_or_current() {
        let root=std::env::temp_dir().join("changes").to_string_lossy().into_owned();
        let data=cached_changes_fixture(&root);
        let Some(ChangePreview::Observed(observed))=cached_changes_preview(&data,&root) else {panic!("expected observation")};
        assert!(observed.dirty && observed.changed_paths==Some(3));
        let mut wrong=data.clone();
        wrong["root"]=json!("foreign");
        assert!(cached_changes_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["current_state_checked"]=json!(true);
        assert!(cached_changes_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["dirty"]=json!(false);
        assert!(cached_changes_preview(&wrong,&root).is_none());
        let unknown=json!({"success":true,"scope":"recorded_root_git_observation","root":root,
            "state":"unknown","observed_at":null,"head":null,"head_state":"unknown","dirty":null,
            "changed_paths":null,"fingerprint_truncated":null,"current_state_checked":false});
        assert!(matches!(cached_changes_preview(&unknown,&root),Some(ChangePreview::Unknown)));
        let mut state=State::default();
        state.projects.insert(root.clone(),Project::new(root.clone()));
        state.accept(Job::ChangePreview {root:root.clone()},Ok(unknown));
        assert!(state.projects[&root].partial && state.projects[&root].loaded);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn cached_changes_catalog_opens_only_explicit_selected_project_current_changes() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Changes & commits").unwrap();
        let key=app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted=true;
        app.global_tasks.inventory_loaded=true;
        let roots:Vec<String>=["changes-a","changes-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(),Project::new(root.clone()));
            app.global_tasks.accept(Job::ChangePreview {root:root.clone()},Ok(cached_changes_fixture(root)));
        }
        let ctx=egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame=|app:&mut Desktop,events:Vec<egui::Event>| {
            crate::run_ui_frame(&ctx,egui::RawInput {
                screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1440.0,1100.0))),
                events,..Default::default()
            },|ui|app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 {frame(&mut app,vec![]);}
        let tree=frame(&mut app,vec![]);
        let mut buttons:Vec<_>=tree.nodes.iter().filter(|(_,node)|
            node.role()==egui::accesskit::Role::Button && node.label()==Some("Open current project changes") && !node.is_disabled())
            .filter_map(|(_,node)|node.bounds()).collect();
        buttons.sort_by(|a,b|a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(),2);
        let button=buttons[1];
        let pos=egui::pos2((button.x0+button.x1) as f32*0.5,(button.y0+button.y1) as f32*0.5);
        frame(&mut app,vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true,false] {frame(&mut app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
            pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
        }]);}
        assert_eq!(app.current(),"Changes & commits");
        assert_eq!(app.repo,roots[1]);
        let operation=app.operations.last().expect("explicit selected project change inventory read");
        assert_eq!(operation.key,request_operation_key(&app.changes.request(&app.repo,&app.entity)).0);
        assert!(!operation.mutating);
    }

    fn knowledge_metadata_fixture(root: &str) -> Value {
        let kinds:Vec<Value>=["requirement","process","entity","feature","business_rule","observation",
            "integration","glossary","runbook","finding","review"].into_iter().map(|kind| {
            if kind=="requirement" {
                json!({"kind":kind,"state":"available","checked":1,"invalid":0,"capped":false,
                    "deferred":false,"records":[{"record_id":"sample","layer":"intended"}],"complete":true})
            } else {
                json!({"kind":kind,"state":"missing","checked":0,"invalid":0,"capped":false,
                    "deferred":false,"records":[],"complete":true})
            }
        }).collect();
        json!({"success":true,"scope":"declared_knowledge_metadata","root":root,"record_limit":12,"kind_limit":2,
            "project_id":"12345678-1234-1234-1234-123456789abc","mode":"shared","state":"available",
            "checked_records":1,"invalid_records":0,"complete":true,"kinds":kinds,
            "business_declaration_sample":{"records":1,"review_markers_recorded":0,"complete":true}})
    }

    #[test]
    fn rootless_knowledge_reads_only_bounded_declaration_metadata() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Knowledge").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Inventory));
        let root=std::env::temp_dir().join("knowledge").to_string_lossy().into_owned();
        assert_eq!(knowledge_metadata_request(&root),Some(request("read",json!({
            "view":"Knowledge","root":root,"knowledge_metadata_preview":true}))));
        assert!(knowledge_metadata_request("relative").is_none());
        assert!(catalog_page_request(&root,0,"","",CatalogKind::Knowledge).is_none());
        app.global_tasks.accept(Job::Inventory,Ok(json!({"projects":[
            {"root":root,"root_available":true,"content_state":"indexed"}
        ]})));
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Page {root,offset:0}));
        assert!(app.global_tasks.queue.is_empty());
    }

    #[test]
    fn declaration_metadata_rejects_foreign_payload_or_false_totals_and_preserves_partial() {
        let root=std::env::temp_dir().join("knowledge").to_string_lossy().into_owned();
        let data=knowledge_metadata_fixture(&root);
        let parsed=knowledge_metadata_preview(&data,&root).unwrap();
        assert!(parsed.initialized && parsed.complete && parsed.checked==1);
        assert_eq!(parsed.kinds[0].rows[0].id,"sample");
        let business=parsed.business.as_ref().unwrap();
        assert_eq!((business.records,business.review_markers_recorded,business.complete),(1,0,true));
        let mut wrong=data.clone();
        wrong["business_declaration_sample"]["records"]=json!(0);
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["business_declaration_sample"]["records"]=json!(2);
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["business_declaration_sample"]["review_markers_recorded"]=json!(2);
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["business_declaration_sample"]["complete"]=json!(false);
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let mut partial=data.clone();
        partial["kinds"][5]=json!({"kind":"observation","state":"available","checked":1,"invalid":0,
            "capped":true,"deferred":false,"records":[{"record_id":"unknown-domain","layer":"observed"}],"complete":false});
        partial["checked_records"]=json!(2);
        partial["complete"]=json!(false);
        partial["business_declaration_sample"]=json!({"records":1,"review_markers_recorded":1,"complete":false});
        let partial_parsed=knowledge_metadata_preview(&partial,&root).unwrap();
        assert!(!partial_parsed.business.as_ref().unwrap().complete);
        partial["business_declaration_sample"]["records"]=json!(2);
        assert!(knowledge_metadata_preview(&partial,&root).is_some());
        partial["business_declaration_sample"]["complete"]=json!(true);
        assert!(knowledge_metadata_preview(&partial,&root).is_none());
        let mut wrong=data.clone();
        wrong["root"]=json!("foreign");
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["kinds"][0]["records"][0]["statement"]=json!("not metadata");
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["checked_records"]=json!(0);
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["kinds"][1]["kind"]=json!("requirement");
        assert!(knowledge_metadata_preview(&wrong,&root).is_none());
        let missing=json!({"success":true,"scope":"declared_knowledge_metadata","root":root,
            "record_limit":12,"kind_limit":2,"project_id":null,"mode":null,"state":"not_initialized",
            "checked_records":0,"invalid_records":0,"complete":false,"kinds":[],"business_declaration_sample":null});
        let parsed=knowledge_metadata_preview(&missing,&root).unwrap();
        assert!(!parsed.initialized && !parsed.complete && parsed.business.is_none());
        let mut state=State::default();
        state.projects.insert(root.clone(),Project::new(root.clone()));
        state.accept(Job::KnowledgePreview {root:root.clone()},Ok(missing));
        assert!(state.projects[&root].partial && state.projects[&root].loaded);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn declaration_catalog_opens_exact_project_knowledge_without_automatic_query() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Knowledge").unwrap();
        let key=app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted=true;
        app.global_tasks.inventory_loaded=true;
        let roots:Vec<String>=["knowledge-a","knowledge-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(),Project::new(root.clone()));
            app.global_tasks.accept(Job::KnowledgePreview {root:root.clone()},Ok(knowledge_metadata_fixture(root)));
        }
        let ctx=egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame=|app:&mut Desktop,events:Vec<egui::Event>| {
            crate::run_ui_frame(&ctx,egui::RawInput {
                screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1440.0,1100.0))),
                events,..Default::default()
            },|ui|app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 {frame(&mut app,vec![]);}
        let tree=frame(&mut app,vec![]);
        let business_label="Business declarations in sample: 1; with review marker: 0";
        // AccessKit also exposes the text runs belonging to each label.
        assert_eq!(tree.nodes.iter().filter(|(_,node)|
            node.role()!=egui::accesskit::Role::TextRun &&
            node.label().or_else(||node.value())==Some(business_label)
        ).count(),roots.len());
        let mut buttons:Vec<_>=tree.nodes.iter().filter(|(_,node)|
            node.role()==egui::accesskit::Role::Button && node.label()==Some("Open project knowledge") && !node.is_disabled())
            .filter_map(|(_,node)|node.bounds()).collect();
        buttons.sort_by(|a,b|a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(),2);
        let button=buttons[1];
        let pos=egui::pos2((button.x0+button.x1) as f32*0.5,(button.y0+button.y1) as f32*0.5);
        frame(&mut app,vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true,false] {frame(&mut app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
            pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
        }]);}
        assert_eq!(app.current(),"Knowledge");
        assert_eq!(app.repo,roots[1]);
        let expected=request("operator_catalog",json!({}));
        assert!(app.operations.iter().all(|op|!op.mutating));
        assert!(app.operations.iter().any(|op|op.key==request_operation_key(&expected).0));

        // Render the destination too. A query queued on entry would be invisible
        // to assertions limited to the catalog's pointer-release frame.
        frame(&mut app,vec![]);
        assert_eq!(app.current(),"Knowledge");
        assert_eq!(app.repo,roots[1]);
        assert!(app.operations.iter().all(|op|!op.mutating));
        assert!(app.operations.iter().all(|op|op.key==request_operation_key(&expected).0));
    }

    fn managed_metadata_fixture(root: &str) -> Value {
        json!({"success":true,"scope":"recorded_checkout_process_metadata","root":root,
            "task_limit":5,"process_limit":3,"registry_scan_limit":128,"checked_tasks":1,"invalid_tasks":0,
            "more_tasks":false,"task_sample_complete":true,"registry_observed":true,"registry_sample_limited":false,
            "live_status_checked":false,"tasks":[{"task_id":"same-task","status":"active","more_proven_in_sample":false,
                "processes":[{"daemon_id":"dmn_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","started_at":1700000000,
                    "expires_at":1700000100,"recorded_cleanup":"not_measured"}]}]})
    }

    #[test]
    fn rootless_managed_processes_read_only_passive_metadata() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Managed processes").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert!(app.global_tasks.attempted);
        assert!(app.operations.is_empty());
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Inventory));
        let root=std::env::temp_dir().join("processes").to_string_lossy().into_owned();
        assert_eq!(managed_metadata_request(&root),Some(request("task_page",json!({
            "root":root,"managed_process_metadata_preview":true}))));
        assert!(managed_metadata_request("relative").is_none());
        assert!(catalog_page_request(&root,0,"","",CatalogKind::ManagedProcesses).is_none());
        app.global_tasks.accept(Job::Inventory,Ok(json!({"projects":[
            {"root":root,"root_available":true,"content_state":"indexed"}
        ]})));
        assert_eq!(app.global_tasks.queue.pop_front(),Some(Job::Page {root,offset:0}));
        assert!(app.global_tasks.queue.is_empty());
    }

    #[test]
    fn process_metadata_rejects_live_claims_foreign_or_excess_fields_and_preserves_unavailable() {
        let root=std::env::temp_dir().join("processes").to_string_lossy().into_owned();
        let data=managed_metadata_fixture(&root);
        let parsed=managed_metadata_preview(&data,&root).unwrap();
        assert!(parsed.registry_observed && parsed.tasks[0].processes.len()==1);
        let mut wrong=data.clone();
        wrong["live_status_checked"]=json!(true);
        assert!(managed_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["root"]=json!("foreign");
        assert!(managed_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["tasks"][0]["processes"][0]["command"]=json!("not metadata");
        assert!(managed_metadata_preview(&wrong,&root).is_none());
        let mut wrong=data.clone();
        wrong["registry_observed"]=json!(false);
        assert!(managed_metadata_preview(&wrong,&root).is_none());
        let mut unknown=data.clone();
        unknown["registry_observed"]=json!(false);
        unknown["tasks"][0]["processes"]=json!([]);
        let parsed=managed_metadata_preview(&unknown,&root).unwrap();
        assert!(!parsed.registry_observed && parsed.tasks[0].processes.is_empty());
        let mut state=State::default();
        state.projects.insert(root.clone(),Project::new(root.clone()));
        state.accept(Job::ManagedPreview {root:root.clone()},Ok(unknown));
        assert!(state.projects[&root].partial && state.projects[&root].loaded);
        assert!(state.queue.is_empty());
    }

    #[test]
    fn managed_metadata_opens_exact_owning_task_process_view_only_on_click() {
        let mut app=Desktop::ready_for_test();
        app.repo.clear();
        app.service=Some(true);
        (app.page,app.view)=view_destination("Managed processes").unwrap();
        let key=app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted=true;
        app.global_tasks.inventory_loaded=true;
        let roots:Vec<String>=["processes-a","processes-b"].into_iter().map(|name|
            std::env::temp_dir().join(name).to_string_lossy().into_owned()).collect();
        for root in &roots {
            app.global_tasks.projects.insert(root.clone(),Project::new(root.clone()));
            app.global_tasks.accept(Job::ManagedPreview {root:root.clone()},Ok(managed_metadata_fixture(root)));
        }
        let ctx=egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame=|app:&mut Desktop,events:Vec<egui::Event>| {
            crate::run_ui_frame(&ctx,egui::RawInput {
                screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1440.0,1100.0))),
                events,..Default::default()
            },|ui|app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        for _ in 0..3 {frame(&mut app,vec![]);}
        let tree=frame(&mut app,vec![]);
        let mut buttons:Vec<_>=tree.nodes.iter().filter(|(_,node)|
            node.role()==egui::accesskit::Role::Button && node.label()==Some("Open task managed processes") && !node.is_disabled())
            .filter_map(|(_,node)|node.bounds()).collect();
        buttons.sort_by(|a,b|a.y0.total_cmp(&b.y0));
        assert_eq!(buttons.len(),2);
        let button=buttons[1];
        let pos=egui::pos2((button.x0+button.x1) as f32*0.5,(button.y0+button.y1) as f32*0.5);
        frame(&mut app,vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true,false] {frame(&mut app,vec![egui::Event::PointerMoved(pos),egui::Event::PointerButton {
            pos,button:egui::PointerButton::Primary,pressed,modifiers:egui::Modifiers::NONE,
        }]);}
        assert_eq!(app.current(),"Managed processes");
        assert_eq!(app.repo,roots[1]);
        let expected=request("daemon_status",json!({"root":roots[1],"task_id":"same-task","id":"","limit":100,"offset":0}));
        assert_eq!(app.insight_request(),Some(expected.clone()));
        let operation=app.operations.last().expect("explicit selected process status read");
        assert_eq!(operation.key,request_operation_key(&expected).0);
        assert!(!operation.mutating);
    }

    fn assembled_registry(projects: Vec<Value>, invalid: u64) -> Value {
        let total = projects.len() as u64;
        json!({"success":true,"scope":"all_projects","summary_scope":"assembled",
            "revision_scope":"authorized_registered_roots","inventory_revision":"a".repeat(64),
            "offset":0,"next_offset":null,"registered_count":total+invalid,
            "invalid_count":invalid,"total_projects":total,"projects":projects})
    }

    #[test]
    fn global_registry_coverage_distinguishes_empty_invalid_unknown_and_retained() {
        let empty = assembled_registry(vec![], 0);
        let invalid = assembled_registry(vec![], 3);
        assert_eq!(registry_coverage(&empty), Some(RegistryCoverage { registered:0, invalid:0 }));
        assert_eq!(empty_registry_label(registry_coverage(&empty)), "No registered projects.");
        assert_eq!(registry_coverage(&invalid), Some(RegistryCoverage { registered:3, invalid:3 }));
        assert_eq!(empty_registry_label(registry_coverage(&invalid)), "No valid project registrations.");
        let local = json!({"success":true,"projects":[],"snapshot_stale":true,
            "desktop_read_source":"local_registry_hub_unavailable","invalid_count":1});
        assert_eq!(registry_coverage(&local), None);
        assert_eq!(empty_registry_label(registry_coverage(&local)), "No project rows loaded.");
        for (field, malformed) in [
            ("registered_count",json!(4)), ("invalid_count",json!(true)), ("total_projects",json!(1)),
            ("inventory_revision",json!("invalid")), ("scope",json!("repository")),
            ("revision_scope",json!("other")), ("summary_scope",json!("page")), ("offset",json!(1)),
            ("next_offset",json!(1)), ("snapshot_stale",json!(true)),
            ("stale",json!(true)), ("dependency_status",json!({"preprocessing.status":{"degraded":true}})),
        ] {
            let mut receipt = invalid.clone();
            receipt[field] = malformed;
            assert_eq!(registry_coverage(&receipt), None, "{field}");
        }
        let root = std::env::temp_dir().join("coverage-mixed").to_string_lossy().into_owned();
        let mixed = assembled_registry(vec![json!({"root":root,"root_available":true,
            "content_state":"indexed","git_common_dir":root,"is_worktree":false})], 2);
        for job in [Job::Inventory, Job::CheckoutInventory] {
            let mut state = State::default();
            state.sync(Some((1,1)));
            state.start();
            state.queue.clear();
            state.accept(job.clone(), Ok(mixed.clone()));
            assert_eq!(state.current_registry_coverage(true), Some(RegistryCoverage { registered:3,invalid:2 }));
            assert_eq!(state.projects.len(),1);
            assert!(state.excluded.is_empty());
            assert_eq!(state.current_registry_coverage(false), None);
            state.queue.clear();
            state.start();
            assert_eq!(state.current_registry_coverage(true), None);
            state.queue.clear();
            state.accept(job.clone(), Err("offline".into()));
            assert_eq!(state.current_registry_coverage(true), None);
            assert_eq!(state.projects.len(),1, "failed refresh retains historical rows");
            state.start();
            state.queue.clear();
            state.accept(job.clone(), Ok(empty.clone()));
            assert_eq!(state.current_registry_coverage(true), registry_coverage(&empty));
            // Stopping per-project work does not erase the registry receipt.
            state.cancel();
            assert_eq!(state.current_registry_coverage(true), registry_coverage(&empty));
            state.start();
            state.cancel();
            assert_eq!(state.current_registry_coverage(true), None);
            // The late inventory of the cancelled refresh is never adopted.
            state.accept(job.clone(), Ok(invalid.clone()));
            assert_eq!(state.current_registry_coverage(true), None);
            state.sync(Some((1,2)));
            assert_eq!(state.current_registry_coverage(true), None);
        }
    }

    #[test]
    fn all_project_catalogs_render_truthful_registry_empty_states_in_both_languages() {
        use crate::settings::Locale;
        for (view, job) in [("Tasks",Job::Inventory), ("Incidents",Job::Inventory), ("Worktrees",Job::CheckoutInventory)] {
            for locale in [Locale::English, Locale::Czech] {
                for (receipt, expected, extra) in [
                    (assembled_registry(vec![],0), "No registered projects.", None),
                    (assembled_registry(vec![],3), "No valid project registrations.",
                        Some("Results exclude {invalid} invalid registrations.")),
                    (json!({"success":true,"projects":[],"snapshot_stale":true,
                        "desktop_read_source":"local_registry_hub_unavailable"}),
                        "No project rows loaded.", Some("Current registry coverage not confirmed.")),
                ] {
                    let mut app = Desktop::ready_for_test();
                    app.repo.clear();
                    app.service = Some(true);
                    app.locale = locale;
                    (app.page, app.view) = view_destination(view).unwrap();
                    let key = app.global_tasks_key();
                    app.global_tasks.sync(key);
                    app.global_tasks.attempted = true;
                    app.global_tasks.accept(job.clone(), Ok(receipt));
                    let ctx = egui::Context::default();
                    ctx.enable_accesskit();
                    theme::install(&ctx);
                    let frame = |app: &mut Desktop| {
                        crate::run_ui_frame(&ctx, egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0,1100.0))),
                            ..Default::default()
                        }, |ui| app.render_global_tasks(ui,&ctx)).platform_output.accesskit_update.unwrap()
                    };
                    for _ in 0..3 { frame(&mut app); }
                    let tree = frame(&mut app);
                    let visible = |label: &str| tree.nodes.iter().any(|(_,node)|
                        node.label().or_else(|| node.value()) == Some(label));
                    assert!(visible(translations::text(locale,expected)), "{view}: {expected}");
                    if expected != "No registered projects." {
                        assert!(!visible(translations::text(locale,"No registered projects.")));
                    }
                    if let Some(extra) = extra {
                        let label = translations::text(locale,extra).replace("{invalid}","3");
                        assert!(visible(&label), "{view}: {label}");
                    }
                    assert!(app.operations.is_empty(), "catalog renders without an extra scoped operation");
                }
            }
        }
    }

    #[test]
    fn global_tasks_controls_submit_stop_continue_and_open_exact_project() {
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.service = Some(true);
        (app.page, app.view) = view_destination("Tasks").unwrap();
        let key = app.global_tasks_key();
        app.global_tasks.sync(key);
        app.global_tasks.attempted = true;
        app.global_tasks.inventory_loaded = true;
        let root = std::env::temp_dir().join("global-ui-tasks").to_string_lossy().into_owned();
        let mut project = Project::new(root.clone());
        project.adopt(page(&task_page(&root, "same-task", 0, true, false), &root, 0).unwrap(), 0);
        app.global_tasks.projects.insert(root.clone(), project);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1440.0, 1100.0))),
                events, ..Default::default()
            }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        let click = |app: &mut Desktop, label: &str| {
            let tree = frame(app, vec![]);
            let bounds = tree.nodes.iter().find(|(_, node)| node.label() == Some(label) && !node.is_disabled()
                && (label != "Search tasks" || node.role() == egui::accesskit::Role::TextInput))
                .and_then(|(_, node)| node.bounds()).expect("visible enabled control");
            let pos = egui::pos2((bounds.x0 + bounds.x1) as f32 * 0.5, (bounds.y0 + bounds.y1) as f32 * 0.5);
            frame(app, vec![egui::Event::PointerMoved(pos)]);
            for pressed in [true, false] {
                frame(app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
                }]);
            }
        };
        for _ in 0..3 { frame(&mut app, vec![]); }
        click(&mut app, "Load more");
        assert!(app.global_tasks.busy());
        assert!(matches!(app.global_tasks.queue.front(), Some(Job::Page { root: selected, offset: 1 }) if selected == &root));
        click(&mut app, "Stop loading");
        assert!(app.global_tasks.cancelled);
        click(&mut app, "Search tasks");
        frame(&mut app, vec![egui::Event::Text("needle".into())]);
        assert_eq!(app.global_tasks.query, "needle");
        click(&mut app, "All statuses");
        click(&mut app, "Active");
        assert_eq!(app.global_tasks.status, "active");
        click(&mut app, "Search all projects");
        assert!(app.global_tasks.busy());
        assert_eq!(app.global_tasks.requested_query, "needle");
        assert_eq!(app.global_tasks.requested_status, "active");
        click(&mut app, "Stop loading");
        assert!(app.global_tasks.cancelled);
        assert!(app.global_tasks.queue.is_empty());
        click(&mut app, "Open project tasks");
        assert_eq!(app.repo, root);
        assert_eq!(app.current(), "Tasks");
    }

    #[test]
    fn global_inventory_keeps_every_available_project() {
        let projects: Vec<_> = (0..91).map(|i| json!({
            "root": format!("project-{i}"), "project": format!("Project {i}"),
            "root_available": true, "content_state": "indexed"
        })).collect();
        let (included, excluded) = inventory(&json!({"projects": projects})).unwrap();
        assert_eq!(included.len(), 91);
        assert!(excluded.is_empty());
    }

    fn task_page(root: &str, id: &str, offset: i64, more: bool, partial: bool) -> Value {
        json!({"success":true,"root":root,"offset":offset,"limit":PAGE,
            "next_offset":offset+1,"has_more":more,"query_truncated":partial,"count_scope":"repository",
            "total_count":2,"active_count":1,
            "tasks":[{"repo_root":root,"task_id":id,"status":"active","contract":{"goal":"work"}}]})
    }

    #[test]
    fn observed_task_counts_keep_independent_coverage_empty_unknown_and_overflow() {
        let mut projects = BTreeMap::new();
        let path = |name| std::env::temp_dir().join(name).to_string_lossy().into_owned();
        for (name, total, active, loaded, error) in [
            ("observed-a", Some(5), Some(2), true, None),
            ("observed-b", Some(0), None, true, None),
            ("observed-c", None, Some(1), true, None),
            ("failed", Some(999), Some(999), true, Some("offline")),
            ("not-loaded", Some(999), Some(999), false, None),
        ] {
            let mut project = Project::new(name.into());
            project.total = total;
            project.active = active;
            project.loaded = loaded;
            project.error = error.map(str::to_owned);
            // Row coverage can be partial while repository counts are exact.
            project.partial = true;
            projects.insert(path(name), project);
        }
        let mut relative = Project::new("relative".into());
        relative.loaded = true;
        relative.total = Some(999);
        relative.active = Some(999);
        projects.insert("relative".into(), relative);
        assert_eq!(observed_project_task_counts(&projects), [(Some(5), 2), (Some(3), 2)]);
        let mut too_large = Project::new("large".into());
        too_large.loaded = true;
        too_large.total = Some(u64::MAX);
        projects.insert(path("large"), too_large);
        assert_eq!(observed_project_task_counts(&projects), [(None, 3), (Some(3), 2)]);
        assert_eq!(observed_project_task_counts(&BTreeMap::new()), [(None, 0), (None, 0)]);
    }

    #[test]
    fn task_page_rejects_contradictory_repository_counts_without_losing_rows() {
        let root = std::env::temp_dir().join("contradictory-count").to_string_lossy().into_owned();
        let mut value = task_page(&root, "same", 0, false, false);
        value["total_count"] = json!(1);
        value["active_count"] = json!(2);
        let parsed = page(&value, &root, 0).unwrap();
        assert_eq!((parsed.total, parsed.active), (None, None));
        assert_eq!(parsed.rows.len(), 1);
        value["active_count"] = json!(0);
        let parsed = page(&value, &root, 0).unwrap();
        assert_eq!((parsed.total, parsed.active), (Some(1), Some(0)));
        value["total_count"] = Value::Null;
        let parsed = page(&value, &root, 0).unwrap();
        assert_eq!((parsed.total, parsed.active), (None, Some(0)));
    }

    #[test]
    fn task_inventory_can_browse_beyond_the_bounded_window() {
        let mut project = Project::new("Project".into());
        for offset in 0..=MAX_ROWS as i64 {
            let id = format!("task-{offset}");
            let page = page(&task_page("root", &id, offset, true, false), "root", offset).unwrap();
            project.adopt(page, offset);
        }
        assert_eq!(project.window_start, MAX_ROWS as i64);
        assert_eq!(project.rows.len(), 1);
        assert_eq!(project.rows[0].id, format!("task-{}", MAX_ROWS));
        let offset = project.window_start - PAGE;
        let prior = page(&task_page("root", "previous", offset, true, false), "root", offset).unwrap();
        project.adopt(prior, offset);
        assert_eq!(project.window_start, offset);
        assert_eq!(project.rows[0].id, "previous");
    }

    #[test]
    fn failed_inventory_refresh_keeps_previous_results_and_filter_identity() {
        let mut state = State::default();
        state.sync(Some((1, 1)));
        state.query = "old".into();
        state.start();
        state.queue.clear();
        state.accept(Job::Inventory, Ok(json!({"projects":[{
            "root":"a", "root_available":true, "content_state":"indexed"
        }]})));
        state.queue.clear();
        state.accept(Job::Page { root: "a".into(), offset: 0 }, Ok(task_page("a", "kept", 0, true, false)));
        state.query = "new".into();
        state.start();
        state.queue.clear();
        state.accept(Job::Inventory, Err("offline".into()));
        assert_eq!(state.projects["a"].rows[0].id, "kept");
        assert_eq!(state.applied_query, "old");
        assert!(state.inventory_error.is_some());
        state.more("a");
        assert!(state.queue.is_empty());
    }

    #[test]
    fn global_tasks_excludes_missing_alias_and_unknown_roots_and_preserves_partial_pages() {
        let mut state = State::default();
        state.sync(Some((1, 1)));
        state.start();
        state.accept(
            Job::Inventory,
            Ok(json!({"projects":[
            {"root":"a","project":"Same","root_available":true,"content_state":"indexed"},
            {"root":"b","project":"Same","root_available":true,"content_state":"empty"},
            {"root":"c","root_available":true,"content_state":"metadata_only_alias"},
            {"root":"d","root_available":false,"content_state":"unavailable"},
            {"root":"e","content_state":"pending"}]})),
        );
        assert_eq!(state.projects.len(), 2);
        assert_eq!(state.excluded.len(), 3);
        state.accept(
            Job::Page {
                root: "a".into(),
                offset: 0,
            },
            Ok(task_page("a", "same", 0, true, true)),
        );
        state.accept(
            Job::Page {
                root: "b".into(),
                offset: 0,
            },
            Ok(task_page("b", "same", 0, false, false)),
        );
        assert_eq!(
            state.projects["a"].rows[0].id,
            state.projects["b"].rows[0].id
        );
        assert!(state.projects["a"].partial);
        assert_eq!(state.projects["a"].total, Some(2));
        assert_eq!(state.projects["a"].next, 1);
        state.queue.clear(); // initial reads have already been received in this fixture
        state.query = "changed filter".into();
        state.more("a");
        assert!(state.queue.is_empty());
        state.query.clear();
        state.more("a");
        assert_eq!(
            state.queue.pop_front(),
            Some(Job::Page {
                root: "a".into(),
                offset: 1
            })
        );
        state.accept(
            Job::Page {
                root: "a".into(),
                offset: 1,
            },
            Err("timeout".into()),
        );
        assert_eq!(state.projects["a"].rows.len(), 1);
        assert!(state.projects["a"].error.is_some());
        assert!(page(&task_page("b", "foreign", 0, false, false), "a", 0).is_err());
        let mut unknown_counts = task_page("a", "second", 1, false, false);
        unknown_counts["count_scope"] = json!("global");
        let scoped = page(&unknown_counts, "a", 1).unwrap();
        assert_eq!(scoped.total, None);
        assert_eq!(scoped.active, None);
        state.accept(
            Job::Page {
                root: "a".into(),
                offset: 1,
            },
            Ok(task_page("a", "same", 1, false, false)),
        );
        assert_eq!(state.projects["a"].rows.len(), 1);
        assert!(!state.projects["a"].more);
        assert!(state.projects["a"].partial);
    }

    #[test]
    fn global_tasks_stops_queued_reads_and_drops_results_from_previous_scope() {
        let mut state = State::default();
        state.sync(Some((1, 1)));
        state.start();
        let (sender, receiver) = mpsc::channel();
        state.running = Some(Running {
            key: (1, 1),
            job: Job::Inventory,
            receiver,
        });
        state.cancel();
        assert!(state.queue.is_empty());
        state.accept(Job::Inventory, Ok(json!({"projects":[{"root":"cancelled","root_available":true,"content_state":"indexed"}]})));
        assert!(
            state.queue.is_empty(),
            "late inventory must not enqueue new reads after cancel"
        );
        state.sync(Some((2, 1)));
        sender.send(Ok(json!({"projects":[{"root":"old","root_available":true,"content_state":"indexed"}]}))).unwrap();
        state.receive();
        assert!(state.projects.is_empty());
        assert!(!state.attempted);
        state.start();
        assert_eq!(state.queue.pop_front(), Some(Job::Inventory));
        let mut blocked = task_page("a", "id", 0, true, false);
        blocked["next_offset"] = json!(0);
        let page = page(&blocked, "a", 0).unwrap();
        assert!(page.partial);
        assert!(!page.more);
    }
}
