//! An aggregate Home from the already loaded, global light status snapshot.
use super::*;

const PROJECT_PAGE_SIZE: usize = 3;
const REQUEST_PREVIEW: usize = 3;

fn component<'a>(snapshot: Option<&'a Value>, field: &str, dependency: &str) -> Option<&'a Value> {
    let snapshot = snapshot?;
    let source = &snapshot["dependency_status"][dependency];
    if snapshot["outcome_unknown"] == true
        || snapshot["snapshot_warming"] == true
        || source["degraded"] == true
        || (snapshot["success"] == false && source["degraded"] != false)
    {
        return None;
    }
    snapshot
        .get(field)
        .filter(|value| value.is_object() && value["success"] != false)
}

fn count(component: Option<&Value>, field: &str) -> String {
    component
        .filter(|value| value["enabled"] != false)
        .and_then(|value| value[field].as_u64())
        .map(|value| value.to_string())
        .unwrap_or_else(|| "—".into())
}

struct ProjectInventory<'a> {
    total: Option<usize>,
    projects: Vec<&'a Value>,
}

fn project_inventory(preprocessing: Option<&Value>) -> ProjectInventory<'_> {
    let Some(rows) = preprocessing.and_then(|value| value["projects"].as_array()) else {
        return ProjectInventory {
            total: None,
            projects: vec![],
        };
    };
    let mut roots = std::collections::HashSet::new();
    let mut complete = true;
    let mut projects = Vec::new();
    for row in rows {
        let Some(root) = row["root"].as_str().filter(|root| !root.trim().is_empty()) else {
            complete = false;
            continue;
        };
        if !roots.insert(root) {
            complete = false;
            continue;
        }
        projects.push(row);
    }
    ProjectInventory {
        total: complete.then_some(projects.len()),
        projects,
    }
}

fn project_path_preview(root: &str) -> String {
    let mut parts = root
        .rsplit(|character| matches!(character, '/' | '\\'))
        .filter(|part| !part.is_empty());
    match (parts.next(), parts.next()) {
        (Some(name), Some(parent)) if !parent.ends_with(':') => {
            format!("…\\{parent}\\{name}")
        }
        _ => root.to_owned(),
    }
}

fn project_status(project: &Value) -> (&'static str, &'static str) {
    if project["root_available"] == false || project["status"] == "missing" {
        return ("Folder unavailable", "error");
    }
    if matches!(project["status"].as_str(), Some("error" | "failed")) {
        return ("Indexing needs attention", "error");
    }
    if project["paused"] == true || project["status"] == "paused" {
        return ("Indexing paused", "warning");
    }
    if project["waiting"] == true || project["status"] == "waiting" {
        return ("Indexing waiting", "warning");
    }
    match project["status"].as_str() {
        Some("running" | "indexing") => ("Indexing", "running"),
        Some("ready" | "complete" | "completed") => ("Indexed", "ready"),
        Some("queued" | "pending") => ("Indexing queued", "queued"),
        Some("idle") => ("Indexing idle", "unknown"),
        _ => ("Indexing state unreported", "unknown"),
    }
}

enum Action {
    View(&'static str),
    Project(String),
    Trace(String),
}

fn project_cards(
    ui: &mut egui::Ui,
    inventory: &ProjectInventory<'_>,
    page_id: egui::Id,
    indexing_disabled: bool,
    can_navigate: bool,
) -> Option<Action> {
    let mut action = None;
    theme::section_heading(
        ui,
        "Registered projects",
        "Open an exact project to narrow the workspace.",
    );
    if indexing_disabled {
        ui.small("Indexing disabled");
    }
    if inventory.projects.is_empty() {
        match inventory.total {
            Some(0) => theme::empty_state(ui, "No registered projects yet", "Browse projects to add a folder. Hub activity is available without selecting a project."),
            _ => theme::empty_state(ui, "Project inventory not reported", "Refresh the overview or open Projects. An unavailable inventory is not an empty registration list."),
        }
    }
    let count = inventory.projects.len();
    let last_page = count.saturating_sub(1) / PROJECT_PAGE_SIZE;
    let mut page = ui
        .ctx()
        .data(|data| data.get_temp::<usize>(page_id))
        .unwrap_or_default()
        .min(last_page);
    if last_page > 0 {
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(page > 0, egui::Button::new("Previous projects"))
                .clicked()
            {
                page -= 1;
            }
            if ui
                .add_enabled(page < last_page, egui::Button::new("Next projects"))
                .clicked()
            {
                page += 1;
            }
            ui.small(format!("Page {} of {}", page + 1, last_page + 1));
        });
        ui.add_space(6.0);
    }
    ui.data_mut(|data| data.insert_temp(page_id, page));
    let start = page * PROJECT_PAGE_SIZE;
    let visible = &inventory.projects[start..count.min(start + PROJECT_PAGE_SIZE)];
    for project in visible {
        let root = project["root"].as_str().expect("validated project root");
        let name = project["project"]
            .as_str()
            .filter(|name| !name.trim().is_empty())
            .unwrap_or_else(|| shell::repository_name(root));
        ui.push_id(("global_project", root), |ui| {
            theme::card(ui).inner_margin(12).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.add(egui::Label::new(theme::title(name, 16.0)).truncate())
                    .on_hover_text(name);
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(project_path_preview(root))
                            .size(11.0)
                            .color(theme::muted(ui)),
                    )
                    .truncate(),
                )
                .on_hover_text(root);
                let (label, state) = project_status(project);
                ui.horizontal_wrapped(|ui| {
                    theme::badge(ui, label, theme::state_color(ui, state));
                    if project["is_worktree"] == true {
                        ui.small("Worktree");
                    }
                    let enabled = can_navigate && project["root_available"] != false;
                    let response = ui
                        .add_enabled(enabled, egui::Button::new("Open project"))
                        .on_hover_text(root);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Button,
                            enabled,
                            format!("Open project · {root}"),
                        )
                    });
                    if response.clicked() {
                        action = Some(Action::Project(root.to_owned()));
                    }
                });
                if let Some(detail) = project["last_error_short"]
                    .as_str()
                    .filter(|detail| !detail.is_empty())
                {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(detail).color(ui.visuals().warn_fg_color),
                        )
                        .truncate(),
                    )
                    .on_hover_text(detail);
                }
            });
        });
        ui.add_space(7.0);
    }
    if inventory.total.is_none() && !inventory.projects.is_empty() {
        ui.small("Partial inventory · Some records had no unique project identity; the total is unavailable.");
    }
    if visible
        .iter()
        .any(|project| project["root_available"].as_bool().is_none())
    {
        ui.small("Indexing status does not confirm that a folder is available. Check folder availability in Projects.");
    }
    action
}

