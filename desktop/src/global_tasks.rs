//! Read-only cross-project task inventory. All task requests retain their explicit repository root.
use super::*;
use std::collections::BTreeSet;

#[path = "i18n/global_tasks.rs"]
mod translations;

const PAGE: i64 = 25;
const MAX_ROWS: usize = 250;
type Key = (u64, u64);

#[derive(Clone, Debug, PartialEq, Eq)]
struct TaskRow {
    id: String,
    status: String,
    goal: String,
    next_action: String,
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
struct Project {
    label: String,
    rows: Vec<TaskRow>,
    window_start: i64,
    next: i64,
    more: bool,
    partial: bool,
    loaded: bool,
    total: Option<u64>,
    active: Option<u64>,
    error: Option<String>,
}

impl Project {
    fn new(label: String) -> Self {
        Self {
            label,
            rows: Vec::new(),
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
    Page { root: String, offset: i64 },
}

struct Running {
    key: Key,
    job: Job,
    receiver: mpsc::Receiver<Result<Value, String>>,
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
        });
    }
    let counts = value["count_scope"].as_str() == Some("repository");
    Ok(Page {
        rows: result,
        next,
        more: more && next > offset,
        partial,
        total: counts.then(|| value["total_count"].as_u64()).flatten(),
        active: counts.then(|| value["active_count"].as_u64()).flatten(),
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
        self.inventory_error = None;
        self.cancelled = false;
    }

    fn busy(&self) -> bool {
        self.running.is_some() || !self.queue.is_empty()
    }

    fn start(&mut self) {
        if self.key.is_none() || self.busy() {
            return;
        }
        self.inventory_error = None;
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
            Job::Inventory => {
                if self.cancelled { return; }
                match result.and_then(|value| inventory(&value).map_err(str::to_owned)) {
                    Ok((projects, excluded)) => {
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

    fn dispatch(&mut self, install: Install, ctx: &egui::Context) {
        if self.running.is_some() || self.cancelled {
            return;
        }
        let Some(key) = self.key else {
            return;
        };
        let Some(job) = self.queue.pop_front() else {
            return;
        };
        let payload = match &job {
            Job::Inventory => view_request("Projects", "", ""),
            Job::Page { root, offset } => request(
                "task_page",
                json!({
                    "root": root, "offset": offset, "limit": PAGE,
                    "status": self.applied_status, "query": self.applied_query, "include_counts": true
                }),
            ),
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
        (self.current() == "Tasks" && self.repo.trim().is_empty())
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
            self.global_tasks.dispatch(self.install.clone(), ctx);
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
        let can_navigate = self.can_navigate();
        let locale = self.locale;
        let state = &mut self.global_tasks;
        let t = |label| translations::text(locale, label);
        ui.heading(t("Tasks across projects"));
        ui.small(t("Open a project to edit its tasks."));
        ui.horizontal_wrapped(|ui| {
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
            if ui
                .add_enabled(
                    enabled && !state.busy(),
                    egui::Button::new(t(global_tasks_load_label(state.attempted, state.dirty_filter()))),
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
        if state.dirty_filter() && state.attempted {
            ui.small(t("Filters not applied."));
        }
        if !enabled {
            ui.small(t("Hub unavailable or busy."));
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
                ui.label(t("Loading tasks"));
            });
        } else if state.busy() {
            ui.small(t("Waiting for next project"));
        }
        if state.inventory_loaded {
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
                ui.add(egui::ProgressBar::new(done as f32 / total as f32).text(label));
            } else {
                ui.label(label);
            }
            if total == 0 && state.excluded.is_empty() {
                ui.label(t("No registered projects."));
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
        let mut open = None;
        let mut more = None;
        let mut previous = None;
        let filter_dirty = state.dirty_filter();
        let busy = state.busy();
        for (root, project) in &state.projects {
            theme::card(ui).show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.strong(&project.label);
                    if ui
                        .add_enabled(can_navigate, egui::Button::new(t("Open project tasks")))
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
                if project.loaded {
                    let count = |value: Option<u64>| {
                        value
                            .map(|value| value.to_string())
                            .unwrap_or_else(|| t("Unknown").to_owned())
                    };
                    ui.label(format!(
                        "{}: {} · {}: {} · {}: {}",
                        t("Loaded tasks"),
                        project.rows.len(),
                        t("Total tasks"),
                        count(project.total),
                        t("Active tasks"),
                        count(project.active)
                    ));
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
                    if ui.available_width() >= 700.0 {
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
                                    let fields = [
                                        text(&json!(row.id), 160),
                                        views::task_state_label(locale, &row.status),
                                        row.goal.clone(),
                                        row.next_action.clone(),
                                    ];
                                    for (value, fraction) in
                                        fields.iter().zip([0.20, 0.18, 0.34, 0.28])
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
                                ui.strong(text(&json!(row.id), 160));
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
        if let Some(root) = open {
            self.open_project_view(ctx, root, "Tasks");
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
            "total_count":2,"active_count":1,"global_total_count":999,
            "tasks":[{"repo_root":root,"task_id":id,"status":"active","contract":{"goal":"work"}}]})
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