fn recent_requests(
    ui: &mut egui::Ui,
    observability: Option<&Value>,
    can_navigate: bool,
) -> Option<Action> {
    let mut action = None;
    theme::section_heading(
        ui,
        "Recent requests",
        "Latest retained HTTP records across projects and Hub sessions.",
    );
    let records = observability
        .filter(|value| value["enabled"] != false && value["mode"] != "minimal")
        .and_then(|value| value["recent_http"].as_array());
    let Some(records) = records else {
        let (title, detail) = if observability.is_some_and(|value| value["enabled"] == false) {
            ("Request telemetry disabled", "No recent request history was reported. Telemetry settings apply to future captures.")
        } else if observability.is_some_and(|value| value["mode"] == "minimal") {
            (
                "Detailed request history unavailable",
                "Minimal telemetry reports counters without retained request records.",
            )
        } else {
            (
                "Request history not reported",
                "Refresh the overview or open request history to inspect its availability.",
            )
        };
        theme::empty_state(ui, title, detail);
        return None;
    };
    if records.is_empty() {
        theme::empty_state(
            ui,
            "No recent records in this snapshot",
            "This does not establish that no tasks or model executions occurred.",
        );
    }
    if observability
        .is_some_and(|value| value["stale"] == true || value["summary_cache_stale"] == true)
    {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            "Last reported · Request history is stale.",
        );
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs_f64());
    for (index, record) in records
        .iter()
        .filter(|record| record.is_object())
        .take(REQUEST_PREVIEW)
        .enumerate()
    {
        let safe = inspector::sanitized_record(record);
        ui.push_id(("global_request", index), |ui| {
            theme::card(ui).inner_margin(12).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                let name = safe["action"]
                    .as_str()
                    .filter(|name| !name.is_empty())
                    .unwrap_or("Request action unreported");
                ui.add(egui::Label::new(theme::title(name, 15.0)).truncate())
                    .on_hover_text(name);
                let outcome = records::request_outcome(record);
                let state = if outcome.starts_with("Failed") {
                    "error"
                } else if outcome.starts_with("Succeeded") {
                    "success"
                } else if outcome.starts_with("Outcome unknown") {
                    "warning"
                } else {
                    "unknown"
                };
                ui.horizontal_wrapped(|ui| {
                    theme::badge(ui, &outcome, theme::state_color(ui, state));
                    ui.small(
                        records::relative_time("created_at", &record["created_at"], now)
                            .unwrap_or_else(|| "Time not reported".into()),
                    );
                });
                let root = safe["root"]
                    .as_str()
                    .filter(|root| !root.is_empty())
                    .unwrap_or("Project not recorded");
                ui.add(
                    egui::Label::new(egui::RichText::new(root).size(11.0).color(theme::muted(ui)))
                        .truncate(),
                )
                .on_hover_text(root);
                if let Some(id) = record["request_id"]
                    .as_str()
                    .filter(|id| !id.trim().is_empty())
                {
                    let response = ui
                        .add_enabled(can_navigate, egui::Button::new("Find request trace"))
                        .on_hover_text(id);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Button,
                            can_navigate,
                            format!("Find request trace · {id}"),
                        )
                    });
                    if response.clicked() {
                        action = Some(Action::Trace(id.to_owned()));
                    }
                }
            });
        });
        ui.add_space(7.0);
    }
    ui.small(format!("Showing up to {REQUEST_PREVIEW} of {} received records · not task or model execution totals.", records.len()));
    action
}

impl Desktop {
    pub(super) fn open_home_request_history(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Requests").expect("Requests view");
        if !self.can_navigate() || !self.navigate(page, view) {
            return;
        }
        self.reset_request_filters();
        self.clear_response();
        self.refresh(ctx);
    }

    pub(super) fn home_global_overview(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        connection: HomeConnection,
        insight_id: egui::Id,
    ) {
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview");
        let preprocessing = component(snapshot, "preprocessing", "preprocessing.status");
        let observability = component(snapshot, "observability", "telemetry.summary");
        let scheduler = component(snapshot, "scheduler", "scheduler");
        let projects = project_inventory(preprocessing);
        let project_page_id = egui::Id::unique(("home_project_page", self.scope_id));
        let indexing_disabled = preprocessing.is_some_and(|value| value["enabled"] == false);
        let mut action = None;
        let can_navigate = self.can_navigate();
        ui.horizontal_wrapped(|ui| {
            theme::badge(
                ui,
                connection.status.label(),
                theme::status_color(ui, connection.online),
            );
            if connection.checking {
                ui.spinner();
            }
            if theme::quiet_button(ui, "Browse projects").clicked() {
                action = Some(Action::View("Projects"));
            }
            if theme::quiet_button(ui, "Performance & health").clicked() {
                ctx.data_mut(|data| data.insert_temp(insight_id, true));
            }
            if theme::quiet_button(ui, "Explore models").clicked() {
                action = Some(Action::View("Models & search"));
            }
        });
        let note = match snapshot {
            None => "Overview not loaded · Refresh to load registered projects and Hub activity.",
            Some(_) if connection.online != Some(true) => "Last reported · Showing cached observations. Refresh after the Hub reconnects.",
            Some(value) if value["snapshot_warming"] == true => "Overview warming · Counts have not been reported yet.",
            Some(value) if value["snapshot_stale"] == true || value["dependency_status"].as_object().is_some_and(|sources| sources.values().any(|source| source["stale"] == true)) => "Last reported · Some observations are stale. Refresh before acting on them.",
            Some(value) if value["degraded"] == true || value["success"] == false => "Partial snapshot · Unavailable sources are shown as —.",
            Some(_) => "Latest loaded observations · All registered roots; worktrees are counted separately.",
        };
        ui.add(egui::Label::new(egui::RichText::new(note).color(theme::muted(ui))).wrap());
        let values = [
            (
                "Registered projects",
                projects
                    .total
                    .map(|total| total.to_string())
                    .unwrap_or_else(|| "—".into()),
                "All registered projects",
                "Projects",
            ),
            (
                "Active requests",
                count(observability, "active_request_count"),
                "Active request sample",
                "Active requests",
            ),
            (
                "Running jobs",
                count(scheduler, "inflight"),
                "Running Hub jobs",
                "Scheduler running",
            ),
            (
                "Queued jobs",
                count(scheduler, "pending_jobs_total"),
                "Queued Hub jobs",
                "Scheduler queue",
            ),
        ];
        ui.add_space(8.0);
        theme::card(ui).inner_margin(10).show(ui, |ui| {
            let columns = if ui.available_width() >= 480.0 { 4 } else { 2 };
            ui.columns(columns, |uis| {
                for (index, (label, value, link, view)) in values.iter().enumerate() {
                    if home_metric_link(&mut uis[index % columns], label, value, link) { action = Some(Action::View(view)); }
                }
            });
            ui.small("Active requests: current-process sample, up to 24. Running and queued jobs: scheduler totals. — means not reported.");
        });
        ui.add_space(14.0);
        if ui.available_width() >= 800.0 {
            ui.columns(2, |uis| {
                action = project_cards(
                    &mut uis[0],
                    &projects,
                    project_page_id,
                    indexing_disabled,
                    can_navigate,
                )
                .or(action.take());
                action =
                    recent_requests(&mut uis[1], observability, can_navigate).or(action.take());
            });
        } else {
            action = project_cards(
                ui,
                &projects,
                project_page_id,
                indexing_disabled,
                can_navigate,
            )
            .or(action);
            ui.add_space(10.0);
            action = recent_requests(ui, observability, can_navigate).or(action);
        }
        ui.add_space(12.0);
        if let Some(view) = self.home_monitoring_shortcuts(ui) {
            action = Some(Action::View(view));
        }
        match action {
            Some(Action::View(view)) => {
                let (page, view) = view_destination(view).expect("Home destination");
                self.open_destination(ctx, page, view);
            }
            Some(Action::Project(root)) => self.open_project_view(ctx, root, "Overview"),
            Some(Action::Trace(request_id)) => {
                self.open_request_trace_search(ctx, request_id);
            }
            None => {}
        }
    }
}

#[cfg(test)]
#[path = "home_global_tests.rs"]
mod tests;
