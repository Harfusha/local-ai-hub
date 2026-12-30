//! Workspace navigation and chrome, independent of the transport protocol.
#[path = "i18n/shell.rs"]
mod translations;

use super::*;

#[cfg(test)]
#[path = "shell_shortcut_tests.rs"]
mod shortcut_tests;

fn localized(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    translations::text(locale, english)
}

const INITIAL_STATUS: &str = "Desktop ready. Check the Hub installation and service.";

fn localized_footer_status(locale: crate::settings::Locale, status: &str) -> String {
    if status == INITIAL_STATUS || status == crate::translations::text(crate::settings::Locale::Czech, INITIAL_STATUS) {
        return crate::translations::text(locale, INITIAL_STATUS).to_owned();
    }
    const GENERATED_MESSAGES: &[&str] = &[
        "response received",
        "operation failed — inspect details",
        "degraded Hub state received — review the reported dependencies",
    ];
    const SOURCE_LOCALES: &[crate::settings::Locale] = &[
        crate::settings::Locale::English,
        crate::settings::Locale::Czech,
    ];

    if status == "Hub connection checked." || status == "Připojení k Hubu ověřeno." {
        return localized(locale, "Hub connection checked.").to_owned();
    }

    let Some((source_label, message)) = status.split_once(": ") else {
        return status.to_owned();
    };
    let mut recognized = None;
    'message: for &source_locale in SOURCE_LOCALES {
        for &generated_message in GENERATED_MESSAGES {
            let source_message = localized(source_locale, generated_message);
            if message == source_message {
                recognized = Some((source_locale, generated_message, false));
                break 'message;
            }
            let capped_suffix = localized(source_locale, " (display capped)");
            if message
                .strip_suffix(capped_suffix)
                .is_some_and(|uncapped| uncapped == source_message)
            {
                recognized = Some((source_locale, generated_message, true));
                break 'message;
            }
        }
    }
    let Some((source_locale, generated_message, display_capped)) = recognized else {
        return status.to_owned();
    };
    for &view in PAGES.iter().flat_map(|(_, views)| views.iter()) {
        if localized_view_label(source_locale, view) == source_label {
            return format!(
                "{}: {}{}",
                localized_view_label(locale, view),
                localized(locale, generated_message),
                if display_capped {
                    localized(locale, " (display capped)")
                } else {
                    ""
                }
            );
        }
    }
    status.to_owned()
}

const STORAGE_KEY: &str = "desktop_workspace_preferences_v1";
const EXPANDED_NAV_WIDTH: f32 = 220.0;

#[derive(Default)]
pub(super) struct State {
    pub command_open: bool,
    pub command_query: String,
    command_index: usize,
    command_focus: bool,
    pub project_open: bool,
    project_focus: bool,
    project_registry_visible: bool,
    project_keyboard_target: Option<String>,
    project_keyboard_focus_id: Option<egui::Id>,
    pub(super) project_folder_mode: bool,
    project_inventory_load_on_open: bool,
    pub telemetry_focus_view: Option<u64>,
    pub results_open: bool,
    pub drafts_open: bool,
    project_draft: String,
    project_query: String,
    project_caption: Option<(String, String)>,
    recent_repositories: Vec<String>,
    pub collapsed: bool,
    pub open_plan_editor: bool,
    pub expanded_actions: bool,
    navigation_query: String,
    navigation_page: usize,
    navigation_view: usize,
    navigation_reveal_pending: bool,
    navigation_scroll_offset: Option<f32>,
}

impl State {
    pub(super) fn load(storage: Option<&dyn eframe::Storage>) -> Self {
        let mut state = Self::default();
        let value = storage
            .and_then(|store| store.get_string(STORAGE_KEY))
            .filter(|text| text.len() <= 40_000)
            .and_then(|text| serde_json::from_str::<Value>(&text).ok());
        if let Some(value) = value {
            state.collapsed = value["collapsed"].as_bool().unwrap_or(false);
            for path in value["recent_repositories"]
                .as_array()
                .map(Vec::as_slice)
                .unwrap_or(&[])
                .iter()
                .take(8)
                .rev()
            {
                if let Some(path) = path.as_str() {
                    state.remember_repository(path);
                }
            }
        }
        state
    }

    pub(super) fn save(&self, storage: &mut dyn eframe::Storage) {
        storage.set_string(
            STORAGE_KEY,
            json!({
                "collapsed": self.collapsed, "recent_repositories": self.recent_repositories,
            })
            .to_string(),
        );
    }

    fn remember_repository(&mut self, root: &str) {
        if root.trim().is_empty() || root.len() > 4096 || root.chars().any(char::is_control) {
            return;
        }
        self.recent_repositories.retain(|existing| existing != root);
        self.recent_repositories.insert(0, root.to_owned());
        self.recent_repositories.truncate(8);
    }
}

pub(super) fn repository_name(root: &str) -> &str {
    root.trim_end_matches(['/', '\\'])
        .rsplit(['/', '\\'])
        .next()
        .filter(|name| !name.is_empty())
        .unwrap_or("All projects")
}

fn registered_project_label(root: &str, name: &str, projects: &[(String, String)]) -> String {
    let root_tail = root.trim_end_matches(['/', '\\']);
    let shared_tail = projects
        .iter()
        .filter(|(other_root, other_name)| other_root != root && other_name == name)
        .map(|(other_root, _)| {
            root_tail
                .rsplit(['/', '\\'])
                .zip(other_root.trim_end_matches(['/', '\\']).rsplit(['/', '\\']))
                .take_while(|(left, right)| left == right)
                .count()
        })
        .max();
    let Some(shared_tail) = shared_tail else {
        return name.to_owned();
    };
    let suffix = root_tail
        .rsplitn(shared_tail + 2, ['/', '\\'])
        .nth(shared_tail + 1)
        .map_or(root_tail, |prefix| &root_tail[prefix.len() + 1..]);
    format!("{name} · {suffix}")
}

fn matching_registered_projects<'a>(
    projects: &'a [(String, String)],
    query: &str,
) -> Vec<&'a (String, String)> {
    let normalize_path = |value: &str| value.replace('\\', "/").to_lowercase();
    let query = normalize_path(query.trim());
    projects
        .iter()
        .filter(|(root, name)| {
            query.is_empty()
                || name.to_lowercase().contains(&query)
                || normalize_path(root).contains(&query)
        })
        .collect()
}

fn registered_project_caption(root: &str, projects: &[Value]) -> Option<(String, String)> {
    let roots = projects
        .iter()
        .filter(|project| {
            project["root_available"] != false
                && crate::records::project_state(project) != "missing"
        })
        .filter_map(|project| project["root"].as_str())
        .map(str::trim)
        .filter(|registered_root| !registered_root.is_empty())
        .collect::<Vec<_>>();
    if !roots.iter().any(|registered_root| *registered_root == root) {
        return None;
    }

    let name = repository_name(root);
    let peers = roots
        .into_iter()
        .filter(|registered_root| {
            *registered_root != root && repository_name(registered_root) == name
        })
        .map(|registered_root| (registered_root.to_owned(), name.to_owned()))
        .collect::<Vec<_>>();
    (!peers.is_empty()).then(|| {
        (
            root.to_owned(),
            registered_project_label(root, name, &peers),
        )
    })
}

fn should_load_project_inventory_on_open(
    folder_mode: bool,
    requested_on_open: bool,
) -> bool {
    requested_on_open && !folder_mode
}

fn section_views(page: usize, query: &str, locale: crate::settings::Locale) -> Vec<usize> {
    if query.trim().is_empty() {
        return ordered_view_indices(page);
    }
    let matches = search_views_for_locale(query, locale);
    ordered_view_indices(page)
        .into_iter()
        .filter(|view| matches.contains(&(page, *view)))
        .collect()
}

fn section_search_target(query: &str, matches: &[usize]) -> Option<usize> {
    if query.trim().is_empty() {
        return None;
    }
    match matches {
        [index] => Some(*index),
        _ => None,
    }
}

fn navigation_group_heading(
    locale: crate::settings::Locale,
    view: &str,
    count: usize,
) -> (String, String) {
    let group = view_group(view);
    let full_name = localized_view_group(locale, view);
    let short_name = match group {
        "REQUESTS & EXECUTION" => localized(locale, "Requests"),
        "MODEL LIFECYCLE" => localized(locale, "Models"),
        "HARDWARE & BENCHMARKING" => localized(locale, "Hardware"),
        "LAYA & SEARCH" => localized(locale, "Laya / search"),
        "TELEMETRY & ROUTING" => localized(locale, "Telemetry"),
        _ => full_name,
    };
    (
        format!("{short_name} ({count})"),
        format!("{full_name} ({count})"),
    )
}

fn is_duplicate_default_section_view(
    page: usize,
    view: usize,
    locale: crate::settings::Locale,
) -> bool {
    view == default_view(page)
        && localized_page_label(locale, PAGES[page].0)
            == localized_view_label(locale, PAGES[page].1[view])
}

// Only navigate to independent views. Never reuse a selected row as a new target.
fn related_view(current: &str) -> Option<&'static str> {
    Some(match current {
        "Overview" | "Diagnostics" | "Updates" => "Runtime health",
        "Architecture connections" => "Project config",
        "Activity" | "Active requests" | "Trace index" | "Telemetry history" => "Requests",
        "Agent event stream" | "Run history" | "Task blackboard" | "Managed processes" => "Work Center",
        "Projects" | "Project config" | "Project and diagnostics archives" => "Search workspaces",
        "Search workspaces" => "Project config",
        "Requests" | "Settings — activity mode" => "Active requests",
        "Scheduler queue" => "Scheduler running",
        "Scheduler running" | "Async jobs" | "Semaphores" => "Scheduler queue",
        "Work orders" | "Tasks" | "Plan execution" | "Session briefing" => "Plan board",
        "Endpoint analytics" | "Recent errors" => "Trace index",
        "Work Center" | "Agent swarms" => "Run history",
        "Incidents" | "Process sessions" => "Recent errors",
        "Vision review" | "Model configuration" | "Benchmark" => "Model inventory",
        "Plans" => "Plan execution",
        "Plan board" => "Session briefing",
        "File leases" | "Changes & commits" => "Worktrees",
        "Worktrees" => "Changes & commits",
        "Commands" | "Approved actions" | "Audit" => "Recovery journal",
        "Knowledge" => "Memory",
        "Memory" => "Knowledge",
        "Models & search" | "GPU" | "Model inventory" | "Ollama management" => "Hardware",
        "Hardware" | "Resident inventory" | "Search runtimes" => "GPU",
        "Telemetry report" | "Agent statistics" => "Model statistics",
        "Model statistics" | "Execution profiles" => "Execution routes",
        "Cache layers" => "Optimization",
        "Execution routes" | "Capabilities" => "Execution profiles",
        "Laya" => "Laya capture",
        "Laya capture" => "Laya",
        "Optimization" => "Cache layers",
        "Runtime health" | "Maintenance" | "Client integrations" => "Diagnostics",
        "Service health" | "Recovery journal" => "Process sessions",
        "Workflow usage" => "Repair priorities",
        "Repair priorities" => "Workflow usage",
        "Agent storage" => "Tasks",
        "Settings" => "Settings — activity mode",
        "Agent setup" => "Client integrations",
        "Instruction compression" => "Agent setup",
        _ => return None,
    })
}

fn heading_label_width(ui: &egui::Ui, label: &str) -> f32 {
    let mut font = egui::TextStyle::Heading.resolve(ui.style());
    font.size = 18.0;
    ui.painter()
        .layout_no_wrap(label.to_owned(), font, ui.visuals().text_color())
        .size()
        .x
        + 12.0
}

fn heading_button_width(ui: &egui::Ui, label: &str, padding: f32) -> f32 {
    ui.painter()
        .layout_no_wrap(
            label.to_owned(),
            egui::TextStyle::Button.resolve(ui.style()),
            ui.visuals().text_color(),
        )
        .size()
        .x
        + padding
}

fn compact_heading_controls_width(
    ui: &egui::Ui,
    ctx: &egui::Context,
    app: &Desktop,
    selected_trace: bool,
    show_shell_refresh: bool,
) -> f32 {
    let mut width = 24.0;
    let mut controls = 0_usize;
    if app.current() == "Trace index" && !selected_trace {
        width += heading_button_width(
            ui,
            localized_view_label(app.locale, "Vision review"),
            18.0,
        );
        controls += 1;
    }
    if app.workspace_mode_in_heading() {
        if let Some(label) = app.workspace_mode_heading_label(ctx) {
            width += heading_button_width(ui, localized(app.locale, label), 18.0) + 8.0;
            controls += 1;
        }
    }
    if show_shell_refresh {
        width += heading_button_width(ui, localized(app.locale, "Refresh"), 12.0);
        controls += 1;
    }
    width += heading_button_width(
        ui,
        if app.raw_view {
            localized(app.locale, "Close technical data")
        } else {
            localized(app.locale, "Details")
        },
        28.0,
    );
    controls += 1;
    if app.current() == "Tasks" && !app.shell.expanded_actions && !app.is_task_result() {
        width += heading_button_width(ui, localized(app.locale, "Expand workspace"), 20.0);
        controls += 1;
    }
    width + ui.spacing().item_spacing.x * controls.saturating_sub(1) as f32
}

fn should_reveal_sidebar_row(reveal_active: bool, selected: bool, gained_focus: bool) -> bool {
    gained_focus || (reveal_active && selected)
}

fn compact_navigation_scroll(ui: &mut egui::Ui, contents: impl FnOnce(&mut egui::Ui)) {
    egui::ScrollArea::vertical()
        .id_salt("compact_primary_navigation")
        .auto_shrink([false, false])
        .show(ui, contents);
}

fn navigation_rail_button(
    ui: &mut egui::Ui,
    label: &str,
    page: usize,
    selected: bool,
    compact: bool,
    locale: crate::settings::Locale,
) -> egui::Response {
    let response = theme::nav_button(ui, label, page, selected, compact, locale);
    // Reveal on focus transitions only, so manual scrolling remains possible.
    if compact && response.gained_focus() {
        response.scroll_to_me(None);
    }
    response
}

fn sync_navigation_search(
    state: &mut State,
    page: usize,
    view: usize,
    locale: crate::settings::Locale,
) -> bool {
    let reveal_current = state.navigation_page != page || state.navigation_view != view;
    state.navigation_reveal_pending |= reveal_current;
    if reveal_current && !section_views(page, &state.navigation_query, locale).contains(&view) {
        state.navigation_query.clear();
    }
    if state.navigation_page != page {
        state.navigation_query.clear();
        state.navigation_page = page;
    }
    state.navigation_view = view;
    state.navigation_reveal_pending
}

impl Desktop {
    pub(super) fn shell_shortcuts(&mut self, ctx: &egui::Context) {
        if self.can_navigate()
            && !ctx.egui_wants_keyboard_input()
            && !self.shell.command_open
            && !self.shell.project_open
            && !self.shell.results_open
            && !self.shell.drafts_open
        {
            if ctx.input_mut(|i| i.consume_key(egui::Modifiers::ALT, egui::Key::ArrowLeft)) {
                self.open_history(ctx, history::Direction::Back);
            } else if ctx.input_mut(|i| i.consume_key(egui::Modifiers::ALT, egui::Key::ArrowRight))
            {
                self.open_history(ctx, history::Direction::Forward);
            }
        }
        if self.can_navigate()
            && !self.shell.project_open
            && !self.shell.results_open
            && !self.shell.drafts_open
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::COMMAND, egui::Key::K))
        {
            self.shell.command_open = !self.shell.command_open;
            if self.shell.command_open {
                self.shell.command_query.clear();
            }
            self.shell.command_focus = true;
            self.shell.command_index = 0;
        }
        if self.can_navigate()
            && !self.shell.command_open
            && !self.shell.project_open
            && !self.shell.results_open
            && !self.shell.drafts_open
            && !ctx.egui_wants_keyboard_input()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::COMMAND, egui::Key::L))
        {
            self.select_registered_project();
        }
        if self.can_navigate()
            && !ctx.egui_wants_keyboard_input()
            && !self.shell.command_open
            && !self.shell.project_open
            && !self.shell.results_open
            && !self.shell.drafts_open
        {
            let destination = ctx.input_mut(|input| {
                [
                    (egui::Key::Num1, "Overview"),
                    (egui::Key::Num2, "Requests"),
                    (egui::Key::Num3, "Tasks"),
                    (egui::Key::Num4, "Projects"),
                    (egui::Key::Num5, "Plan board"),
                    (egui::Key::Num6, "Commands"),
                    (egui::Key::Num7, "Knowledge"),
                    (egui::Key::Num8, "Model statistics"),
                    (egui::Key::Num9, "Runtime health"),
                    (egui::Key::Num0, "Settings"),
                ]
                .into_iter()
                .find_map(|(key, target)| {
                    input
                        .consume_key(egui::Modifiers::NONE, key)
                        .then_some(target)
                })
            });
            if let Some(destination) = destination {
                let (page, view) = view_destination(destination).expect("Known shortcut view");
                self.open_destination(ctx, page, view);
            }
        }
        if !egui::Popup::is_any_open(ctx)
            && (self.shell.command_open || self.shell.project_open || self.shell.drafts_open)
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape))
        {
            self.shell.command_open = false;
            self.shell.project_open = false;
            self.shell.drafts_open = false;
        }
    }

    pub(super) fn choose_repository(&mut self) {
        self.open_project_picker(true);
    }

    pub(super) fn select_registered_project(&mut self) {
        self.open_project_picker(false);
    }

    fn open_project_picker(&mut self, folder_mode: bool) {
        self.shell.project_draft = self.repo.clone();
        self.shell.project_query.clear();
        self.shell.project_focus = true;
        self.shell.project_registry_visible = false;
        self.shell.project_keyboard_target = None;
        self.shell.project_keyboard_focus_id = None;
        self.shell.project_folder_mode = folder_mode;
        self.shell.project_inventory_load_on_open = !folder_mode;
        self.shell.project_open = true;
    }

    pub(super) fn browse_projects(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Projects").expect("Projects view");
        self.open_destination(ctx, page, view);
    }

    fn select_repository(&mut self, ctx: &egui::Context, root: String) {
        if !self.can_edit_context() {
            return;
        }
        if root == self.repo {
            self.shell.project_open = false;
            return;
        }
        self.note_restore_project_switch(ctx, &root);
        self.request_workspace_transition(
            ctx,
            drafts::Transition::Project {
                root,
                destination: None,
            },
        );
    }

    pub(super) fn apply_repository(
        &mut self,
        ctx: &egui::Context,
        root: String,
        destination: Option<&'static str>,
        item: Option<String>,
    ) {
        // Carry only the global list query across a project boundary. Never
        // restore a cached response, draft or earlier project-local history.
        let origin = (self.current() == "Projects"
            && !root.is_empty()
            && destination.is_some_and(|target| target != "Projects"))
        .then(|| ((self.page, self.view), self.filter.clone()));
        let caption_projects = if self.snapshot_view == "Projects" {
            self.snapshot
                .as_ref()
                .and_then(|snapshot| snapshot["projects"].as_array())
                .cloned()
        } else {
            ctx.data(|data| {
                data.get_temp::<Vec<Value>>(egui::Id::unique("registered_project_inventory"))
            })
        };
        let caption = caption_projects
            .as_deref()
            .and_then(|projects| registered_project_caption(&root, projects));
        self.reset_scope();
        self.shell.project_caption = caption;
        self.trace_kind.clear();
        self.trace_state.clear();
        self.trace_action.clear();
        self.trace_query.clear();
        self.trace_sort = "newest".into();
        self.trace_min_ms = 0;
        self.repo = root;
        self.shell.remember_repository(&self.repo);
        self.shell.project_open = false;
        if let Some(target) = destination {
            let (page, view) = view_destination(target).unwrap();
            self.page = page;
            self.view = view;
            if let Some((from, query)) = origin {
                self.history.record(from, (page, view));
                self.history.project_list_filter = Some(query);
            }
        }
        let open_operation = item.is_some() && matches!(destination, Some("Async jobs" | "Work orders"));
        let open_history = item.is_some() && destination == Some("Run history");
        let open_task = item.is_some() && destination == Some("Tasks");
        if let Some(id) = item {
            self.select_project_item(ctx, destination, id);
        }
        if open_history {
            self.open_execution_history(ctx);
        } else if open_task {
            self.open_linked_task(ctx, &self.repo.clone(), self.scope_id, &self.entity.clone());
        } else if open_operation {
            let op = if destination == Some("Async jobs") { "async_job" } else { "work_order" };
            self.submit(ctx, "Status".into(), request(op, json!({"id":self.entity,"action":"status"})));
        } else {
            self.refresh(ctx);
        }
    }

    pub(super) fn select_project_item(&mut self, ctx: &egui::Context, destination: Option<&str>, id: String) {
        match destination {
            Some("Plan execution") => self.plan_execution_id = id,
            Some("Plan board") => self.board_plan_filter = id,
            Some("Async jobs" | "Work orders") => {
                self.entity = id;
                let panel = egui::Id::unique(("work_item_detail", self.scope_id, self.current()));
                ctx.data_mut(|data| data.insert_temp(panel, true));
            }
            Some("Agent swarms") => self.insights.swarm_id = id,
            Some("Task blackboard" | "Managed processes") => self.select_task_insight(id),
            Some("Agent event stream") => {
                self.stream_id = format!("task:{id}");
                self.event_cursor = 0;
            }
            Some("Run history" | "Work Center" | "Tasks") => self.entity = id,
            _ => {}
        }
    }

    pub(super) fn open_destination(&mut self, ctx: &egui::Context, page: usize, view: usize) {
        if !self.can_navigate() {
            return;
        }
        match PAGES[page].1[view] {
            "Work Center" if self.has_selected_task_result() => {
                self.open_execution_task(ctx);
                return;
            }
            "Run history" if self.has_execution_status()
                || (self.current() == "Tasks" && self.has_selected_task_result()) => {
                self.open_execution_history(ctx);
                return;
            }
            _ => {}
        }
        if !self.navigate(page, view) {
            return;
        }
        if self.current() == "Model statistics" {
            ctx.data_mut(|data| data.insert_temp(
                egui::Id::unique("focus_statistics_library"), (self.scope_id, self.view_id)
            ));
        }
        self.read_after_navigation(ctx);
    }

    pub(super) fn open_telemetry_settings(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Settings").expect("Settings view");
        if self.navigate(page, view) {
            self.raw_view = false;
            self.shell.telemetry_focus_view = Some(self.view_id);
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique(("workspace_panel", self.scope_id, self.current())),
                    true,
                );
            });
            self.read_after_navigation(ctx);
        }
    }

    fn navigation_is_automatically_compact(&self, ctx: &egui::Context) -> bool {
        let expanded_width = EXPANDED_NAV_WIDTH;
        let size = ctx.input(|input| input.content_rect().size());
        const MIN_WORKSPACE_WIDTH: f32 = 680.0;
        const MIN_EXPANDED_HEIGHT: f32 = 560.0;
        size.x - expanded_width < MIN_WORKSPACE_WIDTH || size.y < MIN_EXPANDED_HEIGHT
    }

    fn navigation_is_compact(&self, ctx: &egui::Context) -> bool {
        self.shell.collapsed || self.navigation_is_automatically_compact(ctx)
    }

    fn command_matches(&self) -> (Vec<(usize, usize)>, usize) {
        let query = &self.shell.command_query;
        let mut matches = search_views_for_locale(query, self.locale);
        if !query.trim().is_empty() {
            return (matches, 0);
        }
        let mut recent: Vec<_> = self.history.recent_views((self.page, self.view)).collect();
        let count = recent.len();
        matches.retain(|entry| !recent.contains(entry));
        recent.extend(matches);
        (recent, count)
    }

    fn open_view_search(&mut self) {
        self.shell.command_open = true;
        self.shell.command_query.clear();
        self.shell.command_focus = true;
        self.shell.command_index = 0;
    }

    pub(super) fn localized_footer_status(&self) -> String {
        if self.service == Some(true)
            && (self.status == INITIAL_STATUS
                || self.status == crate::translations::text(settings::Locale::Czech, INITIAL_STATUS))
        {
            let search = localized(self.locale, if cfg!(target_os = "macos") {
                "Find a view  Cmd+K"
            } else {
                "Find a view  Ctrl+K"
            });
            let history = match self.locale {
                settings::Locale::English => "Back / forward  Alt+Left / Right",
                settings::Locale::Czech => "Zpět a vpřed  Alt+vlevo / vpravo",
            };
            return format!("{search}     ·     {history}");
        }
        localized_footer_status(self.locale, &self.status)
    }

    pub(crate) fn overview_toolbar_controls(&self, ctx: &egui::Context) -> bool {
        self.current() == "Overview" && !self.raw_view
            && !self.navigation_is_compact(ctx)
    }

    pub(super) fn shell_toolbar(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        egui::Panel::top("toolbar")
            .frame(
                egui::Frame::new()
                    .fill(theme::sidebar_fill(ui))
                    .inner_margin(egui::Margin::symmetric(16, 6)),
            )
            .show(ui, |ui| {
                theme::navigation_visuals(ui);
                ui.horizontal(|ui| {
                    let compact = self.navigation_is_compact(ctx);
                    let automatic_compact = self.navigation_is_automatically_compact(ctx);
                    let toolbar_width = ui.available_width();
                    let narrow = toolbar_width < 560.0;
                    if automatic_compact {
                        let label = if narrow {
                            localized(self.locale, "Find").to_owned()
                        } else {
                            localized(self.locale, "Find a view").to_owned()
                        };
                        let shortcut = if cfg!(target_os = "macos") {
                            localized(self.locale, "Find a view  Cmd+K")
                        } else {
                            localized(self.locale, "Find a view  Ctrl+K")
                        };
                        let can_find = self.can_navigate();
                        let find = ui
                            .add_enabled_ui(can_find, |ui| ui.button(label))
                            .inner
                            .on_hover_text(shortcut);
                        find.widget_info(|| {
                            egui::WidgetInfo::labeled(
                                egui::Role::Button,
                                can_find,
                                shortcut,
                            )
                        });
                        if find.clicked() {
                            self.open_view_search();
                        }
                    } else {
                        let navigation = theme::navigation_toggle(ui, compact, self.locale)
                            .on_hover_text(localized(
                                self.locale,
                                "Expand or collapse navigation",
                            ));
                        if navigation.clicked() {
                            self.shell.collapsed = !compact;
                        }
                    }
                    let project_scope = if self.repo.is_empty() {
                        localized(self.locale, "All projects").to_owned()
                    } else {
                        format!("{} · {}", repository_name(&self.repo), self.repo)
                    };
                    let project_switcher_label = format!(
                        "{} · {project_scope}",
                        localized(self.locale, "Select registered project · Ctrl/Cmd+L")
                    );
                    let project_switcher_enabled = self.can_navigate() && !self.shell.project_open;
                    let project_width = if narrow {
                        (toolbar_width * 0.40).clamp(92.0, 180.0)
                    } else {
                        280.0
                    };
                    let project_switcher = ui
                        .add_enabled_ui(project_switcher_enabled, |ui| {
                            ui.add_sized(
                                egui::vec2(project_width, 30.0),
                                egui::Button::new(if self.repo.is_empty() {
                                    localized(self.locale, "Select project…")
                                } else {
                                    self.shell
                                        .project_caption
                                        .as_ref()
                                        .filter(|(root, _)| *root == self.repo)
                                        .map_or_else(|| repository_name(&self.repo), |(_, label)| label.as_str())
                                })
                                .truncate(),
                            )
                        })
                        .inner
                        .on_hover_text(if self.repo.is_empty() {
                            localized(self.locale, "Select registered project · Ctrl/Cmd+L")
                                .to_owned()
                        } else {
                            format!(
                                "{}\n{}",
                                localized(self.locale, "Select registered project · Ctrl/Cmd+L"),
                                self.repo
                            )
                        });
                    project_switcher.widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Button,
                            project_switcher_enabled,
                            project_switcher_label.clone(),
                        )
                    });
                    if project_switcher.clicked() {
                        self.select_registered_project();
                    }
                    let history = [
                        ("Back", "‹", history::Direction::Back, "Alt+Left"),
                        ("Forward", "›", history::Direction::Forward, "Alt+Right"),
                    ];
                    for (label, glyph, direction, shortcut) in
                        history.iter().copied().filter(|_| !narrow)
                    {
                        let target = self.history.target(direction);
                        let hint = target.map_or_else(
                            || {
                                localized(
                                    self.locale,
                                    if label == "Back" {
                                        "No back history in this project"
                                    } else {
                                        "No forward history in this project"
                                    },
                                )
                                .to_owned()
                            },
                            |(page, view)| {
                                format!(
                                    "{} to {} · {shortcut}",
                                    localized(self.locale, label),
                                    localized_view_label(self.locale, PAGES[page].1[view])
                                )
                            },
                        );
                        let enabled = self.can_navigate() && target.is_some();
                        let response = ui
                            .add_enabled(
                                enabled,
                                egui::Button::new(egui::RichText::new(glyph).size(22.0))
                                    .frame(false)
                                    .min_size(egui::vec2(26.0, 30.0)),
                            )
                            .on_hover_text(&hint)
                            .on_disabled_hover_text(&hint);
                        response.widget_info(|| {
                            egui::WidgetInfo::labeled(
                                egui::Role::Button,
                                enabled,
                                localized(self.locale, label),
                            )
                        });
                        if response.clicked() {
                            self.open_history(ctx, direction);
                        }
                    }
                    if !automatic_compact {
                        let find_label = if cfg!(target_os = "macos") {
                            localized(self.locale, "Find a view  Cmd+K")
                        } else {
                            localized(self.locale, "Find a view  Ctrl+K")
                        };
                        let can_find = self.can_navigate();
                        let find = ui
                            .add_enabled(
                                can_find,
                                egui::Button::new(if narrow {
                                    localized(self.locale, "Find")
                                } else {
                                    localized(self.locale, "Find a view")
                                }),
                            )
                            .on_hover_text(find_label);
                        find.widget_info(|| {
                            egui::WidgetInfo::labeled(egui::Role::Button, can_find, find_label)
                        });
                        if find.clicked() {
                            self.open_view_search();
                        }
                    }
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        let hub_status = localized(
                            self.locale,
                            match self.service {
                                Some(true) => "Hub online",
                                Some(false) => "Hub offline",
                                None if narrow => "Hub: unknown",
                                None => "Hub not checked",
                            },
                        );
                        ui.menu_button(
                            egui::RichText::new(hub_status)
                                .color(theme::status_color(ui, self.service)),
                            |ui| {
                                if narrow
                                    && history.iter().any(|(_, _, direction, _)| {
                                        self.history.target(*direction).is_some()
                                    })
                                {
                                    ui.strong(localized(self.locale, "Navigation history"));
                                    for (label, _, direction, shortcut) in history {
                                        let enabled = self.can_navigate()
                                            && self.history.target(direction).is_some();
                                        if ui
                                            .add_enabled(
                                                enabled,
                                                egui::Button::new(localized(self.locale, label)),
                                            )
                                            .on_hover_text(shortcut)
                                            .clicked()
                                        {
                                            self.open_history(ctx, direction);
                                            ui.close();
                                        }
                                    }
                                    ui.separator();
                                }
                                ui.strong(localized(self.locale, "Hub service"));
                                ui.small(format!(
                                    "{}: {}",
                                    localized(self.locale, "Activity mode"),
                                    self.mode
                                ));
                                ui.separator();
                                ui.add_enabled_ui(self.can_navigate(), |ui| {
                                    for (label, action) in [
                                        ("Start Hub", "start"),
                                        ("Stop Hub", "stop"),
                                        ("Restart Hub", "restart"),
                                    ] {
                                        if ui.button(localized(self.locale, label)).clicked() {
                                            self.lifecycle(ctx, action);
                                            ui.close();
                                        }
                                    }
                                    if ui
                                        .button(localized(self.locale, "Check connection"))
                                        .clicked()
                                    {
                                        self.submit(
                                            ctx,
                                            "Check service".into(),
                                            request("probe", json!({})),
                                        );
                                        ui.close();
                                    }
                                    ui.separator();
                                    if ui
                                        .button(localized(self.locale, "Activity mode…"))
                                        .clicked()
                                    {
                                        let (page, view) =
                                            view_destination("Settings — activity mode").unwrap();
                                        self.open_destination(ctx, page, view);
                                        ui.close();
                                    }
                                    if ui
                                        .button(localized(self.locale, "Hub installation…"))
                                        .clicked()
                                    {
                                        self.installation_open = true;
                                        ui.close();
                                    }
                                });
                                ui.separator();
                                ui.checkbox(
                                    &mut self.auto_probe,
                                    localized(self.locale, "Check health while focused"),
                                );
                                ui.separator();
                                if ui.button(localized(self.locale, "Exit desktop")).clicked() {
                                    self.request_workspace_transition(
                                        ctx,
                                        drafts::Transition::Close,
                                    );
                                    ui.close();
                                }
                            },
                        );
                        if self.overview_toolbar_controls(ctx) {
                            ui.add_enabled_ui(self.can_navigate(), |ui| {
                                self.shell_view_controls(ui);
                                if ui.add_enabled(self.can_edit_context(),
                                    egui::Button::new(localized(self.locale, "Refresh")).frame(false))
                                    .on_hover_text(localized(self.locale, "Refresh this view · F5"))
                                    .clicked()
                                {
                                    self.refresh(ctx);
                                }
                            });
                        }
                        if !automatic_compact && !self.raw_view {
                            if let Some(target) = related_view(self.current()) {
                                let label = localized_view_label(self.locale, target);
                                let prefix = localized(self.locale, "Related view");
                                let caption = format!("{prefix}  ›  {label}");
                                if ui.available_width() >= heading_button_width(ui, &caption, 56.0) {
                                    ui.separator();
                                    let response = ui.add_enabled(self.can_navigate(),
                                        egui::Button::new(egui::RichText::new(&caption)
                                            .color(theme::muted(ui))).frame(false))
                                        .on_hover_text(localized_view_description(self.locale, target));
                                    if response.clicked() {
                                        if let Some((page, view)) = view_destination(target) {
                                            self.open_destination(ctx, page, view);
                                        }
                                    }
                                }
                            }
                        }
                    });
                });
            });
    }

    pub(super) fn shell_navigation(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let viewport = ctx.input(|input| input.content_rect().size());
        // On wide, shallow windows the rail preserves scarce vertical space.
        let use_rail = viewport.y < 560.0 && viewport.x >= 760.0;
        if self.navigation_is_automatically_compact(ctx) && !use_rail {
            egui::Panel::top("navigation_strip")
                .frame(egui::Frame::new().fill(theme::sidebar_fill(ui))
                    .inner_margin(egui::Margin::symmetric(10, 4)))
                .show(ui, |ui| {
                    theme::navigation_visuals(ui);
                    ui.add_enabled_ui(self.can_navigate(), |ui| {
                        ui.horizontal_wrapped(|ui| {
                            ui.spacing_mut().item_spacing = egui::vec2(4.0, 3.0);
                            for (page, (name, _)) in PAGES.iter().enumerate() {
                                let label = localized_page_label(self.locale, name);
                                if theme::navigation_chip(ui, label, page, self.page == page, self.locale)
                                    .clicked() && (self.page != page || self.view != default_view(page))
                                {
                                    self.open_destination(ctx, page, default_view(page));
                                }
                            }
                        });
                    });
                });
            return;
        }
        let compact = self.navigation_is_compact(ctx);
        let width = if compact {
            112.0
        } else {
            EXPANDED_NAV_WIDTH
        };
        egui::Panel::left("navigation")
            .resizable(false)
            .exact_size(width)
            .frame(
                egui::Frame::new()
                    .fill(theme::sidebar_fill(ui))
                    .inner_margin(10),
            )
            .show(ui, |ui| {
                // The navigation rail keeps its ink surface in both appearance modes.
                theme::navigation_visuals(ui);
                ui.add_enabled_ui(self.can_navigate(), |ui| {
                    ui.spacing_mut().item_spacing.y = 2.5;
                    let column_width = ui.available_width().min(width - 20.0);
                    if !compact {
                        ui.add_space(8.0);
                        ui.horizontal(|ui| {
                            let (mark, _) = ui.allocate_exact_size(
                                egui::vec2(36.0, 36.0), egui::Sense::hover(),
                            );
                            ui.painter().rect_filled(mark, 10.0, theme::accent(ui));
                            theme::icon(ui.painter(), mark.shrink(8.0), 0, egui::Color32::from_rgb(18, 48, 39));
                            ui.vertical(|ui| {
                                ui.spacing_mut().item_spacing.y = 0.0;
                                ui.label(theme::title("Local AI Hub", 18.0));
                                ui.label(egui::RichText::new("DESKTOP").size(10.0)
                                    .color(theme::muted(ui)).strong());
                            });
                        });
                        ui.add_space(10.0);
                    }
                    let mut primary_navigation = |ui: &mut egui::Ui| {
                        for (page, (name, _)) in PAGES.iter().enumerate() {
                            ui.set_max_width(column_width);
                            let label = localized_page_label(self.locale, name);
                            let primary_view = PAGES[page].1[default_view(page)];
                            let hint = format!(
                                "{} · {}\n{}",
                                label,
                                localized_view_label(self.locale, primary_view),
                                localized_view_description(self.locale, primary_view),
                            );
                            let response = navigation_rail_button(ui, label, page, self.page == page, compact, self.locale)
                                .on_hover_text(hint);
                            if response.clicked() && (self.page != page || self.view != default_view(page)) {
                                self.open_destination(ctx, page, default_view(page));
                            }
                        }
                    };
                    if compact {
                        compact_navigation_scroll(ui, |ui| primary_navigation(ui));
                    } else {
                        primary_navigation(ui);
                    }

                    if !compact && PAGES[self.page].1.len() > 1 {
                        ui.add_space(6.0);
                        ui.separator();
                        ui.add_space(5.0);
                        theme::eyebrow(ui, match self.locale {
                            settings::Locale::English => "Section views",
                            settings::Locale::Czech => "Pohledy sekce",
                        });
                        ui.add_space(3.0);
                        if PAGES[self.page].1.len() <= 4 {
                            ui.push_id(("short_section_views", self.page), |ui| {
                                self.shell_sidebar_section_views(ui, ctx);
                            });
                        } else {
                            self.shell_sidebar_section_views(ui, ctx);
                        }
                    }
                });
            });
    }

    fn shell_section_views(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        close_on_select: bool,
    ) {
        let reveal_active_group =
            sync_navigation_search(&mut self.shell, self.page, self.view, self.locale);
        let mut active_group_was_rendered = false;
        let views = PAGES[self.page].1;
        if views.len() <= 4 {
            for (index, &view) in views.iter().enumerate() {
                if views.len() > 1
                    && !close_on_select
                    && is_duplicate_default_section_view(self.page, index, self.locale)
                {
                    continue;
                }
                if ui.selectable_label(self.view == index, localized_view_label(self.locale, view))
                    .on_hover_text(localized_view_description(self.locale, view))
                    .clicked()
                {
                    self.open_destination(ctx, self.page, index);
                    if close_on_select {
                        ui.close();
                    }
                }
            }
            self.shell.navigation_reveal_pending = false;
            return;
        }
        let query_label = ui.small(localized(self.locale, "Find within section"));
        let query_response = ui
            .add(
                egui::TextEdit::singleline(&mut self.shell.navigation_query)
                    .desired_width(f32::INFINITY)
                    .id_salt(("section_view_filter", self.scope_id, self.page)),
            )
            .labelled_by(query_label.id);
        query_response.widget_info(|| {
            egui::WidgetInfo::labeled(
                egui::Role::TextInput,
                ui.is_enabled(),
                localized(self.locale, "Find in this section"),
            )
        });
        if query_response.lost_focus() && ui.input(|input| input.key_pressed(egui::Key::Enter)) {
            let matches = section_views(self.page, &self.shell.navigation_query, self.locale);
            if let Some(index) = section_search_target(&self.shell.navigation_query, &matches) {
                self.shell.navigation_query.clear();
                self.shell.navigation_reveal_pending = true;
                self.open_destination(ctx, self.page, index);
                if close_on_select {
                    ui.close();
                }
                return;
            }
        }
        if !self.shell.navigation_query.is_empty()
            && ui
                .small_button(localized(self.locale, "Clear section filter"))
                .clicked()
        {
            self.shell.navigation_query.clear();
        }
        let matches = section_views(self.page, &self.shell.navigation_query, self.locale);
        if matches.is_empty() {
            ui.label(localized(
                self.locale,
                "No matching views. Try a shorter search.",
            ));
            return;
        }
        let filter_active = !self.shell.navigation_query.trim().is_empty();
        let active_group = view_group(self.current());
        let group_scroll_id = egui::Id::unique(("popup_section_groups", self.scope_id, self.page));
        let mut render_groups = |ui: &mut egui::Ui| {
            let mut start = 0;
            while start < matches.len() {
                let first = views[matches[start]];
                let group = view_group(first);
                let mut end = start + 1;
                while end < matches.len() && view_group(views[matches[end]]) == group {
                    end += 1;
                }
                let group_matches = &matches[start..end];
                active_group_was_rendered |= reveal_active_group && group == active_group;
                let (heading, accessible_heading) =
                    navigation_group_heading(self.locale, first, group_matches.len());
                let header_response = theme::disclosure(
                    ui, ("section_views_group", self.page, group, filter_active), &heading, &accessible_heading,
                    group == active_group || filter_active,
                    filter_active || (reveal_active_group && group == active_group),
                    |ui| {
                        for &index in group_matches {
                            let view = views[index];
                            let response = ui
                                .selectable_label(
                                    self.view == index,
                                    localized_view_label(self.locale, view),
                                )
                                .on_hover_text(localized_view_description(self.locale, view));
                            if close_on_select && reveal_active_group && self.view == index {
                                response.scroll_to_me(Some(egui::Align::Center));
                            }
                            if response.clicked() {
                                self.open_destination(ctx, self.page, index);
                                if close_on_select {
                                    ui.close();
                                }
                            }
                        }
                    },
                );
                header_response.on_hover_text(accessible_heading);
                start = end;
            }
        };
        if close_on_select {
            let viewport_height = ctx.input(|input| input.content_rect().height());
            egui::ScrollArea::vertical()
                .id_salt(group_scroll_id)
                .max_height((viewport_height * 0.55).clamp(90.0, 500.0))
                .auto_shrink([false, true])
                .show(ui, &mut render_groups);
        } else {
            render_groups(ui);
        }
        if active_group_was_rendered {
            self.shell.navigation_reveal_pending = false;
        }
    }

    fn shell_popup_section_views(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let viewport = ctx.input(|input| input.content_rect().size());
        ui.set_width((viewport.x - 48.0).clamp(120.0, 320.0));
        self.shell_section_views(ui, ctx, true);
    }

    fn shell_sidebar_section_views(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let reveal_active_group =
            sync_navigation_search(&mut self.shell, self.page, self.view, self.locale);
        if PAGES[self.page].1.len() <= 4 {
            let views = PAGES[self.page].1;
            self.shell.navigation_scroll_offset = None;
            egui::ScrollArea::vertical()
                .id_salt(("short_sidebar_section_views", self.scope_id, self.page))
                .max_height(ui.available_height().max(0.0))
                .auto_shrink([false, true])
                .show(ui, |ui| {
                    ui.set_max_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 2.0;
                    for (index, &view) in views.iter().enumerate() {
                        if views.len() > 1
                            && is_duplicate_default_section_view(self.page, index, self.locale)
                        {
                            continue;
                        }
                        let response = ui
                            .add_sized([ui.available_width(), 31.0],
                                egui::Button::selectable(self.view == index,
                                    localized_view_label(self.locale, view)).right_text("").truncate())
                            .on_hover_text(localized_view_description(self.locale, view));
                        response.widget_info(|| egui::WidgetInfo::selected(
                            egui::Role::Button, ui.is_enabled(), self.view == index,
                            localized_view_label(self.locale, view),
                        ));
                        if should_reveal_sidebar_row(reveal_active_group, self.view == index, response.gained_focus()) {
                            response.scroll_to_me(Some(egui::Align::Center));
                        }
                        if response.clicked() {
                            self.open_destination(ctx, self.page, index);
                        }
                    }
                    if self.page == 0 {
                        ui.add_space(12.0);
                        ui.separator();
                        ui.add_space(8.0);
                        theme::eyebrow(ui, localized(self.locale, "Quick access"));
                        ui.add_space(4.0);
                        for name in ["Changes & commits", "Tasks", "Model inventory", "Service health"] {
                            let Some((page, view)) = view_destination(name) else { continue };
                            let response = ui.add_sized([ui.available_width(), 31.0],
                                egui::Button::new(localized_view_label(self.locale, name))
                                    .right_text(egui::RichText::new("›").color(theme::section_color(ui, page)))
                                    .frame(false).truncate())
                                .on_hover_text(localized_view_description(self.locale, name));
                            response.widget_info(|| egui::WidgetInfo::labeled(
                                egui::Role::Button, ui.is_enabled(), localized_view_label(self.locale, name),
                            ));
                            if response.gained_focus() {
                                response.scroll_to_me(Some(egui::Align::Center));
                            }
                            if response.clicked() {
                                self.open_destination(ctx, page, view);
                            }
                        }
                    }
                });
            self.shell.navigation_reveal_pending = false;
            return;
        }
        let requested_scroll_offset = self.shell.navigation_scroll_offset.take();
        let clear_label = localized(self.locale, "Clear section filter");
        let clear_visible = !self.shell.navigation_query.is_empty();
        let mut submit_search = false;
        ui.horizontal(|ui| {
            let search_label = ui.small(localized(self.locale, "Find"));
            let clear_width = if clear_visible { 28.0 } else { 0.0 };
            let search_width = (ui.available_width()
                - clear_width
                - if clear_visible { ui.spacing().item_spacing.x } else { 0.0 })
                .max(40.0);
            let response = ui
                .add(
                    egui::TextEdit::singleline(&mut self.shell.navigation_query)
                        .desired_width(search_width)
                        .id_salt(("sidebar_section_filter", self.scope_id, self.page)),
                )
                .labelled_by(search_label.id);
            response.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::TextInput,
                    ui.is_enabled(),
                    localized(self.locale, "Find in this section"),
                )
            });
            if response.lost_focus() {
                submit_search = ui.input(|input| input.key_pressed(egui::Key::Enter));
                if ui.input(|input| input.key_pressed(egui::Key::Escape)) {
                    self.shell.navigation_query.clear();
                    self.shell.navigation_reveal_pending = true;
                }
            }
            let _ = response.on_hover_text(localized(self.locale, "Find in this section"));
            if clear_visible {
                let clear = ui.small_button("×").on_hover_text(clear_label);
                clear.widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), clear_label)
                });
                if clear.clicked() {
                    self.shell.navigation_query.clear();
                    self.shell.navigation_reveal_pending = true;
                }
            }
        });

        let matches: Vec<_> = section_views(self.page, &self.shell.navigation_query, self.locale)
            .into_iter()
            .filter(|&view| !self.shell.navigation_query.trim().is_empty()
                || !is_duplicate_default_section_view(self.page, view, self.locale))
            .collect();
        if submit_search {
            if let Some(index) = section_search_target(&self.shell.navigation_query, &matches) {
                self.shell.navigation_query.clear();
                self.shell.navigation_reveal_pending = true;
                self.open_destination(ctx, self.page, index);
                ctx.request_repaint();
                return;
            }
        }
        ui.add_space(5.0);
        let mut selected_rect = None;
        let mut group_top = None;
        let mut row_tops = Vec::new();
        let mut scroll_area = egui::ScrollArea::vertical()
            .id_salt(("navigation_section_results", self.scope_id, self.page, !self.shell.navigation_query.trim().is_empty()))
            .max_height(ui.available_height().max(0.0))
            .auto_shrink([false, false]);
        if let Some(offset) = requested_scroll_offset {
            scroll_area = scroll_area.vertical_scroll_offset(offset);
        }
        let scroll_output = scroll_area.show(ui, |ui| {
                ui.set_max_width(ui.available_width());
                ui.spacing_mut().item_spacing.y = 5.0;
                ui.push_id(("active_section", self.page), |ui| {
                    ui.style_mut().wrap_mode = Some(egui::TextWrapMode::Wrap);
                    if matches.is_empty() {
                        ui.label(localized(
                            self.locale,
                            "No matching views. Try a shorter search.",
                        ));
                        return;
                    }
                    let filter_active = !self.shell.navigation_query.trim().is_empty();
                    let active_group = view_group(self.current());
                    let views = PAGES[self.page].1;
                    let mut start = 0;
                    while start < matches.len() {
                        let first = views[matches[start]];
                        let group = view_group(first);
                        let mut end = start + 1;
                        while end < matches.len() && view_group(views[matches[end]]) == group {
                            end += 1;
                        }
                        let group_matches = &matches[start..end];
                        let (heading, accessible_heading) =
                            navigation_group_heading(self.locale, first, group_matches.len());
                        let header = theme::disclosure(
                            ui, ("section_views_group", self.page, group, filter_active),
                            &heading, &accessible_heading,
                            group == active_group || filter_active,
                            filter_active || (reveal_active_group && group == active_group),
                            |ui| {
                                ui.spacing_mut().item_spacing.y = 3.0;
                                for &index in group_matches {
                                    let view = views[index];
                                    let name = localized_view_label(self.locale, view);
                                    let response = ui.add(egui::Button::selectable(self.view == index, name)
                                        .min_size(egui::vec2(ui.available_width(), 31.0))
                                        .right_text("").wrap())
                                        .on_hover_text(localized_view_description(self.locale, view));
                                    response.widget_info(|| egui::WidgetInfo::selected(
                                        egui::Role::Button, ui.is_enabled(), self.view == index, name,
                                    ));
                                    if reveal_active_group {
                                        row_tops.push(response.rect.top());
                                    }
                                    if reveal_active_group && self.view == index {
                                        selected_rect = Some(response.rect);
                                    }
                                    if response.clicked() {
                                        self.open_destination(ctx, self.page, index);
                                    }
                                }
                            },
                        ).on_hover_text(accessible_heading);
                        if reveal_active_group {
                            row_tops.push(header.rect.top());
                            if group == active_group {
                                group_top = Some(header.rect.top());
                            }
                        }
                        start = end;
                    }
                });
            });
        if reveal_active_group {
            if let Some(target) = selected_rect {
                let viewport = scroll_output.inner_rect;
                let offset = scroll_output.state.unclamped_offset().y;
                let context = (viewport.height() * 0.25).min(68.0);
                let delta = if target.bottom() > viewport.bottom() - 8.0 {
                    target.bottom() - viewport.bottom() + context
                } else if target.top() < viewport.top() + 8.0 {
                    target.top() - viewport.top() - 8.0
                } else {
                    0.0
                };
                if delta.abs() > 0.5 {
                    let max_offset = (scroll_output.content_size.y - viewport.height()).max(0.0);
                    // Keep the group heading visible if it fits with the selected row.
                    let desired = viewport.top() + delta;
                    let top = group_top.filter(|&y| target.bottom() - y + 12.0 <= viewport.height())
                        .or_else(|| row_tops.iter().copied()
                            .filter(|&y| y >= desired && y <= target.top())
                            .min_by(f32::total_cmp))
                        .unwrap_or(desired);
                    let requested = offset + top - viewport.top() - 2.0;
                    // At the end of the list a hard clamp can cut through the
                    // preceding label. Keep a complete row above the group.
                    let next = if requested > max_offset {
                        row_tops.iter()
                            .map(|&y| offset + y - viewport.top() - 2.0)
                            .filter(|&y| y >= 0.0 && y <= max_offset
                                && target.bottom() + offset - y <= viewport.bottom() - 8.0)
                            .max_by(f32::total_cmp)
                            .unwrap_or(max_offset)
                    } else {
                        requested.max(0.0)
                    };
                    if (next - offset).abs() > 0.5 {
                        self.shell.navigation_scroll_offset = Some(next);
                        ctx.request_repaint();
                    } else {
                        self.shell.navigation_reveal_pending = false;
                    }
                } else {
                    self.shell.navigation_reveal_pending = false;
                }
            }
        }
    }

    pub(super) fn shell_page_heading(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.overview_toolbar_controls(ctx) {
            return;
        }
        let compact = self.navigation_is_compact(ctx);
        let window = ctx.input(|i| i.content_rect().size());
        let short = window.y < 650.0;
        let narrow_heading = window.x < 540.0 && !short;
        let inline_tools = compact
            || short
            || narrow_heading
            // The desktop task list uses the full heading and reserved action width.
            || ((self.current() == "Overview" || self.is_task_result()) && !self.raw_view);
        let compact_short = compact && short;
        let selected_trace = self.has_selected_trace();
        // The graph view owns its inventory refresh and offline connectivity probe.
        let graph_heading = self.current() == "Architecture connections" && !self.raw_view;
        let show_shell_refresh = !graph_heading && (!selected_trace || self.raw_view || self.shell.expanded_actions);
        let show_navigation = compact || narrow_heading || inline_tools
            || (self.current() == "Trace index" && !selected_trace);
        let navigation_row = |ui: &mut egui::Ui| {
            ui.spacing_mut().item_spacing.x = 4.0;
            ui.add_enabled_ui(self.can_navigate(), |ui| {
                let current = self.current();
                let heading_locale = self.locale;
                let full_current_label = localized_view_label(heading_locale, current);
                let use_short_heading =
                    matches!(current, "Requests" | "Endpoint analytics")
                        && ui.available_width() < 420.0;
                let current_heading_label = if use_short_heading {
                    localized(
                        self.locale,
                        if current == "Endpoint analytics" {
                            "Endpoints"
                        } else {
                            "Requests"
                        },
                    )
                } else {
                    full_current_label
                };
                let current_heading = |ui: &mut egui::Ui, size: f32| {
                    if graph_heading { return; }
                    let label = egui::Label::new(
                        egui::RichText::new(current_heading_label)
                            .size(size)
                            .strong(),
                    )
                    .truncate();
                    if use_short_heading {
                        ui.add(label)
                            .on_hover_text(format!(
                                "{}\n{}",
                                full_current_label,
                                localized_view_description(heading_locale, current)
                            ))
                            .widget_info(|| {
                                egui::WidgetInfo::labeled(
                                    egui::Role::Label,
                                    true,
                                    full_current_label,
                                )
                            });
                    } else {
                        ui.add(label).on_hover_text(localized_view_description(heading_locale, current));
                    }
                };
                let has_views_menu = PAGES[self.page].1.iter().any(|target| *target != current);
                let required_width = heading_label_width(
                    ui,
                    current_heading_label,
                ) + (if has_views_menu {
                    heading_button_width(ui, localized(self.locale, "Views"), 24.0)
                        + ui.spacing().item_spacing.x * 2.0
                        + 8.0
                } else {
                    0.0
                }) + compact_heading_controls_width(
                    ui,
                    ctx,
                    self,
                    selected_trace,
                    show_shell_refresh,
                );
                if compact_short && ui.available_width() >= required_width {
                    ui.horizontal(|ui| {
                        current_heading(ui, 18.0);

                        if has_views_menu {
                            let label = localized(self.locale, "Find a view in {}").replace(
                                "{}",
                                localized_page_label(self.locale, PAGES[self.page].0),
                            );
                            let accessible_label = label.clone();
                            ui.push_id(("section_views_menu", self.page), |ui| {
                                let menu = egui::containers::menu::MenuButton::new(
                                    localized(self.locale, "Views"),
                                )
                                .config(
                                    egui::containers::menu::MenuConfig::new().close_behavior(
                                        egui::PopupCloseBehavior::CloseOnClickOutside,
                                    ),
                                )
                                .ui(ui, |ui| {
                                    self.shell_popup_section_views(ui, ctx);
                                })
                                .0
                                .on_hover_text(label);
                                menu.widget_info(|| {
                                    egui::WidgetInfo::labeled(
                                        egui::Role::Button,
                                        self.can_navigate(),
                                        accessible_label.clone(),
                                    )
                                });
                                if menu.clicked() {
                                    self.shell.navigation_reveal_pending = true;
                                }
                            });
                        }

                        if has_views_menu {
                            ui.separator();
                        }
                        self.shell_heading_actions(
                            ui,
                            ctx,
                            inline_tools,
                            narrow_heading,
                            true,
                            selected_trace,
                            show_shell_refresh,
                        );
                    });
                } else {
                    ui.horizontal_wrapped(|ui| {
                        if compact || narrow_heading || short {
                            current_heading(ui, if window.x >= 700.0 && !short { 24.0 } else { 18.0 });
                            if PAGES[self.page].1.len() > 1 {
                                let label = localized(self.locale, "Find a view in {}").replace(
                                    "{}",
                                    localized_page_label(self.locale, PAGES[self.page].0),
                                );
                                let accessible_label = label.clone();
                                ui.push_id(("section_views_menu", self.page), |ui| {
                                    let menu = egui::containers::menu::MenuButton::new(
                                        localized(self.locale, "Views"),
                                    )
                                    .config(
                                        egui::containers::menu::MenuConfig::new().close_behavior(
                                            egui::PopupCloseBehavior::CloseOnClickOutside,
                                        ),
                                    )
                                    .ui(ui, |ui| {
                                        self.shell_popup_section_views(ui, ctx);
                                    })
                                    .0
                                    .on_hover_text(label);
                                    menu.widget_info(|| {
                                        egui::WidgetInfo::labeled(
                                            egui::Role::Button,
                                            self.can_navigate(),
                                            accessible_label.clone(),
                                        )
                                    });
                                    if menu.clicked() {
                                        self.shell.navigation_reveal_pending = true;
                                    }
                                });
                            }
                        }
                        self.shell_heading_actions(
                            ui,
                            ctx,
                            inline_tools,
                            narrow_heading,
                            false,
                            selected_trace,
                            show_shell_refresh,
                        );
                    });
                }
            });
        };
        if show_navigation {
            ui.horizontal_wrapped(navigation_row);
            ui.add_space(if short || narrow_heading { 4.0 } else { 14.0 });
        }
        if inline_tools {
            if short && !compact && !narrow_heading && !graph_heading {
                ui.add(
                    egui::Label::new(theme::title(
                        localized_view_label(self.locale, self.current()),
                        20.0,
                    ))
                    .wrap(),
                );
            }
            return;
        }
        ui.horizontal(|ui| {
            let tools_width: f32 = if self.current() == "Tasks" && !self.is_task_result() {
                340.0
            } else if self.workspace_mode_in_heading() {
                300.0
            } else if self.is_task_result() {
                210.0
            } else {
                180.0
            };
            let tools_width = tools_width
                .max(compact_heading_controls_width(ui, ctx, self, selected_trace, show_shell_refresh) + 24.0)
                .min(ui.available_width() * 0.55);
            let title_width = (ui.available_width() - tools_width).max(100.0);
            ui.allocate_ui_with_layout(
                egui::vec2(title_width, 0.0),
                egui::Layout::top_down(egui::Align::Min),
                |ui| {
                    ui.set_width(title_width);
                    let category = localized_page_label(self.locale, PAGES[self.page].0);
                    if category != localized_view_label(self.locale, self.current()) {
                        let group = localized_view_group(self.locale, self.current());
                        let location = if PAGES[self.page].1.len() > 4 && window.x >= 1150.0 {
                            format!("{}  /  {}", category.to_uppercase(), group.to_uppercase())
                        } else { category.to_uppercase() };
                        let description = localized_view_description(self.locale, self.current());
                        let tint = theme::section_color(ui, self.page);
                        let mut caption = egui::text::LayoutJob::default();
                        caption.append(&location, 0.0, egui::TextFormat {
                            font_id: egui::FontId::proportional(11.0), color: tint, ..Default::default()
                        });
                        // Keep the breadcrumb intact on narrow windows. Show the
                        // purpose inline only if the whole sentence fits.
                        let hint = format!("   ·   {description}");
                        let font = egui::FontId::proportional(12.0);
                        let muted = theme::muted(ui);
                        if !description.is_empty() && title_width > 480.0
                            && ui.painter().layout_no_wrap(format!("{location}{hint}"), font.clone(), muted).size().x
                                < title_width - 12.0 {
                            caption.append(&hint, 0.0, egui::TextFormat {
                                font_id: font, color: muted, ..Default::default()
                            });
                        }
                        ui.add(egui::Label::new(caption).truncate()).on_hover_text(description);
                    }
                    if graph_heading { return; }
                    if window.x >= 1150.0 && window.y >= 700.0 {
                        theme::page_title(ui, localized_view_label(self.locale, self.current()), self.page);
                    } else {
                        ui.add(egui::Label::new(theme::title(
                            localized_view_label(self.locale, self.current()), 28.0,
                        )).wrap());
                    }
                },
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                self.shell_view_controls(ui);
                if show_shell_refresh {
                    ui.add_enabled_ui(self.can_edit_context(), |ui| {
                        let label = localized(self.locale, "Refresh");
                        let refresh = if self.response_error.is_some() && !self.current_read_is_pending() {
                            theme::primary_button(ui, label)
                        } else {
                            theme::quiet_button(ui, label)
                        };
                        if refresh
                            .on_hover_text(localized(self.locale, "Refresh this view · F5"))
                            .clicked()
                        {
                            self.refresh(ctx);
                        }
                    });
                }
                if self.workspace_mode_in_heading() {
                    self.shell_workspace_mode(ui, ctx);
                }
            });
        });
        let line = ui.separator().rect;
        let color = theme::section_color(ui, self.page);
        ui.painter().line_segment([line.left_center(), line.left_center() + egui::vec2(42.0, 0.0)],
            egui::Stroke::new(2.0, color));
    }

    fn shell_heading_actions(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        inline_tools: bool,
        narrow_heading: bool,
        compact_row: bool,
        selected_trace: bool,
        show_shell_refresh: bool,
    ) {
        if self.current() == "Trace index"
            && !selected_trace
            && theme::quiet_button(ui, localized_view_label(self.locale, "Vision review"))
                .clicked()
        {
            let (page, view) =
                view_destination("Vision review").expect("Known navigation view");
            self.open_destination(ctx, page, view);
        }
        if inline_tools {
            if !narrow_heading && !compact_row {
                ui.separator();
            }
            if self.workspace_mode_in_heading() {
                let has_workspace_control = self.workspace_mode_heading_label(ctx).is_some();
                self.shell_workspace_mode(ui, ctx);
                if has_workspace_control || !compact_row {
                    ui.add_space(8.0);
                }
            }
            if show_shell_refresh
                && ui
                    .add_enabled(
                        self.can_edit_context(),
                        egui::Button::new(localized(self.locale, "Refresh")).frame(false),
                    )
                    .on_hover_text(localized(self.locale, "Reload data for this view · F5"))
                    .clicked()
            {
                self.refresh(ctx);
            }
            self.shell_view_controls(ui);
            if self.current() == "Overview" && self.home_links_in_shell(ctx) {
                ui.separator();
                self.home_global_links(ui, ctx, true);
            }
        }
    }

    pub(super) fn workspace_first(&self) -> bool {
        matches!(
            self.current(),
            "Projects" | "Project config" | "Knowledge" | "Settings"
                | "Models & search" | "Model configuration" | "Model inventory"
                | "Resident inventory" | "Ollama management" | "Search runtimes"
                | "Optimization" | "Vision review" | "Benchmark" | "Agent setup"
                | "Client integrations" | "Settings — activity mode" | "Search workspaces"
                | "Project and diagnostics archives" | "Changes & commits"
                | "Approved actions" | "Maintenance" | "Instruction compression"
                | "Updates" | "Async jobs" | "Work orders" | "Commands"
        )
    }

    fn workspace_mode_in_heading(&self) -> bool {
        !self.shell.expanded_actions && self.workspace_first()
    }

    fn workspace_mode_heading_state(
        &self,
        ctx: &egui::Context,
    ) -> (bool, Option<&'static str>) {
        let key = egui::Id::unique(("workspace_panel", self.scope_id, self.current()));
        let workspace = ctx
            .data_mut(|data| data.get_temp::<bool>(key))
            .unwrap_or(true)
            && !self.raw_view;
        let label = if !workspace {
            Some("Workspace")
        } else if self.new_operation_result_ready() {
            Some("View result")
        } else {
            None
        };
        (workspace, label)
    }

    fn workspace_mode_heading_label(&self, ctx: &egui::Context) -> Option<&'static str> {
        self.workspace_mode_heading_state(ctx).1
    }

    fn new_operation_result_ready(&self) -> bool {
        self.snapshot.is_some()
            && self.snapshot_view != self.current()
            && self.snapshot_view != "Operator catalog"
            && self.response_error.is_none()
    }

    fn workspace_display_result_action(&self, workspace_open: bool) -> Option<&'static str> {
        if !self.workspace_first() || !workspace_open || self.raw_view {
            return None;
        }
        if self.response_error.is_some() {
            Some("View error")
        } else if self.snapshot.is_some() && !self.new_operation_result_ready() {
            Some("Results")
        } else {
            None
        }
    }

    fn shell_workspace_mode(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let key = egui::Id::unique(("workspace_panel", self.scope_id, self.current()));
        let (workspace, raw_label) = self.workspace_mode_heading_state(ctx);
        let result_ready = self.new_operation_result_ready();
        let label = raw_label.map(|label| localized(self.locale, label));
        if label.is_some_and(|label| theme::quiet_button(ui, label)
            .on_hover_text(if workspace {
                if result_ready {
                    localized(
                        self.locale,
                        "A new operation result is ready. Open its recorded response.",
                    )
                } else {
                    localized(
                        self.locale,
                        "Inspect the latest response. Your workspace and edits are kept.",
                    )
                }
            } else {
                localized(
                    self.locale,
                    "Return to the workspace and your preserved edits.",
                )
            })
            .clicked()) {
            if !workspace {
                self.raw_view = false;
            }
            ctx.data_mut(|data| data.insert_temp(key, !workspace));
        }
    }

    pub(super) fn shell_view_controls(&mut self, ui: &mut egui::Ui) {
        if self.raw_view {
            if theme::quiet_button(ui, localized(self.locale, "Close technical data")).clicked() {
                self.raw_view = false;
            }
        } else {
            let ctx = ui.ctx().clone();
            let workspace_key = egui::Id::unique(("workspace_panel", self.scope_id, self.current()));
            let workspace_open = ctx.data(|data| data.get_temp::<bool>(workspace_key)).unwrap_or(true);
            let display_result_action = self.workspace_display_result_action(workspace_open);
            ui.menu_button(localized(self.locale, "Details"), |ui| {
                if ui.add_enabled(!self.retrieval_review.dirty(), egui::Button::new(localized(self.locale, "Technical data")))
                    .on_hover_text(localized(self.locale, "Inspect the bounded response fields"))
                    .clicked()
                {
                    self.raw_view = true;
                    ui.close();
                }
                if let Some(label) = display_result_action {
                    if ui.button(localized(self.locale, label)).clicked() {
                        ctx.data_mut(|data| data.insert_temp(workspace_key, false));
                        self.raw_view = false;
                        ui.close();
                    }
                }
            });
        }
        if self.current() == "Tasks" && !self.shell.expanded_actions && !self.is_task_result() {
            ui.separator();
            if theme::quiet_button(ui, localized(self.locale, "Expand workspace"))
                .on_hover_text(localized(
                    self.locale,
                    "Open all task controls. Your result and edits are kept.",
                ))
                .clicked()
            {
                self.shell.expanded_actions = true;
            }
        }
    }

    pub(super) fn shell_dialogs(&mut self, ctx: &egui::Context) {
        if self.shell.project_open {
            self.adopt_ready_project_registry(ctx);
        }
        if self.shell.command_open {
            let mut open = true;
            let mut selected = None;
            egui::Window::new(localized(self.locale, "Go to a view"))
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_TOP, [0.0, 88.0])
                .default_width(520.0)
                .show(ctx, |ui| {
                    ui.spacing_mut().item_spacing.y = 4.0;
                    let label = ui.label(localized(self.locale, "Where do you want to go?"));
                    let input = ui
                        .add(
                            egui::TextEdit::singleline(&mut self.shell.command_query)
                                .hint_text(localized(self.locale, "View, action or symptom, e.g. slow responses"))
                                .desired_width(f32::INFINITY),
                        )
                        .labelled_by(label.id);
                    let mut selection_changed = self.shell.command_focus;
                    if self.shell.command_focus {
                        input.request_focus();
                        self.shell.command_focus = false;
                    }
                    if input.changed() {
                        selection_changed = true;
                        self.shell.command_index = 0;
                    }
                    let (matches, recent_count) = self.command_matches();
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowDown))
                    {
                        let next_index =
                            (self.shell.command_index + 1).min(matches.len().saturating_sub(1));
                        selection_changed |= next_index != self.shell.command_index;
                        self.shell.command_index = next_index;
                    }
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowUp)) {
                        let next_index = self.shell.command_index.saturating_sub(1);
                        selection_changed |= next_index != self.shell.command_index;
                        self.shell.command_index = next_index;
                    }
                    if (input.has_focus() || input.lost_focus())
                        && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Enter))
                    {
                        selected = matches.get(self.shell.command_index).copied();
                    }
                    ui.small(localized(
                        self.locale,
                        "Arrow Up/Down: select · Enter: open · Esc: close",
                    ));
                    let viewport_height = ctx.input(|input| input.content_rect().height());
                    let max_results_height = (viewport_height - 300.0).clamp(96.0, 340.0);
                    egui::ScrollArea::vertical()
                        .max_height(max_results_height)
                        .auto_shrink([false, false])
                        .show(ui, |ui| {
                            ui.spacing_mut().item_spacing.y = 1.0;
                            for (index, &(page, view)) in matches.iter().enumerate() {
                                if recent_count > 0 && (index == 0 || index == recent_count) {
                                    ui.add_space(5.0);
                                    theme::eyebrow(ui, match (self.locale, index == 0) {
                                        (settings::Locale::Czech, true) => "Nedávné pohledy",
                                        (settings::Locale::Czech, false) => "Ostatní pohledy",
                                        (_, true) => "Recent views",
                                        (_, false) => "Other views",
                                    });
                                }
                                let section_label =
                                    localized_page_label(self.locale, PAGES[page].0);
                                let view_label =
                                    localized_view_label(self.locale, PAGES[page].1[view]);
                                let label = if section_label == view_label {
                                    section_label.to_owned()
                                } else {
                                    format!("{section_label}  /  {view_label}")
                                };
                                let is_current = index == self.shell.command_index;
                                let width = ui.available_width();
                                let text = ui.painter().layout(
                                    label.clone(),
                                    egui::TextStyle::Button.resolve(ui.style()),
                                    ui.visuals().text_color(),
                                    (width - 44.0).max(1.0),
                                );
                                let (rect, row) = ui.allocate_exact_size(
                                    egui::vec2(width, (text.size().y + 10.0).max(32.0)),
                                    egui::Sense::click(),
                                );
                                if is_current || row.hovered() || row.has_focus() {
                                    ui.painter().rect_filled(
                                        rect,
                                        egui::CornerRadius::same(6),
                                        if is_current {
                                            ui.visuals().selection.bg_fill
                                        } else {
                                            ui.visuals().faint_bg_color
                                        },
                                    );
                                }
                                let icon = egui::Rect::from_center_size(
                                    egui::pos2(rect.left() + 17.0, rect.center().y),
                                    egui::vec2(16.0, 16.0),
                                );
                                theme::icon(ui.painter(), icon, page, theme::section_color(ui, page));
                                ui.painter().galley(
                                    egui::pos2(rect.left() + 34.0, rect.center().y - text.size().y / 2.0),
                                    text,
                                    ui.visuals().text_color(),
                                );
                                row.widget_info(|| {
                                    egui::WidgetInfo::labeled(
                                        egui::Role::Button,
                                        ui.is_enabled(),
                                        label.as_str(),
                                    )
                                });
                                let row = row.on_hover_text(localized_view_description(
                                    self.locale,
                                    PAGES[page].1[view],
                                ));
                                if row.clicked() {
                                    selected = Some((page, view));
                                }
                                if index == self.shell.command_index && selection_changed {
                                    row.scroll_to_me(Some(egui::Align::Center));
                                }
                            }
                            if matches.is_empty() {
                                ui.label(localized(
                                    self.locale,
                                    "No matching views. Try a shorter search.",
                                ));
                                ui.horizontal_wrapped(|ui| {
                                    let cz = self.locale == settings::Locale::Czech;
                                    for (name, en, cs) in [
                                        ("Runtime health", "Hub offline", "Hub neodpovídá"),
                                        ("Endpoint analytics", "Slow responses", "Pomalé odpovědi"),
                                        ("Recent errors", "Errors", "Chyby"),
                                    ] {
                                        if ui.button(if cz { cs } else { en })
                                            .on_hover_text(localized_view_label(self.locale, name))
                                            .clicked()
                                        {
                                            selected = view_destination(name);
                                        }
                                    }
                                });
                            }
                        });
                    if let Some(&(page, view)) = matches.get(self.shell.command_index) {
                        ui.separator();
                        ui.small(localized_view_description(self.locale, PAGES[page].1[view]));
                    }
                });
            if let Some((page, view)) = selected {
                self.open_destination(ctx, page, view);
                open = false;
            }
            self.shell.command_open = open;
        }
        activity_center::render(
            self.locale,
            ctx,
            &mut self.shell.results_open,
            &self.operations,
            &mut self.background_results,
            self.scope_id,
        );
        if self.shell.project_open {
            let mut open = true;
            let mut selected = None;
            let mut browse_registered_projects = false;
            let current_projects = self
                .snapshot
                .as_ref()
                .filter(|snapshot| {
                    self.response_error.is_none()
                        && !crate::records::preprocessing_status_stale(snapshot)
                })
                .filter(|_| {
                    self.snapshot_view == "Projects"
                        || (self.snapshot_view == "Overview"
                            && self.can_seed_registry_from_overview())
                })
                .and_then(|snapshot| {
                    if self.snapshot_view == "Overview" {
                        let source = &snapshot["dependency_status"]["preprocessing.status"];
                        if snapshot["outcome_unknown"] == true
                            || snapshot["snapshot_warming"] == true
                            || source["stale"] == true
                            || source["degraded"] == true
                            || (snapshot["success"] == false && source["degraded"] != false)
                        {
                            return None;
                        }
                        snapshot
                            .get("preprocessing")
                            .filter(|value| value.is_object() && value["success"] != false)
                            .and_then(|value| value["projects"].as_array())
                    } else if snapshot["success"] != false {
                        snapshot["projects"].as_array()
                    } else {
                        None
                    }
                })
                .cloned();
            let cached_projects = ctx.data(|data| {
                data.get_temp::<Vec<Value>>(egui::Id::unique("registered_project_inventory"))
            });
            let using_cached_projects = current_projects.is_none() && cached_projects.is_some();
            let inventory_loaded = current_projects.is_some() || cached_projects.is_some();
            if self.can_edit_context() && should_load_project_inventory_on_open(
                self.shell.project_folder_mode,
                std::mem::take(&mut self.shell.project_inventory_load_on_open),
            ) {
                self.request_projects_inventory(ctx);
            }
            let inventory_loading = self.projects_inventory_pending();
            let registered_projects = if self.shell.project_folder_mode {
                current_projects.or(cached_projects)
            } else {
                cached_projects.or(current_projects)
            }
                .unwrap_or_default()
                .into_iter()
                .filter(|project| {
                    project["root_available"] != false
                        && crate::records::project_state(project) != "missing"
                })
                .filter_map(|project| {
                    let root = project["root"].as_str()?.trim();
                    (!root.is_empty()).then(|| {
                        (
                            root.to_owned(),
                            project["project"]
                                .as_str()
                                .filter(|name| !name.trim().is_empty())
                                .unwrap_or("Project")
                                .to_owned(),
                        )
                    })
                })
                .collect::<Vec<_>>();
            let registry_visible = !registered_projects.is_empty();
            if registry_visible
                && !self.shell.project_registry_visible
                && self.shell.project_draft == self.repo
                && self.shell.project_folder_mode
            {
                self.shell.project_focus = true;
            }
            self.shell.project_registry_visible = registry_visible;
            let viewport = ctx.input(|input| input.content_rect());
            let width = (viewport.width() - 72.0).clamp(280.0, 620.0);
            let picker_title = if self.shell.project_folder_mode {
                "Open or select a project"
            } else {
                "Select a registered project"
            };
            egui::Window::new(localized(self.locale, picker_title))
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, egui::Vec2::ZERO)
                .default_width(width)
                .max_width(width)
                .show(ctx, |ui| {
                    if !self.shell.project_folder_mode {
                        if let Some(message) = self.project_registry_failure()
                            .map(|failure| failure.status_for(self.locale))
                        {
                            ui.label(message);
                            if ui.add_enabled(
                                self.can_edit_context()
                                    && !inventory_loading,
                                egui::Button::new(localized(self.locale, "Refresh")),
                            ).clicked() {
                                self.request_projects_inventory(ctx);
                            }
                        }
                    }
                    if using_cached_projects {
                        ui.small(localized(self.locale, "Showing the last loaded project list. Refresh Projects for current data."));
                    }
                    if ui.selectable_label(
                        self.repo.is_empty(), localized(self.locale, "All projects"),
                    ).clicked() {
                        selected = Some(String::new());
                    }
                    let mut matching_projects = Vec::new();
                    if !registered_projects.is_empty() {
                        let label = ui.label(localized(self.locale, "Filter registered projects"));
                        let search = ui.add(
                            egui::TextEdit::singleline(&mut self.shell.project_query)
                                .id(egui::Id::unique("registered_project_filter"))
                                .hint_text(localized(self.locale, "Project name or path…"))
                                .desired_width(ui.available_width()),
                        ).labelled_by(label.id);
                        if self.shell.project_focus {
                            search.request_focus();
                            self.shell.project_focus = false;
                        }
                        let query = self.shell.project_query.trim().to_lowercase();
                        matching_projects.extend(matching_registered_projects(
                            &registered_projects,
                            &query,
                        ));
                        if !query.is_empty() && search.lost_focus()
                            && ui.input(|input| input.key_pressed(egui::Key::Enter))
                        {
                            if let [(root, _)] = matching_projects.as_slice() {
                                selected = Some(root.clone());
                            } else {
                                search.request_focus();
                            }
                        }
                        if !self.shell.project_folder_mode
                            && !matching_projects.is_empty()
                            && (search.has_focus() || search.lost_focus())
                            && ui.input_mut(|input| {
                                input.consume_key(egui::Modifiers::NONE, egui::Key::Tab)
                            })
                        {
                            self.shell.project_keyboard_target = matching_projects
                                .first()
                                .map(|(root, _)| root.clone());
                        }
                    }
                    if registered_projects.is_empty() {
                        ui.small(localized(
                            self.locale,
                            if inventory_loaded {
                                "No registered projects are available in this view."
                            } else if inventory_loading {
                                "Loading registered projects…"
                            } else if self.service == Some(false) {
                                "Connect to the Hub to load registered projects."
                            } else {
                                "Registered project list is unavailable."
                            },
                        ));
                    } else if matching_projects.is_empty() {
                        ui.label(localized(self.locale, "No registered projects match the filter."));
                    } else if self.shell.project_folder_mode {
                        ui.horizontal_wrapped(|ui| {
                            let selected_name = registered_projects.iter()
                                .find(|(root, _)| root == &self.repo)
                                .map(|(root, name)| registered_project_label(root, name, &registered_projects))
                                .unwrap_or_else(|| localized(self.locale, "Select a registered project…").to_owned());
                            let selected_name_accessible = selected_name.clone();
                            let dropdown_width = width.min(420.0) - 24.0;
                            let project_picker = egui::ComboBox::from_id_salt("registered_project_picker")
                                .width(dropdown_width)
                                .truncate()
                                .selected_text(selected_name)
                                .show_ui(ui, |ui| {
                                    ui.set_max_width(dropdown_width);
                                    for (root, name) in matching_projects {
                                        let label = registered_project_label(root, name, &registered_projects);
                                        let accessible_label = format!("{label} · {root}");
                                        let response = ui
                                            .add(
                                                egui::Button::selectable(
                                                    root == &self.repo,
                                                    label,
                                                )
                                                .truncate(),
                                            )
                                            .on_hover_text(root);
                                        response.widget_info(|| {
                                            egui::WidgetInfo::labeled(
                                                egui::Role::Button,
                                                true,
                                                accessible_label.clone(),
                                            )
                                        });
                                        if response.clicked() {
                                            selected = Some(root.clone());
                                        }
                                    }
                                });
                            project_picker.response.widget_info(|| {
                                let mut info = egui::WidgetInfo::labeled(
                                    egui::Role::ComboBox,
                                    true,
                                    localized(self.locale, "Registered project"),
                                );
                                info.current_text_value = Some(selected_name_accessible.clone());
                                info
                            });
                        });
                    } else {
                        egui::ScrollArea::vertical()
                            .id_salt("registered_project_rows")
                            .max_height((viewport.height() - 280.0).clamp(72.0, 220.0))
                            .auto_shrink([false, true])
                            .show(ui, |ui| {
                                for (root, name) in matching_projects {
                                    let label = registered_project_label(
                                        root,
                                        name,
                                        &registered_projects,
                                    );
                                    let is_current = root == &self.repo;
                                    let display_name = if is_current {
                                        format!(
                                            "{} · {}",
                                            label,
                                            localized(self.locale, "Current")
                                        )
                                    } else {
                                        label
                                    };
                                    let accessible_label = format!("{display_name} · {root}");
                                    let available_width = ui.available_width();
                                    let response = ui
                                        .push_id(("registered_project_row", root), |ui| {
                                            ui.add_sized(
                                                [available_width, 32.0],
                                                egui::Button::selectable(is_current, ())
                                                    .left_text(display_name.clone())
                                                    .truncate(),
                                            )
                                        })
                                        .inner
                                        .on_hover_text(root);
                                    let keyboard_target = self.shell.project_keyboard_target.as_deref()
                                        == Some(root.as_str());
                                    if keyboard_target {
                                        response.request_focus();
                                        self.shell.project_keyboard_focus_id = Some(response.id);
                                        self.shell.project_keyboard_target = None;
                                    }
                                    response.widget_info(|| {
                                        egui::WidgetInfo::selected(
                                            egui::Role::Button,
                                            true,
                                            is_current,
                                            accessible_label.clone(),
                                        )
                                    });
                                    if response.has_focus() {
                                        ui.painter().rect_stroke(
                                            response.rect,
                                            7.0,
                                            egui::Stroke::new(1.0, theme::accent(ui)),
                                            egui::StrokeKind::Inside,
                                        );
                                    }
                                    if response.clicked()
                                        || (response.has_focus()
                                            && ui.input(|input| input.key_pressed(egui::Key::Enter)))
                                    {
                                        selected = Some(root.clone());
                                    }
                                }
                            });
                    }
                    ui.horizontal_wrapped(|ui| {
                        if theme::quiet_button(
                            ui,
                            localized(self.locale, "Browse registered projects"),
                        )
                        .clicked()
                        {
                            browse_registered_projects = true;
                        }
                    });
                    if self.shell.project_folder_mode {
                        egui::CollapsingHeader::new(localized(self.locale, "Choose a folder"))
                            .default_open(true)
                            .show(ui, |ui| {
                                let label = ui.label(localized(self.locale, "Folder path"));
                                ui.horizontal(|ui| {
                                    let input_width = (ui.available_width() - 106.0).max(120.0);
                                    let mut edit =
                                        egui::TextEdit::singleline(&mut self.shell.project_draft)
                                            .id(egui::Id::unique("manual_project_path"))
                                            .hint_text(localized(self.locale, "Paste a folder path"))
                                            .desired_width(input_width)
                                            .show(ui);
                                    let response = edit.response.response.labelled_by(label.id);
                                    if self.shell.project_focus {
                                        response.request_focus();
                                        edit.state.cursor.set_char_range(Some(
                                            egui::text::CCursorRange::select_all_str(
                                                &self.shell.project_draft,
                                            ),
                                        ));
                                        edit.state.store(ctx, response.id);
                                        self.shell.project_focus = false;
                                    }
                                    if response.lost_focus()
                                        && ui.input(|input| input.key_pressed(egui::Key::Enter))
                                        && !self.shell.project_draft.trim().is_empty()
                                    {
                                        selected =
                                            Some(self.shell.project_draft.trim().to_owned());
                                    }
                                    if ui.button(localized(self.locale, "Browse…")).clicked() {
                                        if let Some(path) = rfd::FileDialog::new()
                                            .set_title(localized(self.locale, "Select repository"))
                                            .pick_folder()
                                        {
                                            self.shell.project_draft =
                                                path.to_string_lossy().into_owned();
                                        }
                                    }
                                });
                                ui.horizontal_wrapped(|ui| {
                                    if ui
                                        .add_enabled_ui(
                                            !self.shell.project_draft.trim().is_empty(),
                                            |ui| {
                                                theme::primary_button(
                                                    ui,
                                                    localized(self.locale, "Open folder"),
                                                )
                                            },
                                        )
                                        .inner
                                        .clicked()
                                    {
                                        selected =
                                            Some(self.shell.project_draft.trim().to_owned());
                                    }
                                });
                            });
                    }
                    if self.shell.project_folder_mode && !self.shell.recent_repositories.is_empty() {
                        ui.separator();
                        theme::section(ui, localized(self.locale, "RECENT PROJECTS"));
                        egui::ScrollArea::vertical()
                            .id_salt("project_chooser_recent")
                            .max_height((viewport.height() - 330.0).clamp(72.0, 250.0))
                            .show(ui, |ui| {
                                for root in &self.shell.recent_repositories {
                                    let frame = egui::Frame::new().inner_margin(8).show(ui, |ui| {
                                        ui.set_min_width(ui.available_width());
                                        ui.horizontal(|ui| {
                                            ui.label(theme::title(repository_name(root), 14.0));
                                            if root == &self.repo {
                                                theme::badge(
                                                    ui,
                                                    localized(self.locale, "Current"),
                                                    theme::muted(ui),
                                                );
                                            }
                                        });
                                        ui.add(
                                            egui::Label::new(
                                                egui::RichText::new(root)
                                                    .size(12.0)
                                                    .color(theme::muted(ui)),
                                            )
                                            .truncate(),
                                        );
                                    });
                                    let response = ui
                                        .interact(
                                            frame.response.rect,
                                            ui.make_persistent_id(("recent_project", root)),
                                            egui::Sense::click(),
                                        )
                                        .on_hover_cursor(egui::CursorIcon::PointingHand)
                                        .on_hover_text(root);
                                    response.widget_info(|| {
                                        egui::WidgetInfo::labeled(
                                            egui::Role::Button,
                                            ui.is_enabled(),
                                            format!(
                                                "{} {} · {root}",
                                                localized(self.locale, "Open"),
                                                repository_name(root)
                                            ),
                                        )
                                    });
                                    if response.hovered() || response.has_focus() {
                                        ui.painter().rect_stroke(
                                            frame.response.rect,
                                            7.0,
                                            egui::Stroke::new(1.0, theme::accent(ui)),
                                            egui::StrokeKind::Inside,
                                        );
                                    }
                                    if response.clicked() {
                                        selected = Some(root.clone());
                                    }
                                }
                            });
                    }
                });
            self.shell.project_open = open;
            if browse_registered_projects {
                self.shell.project_open = false;
                self.browse_projects(ctx);
            } else if let Some(root) = selected {
                self.select_repository(ctx, root);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use eframe::Storage;
    use std::collections::HashMap;

    #[test]
    fn every_related_view_opens_a_different_registered_destination() {
        for &view in PAGES.iter().flat_map(|(_, views)| views.iter()) {
            let target = related_view(view).unwrap_or_else(|| panic!("missing link for {view}"));
            assert_ne!(target, view);
            assert!(view_destination(target).is_some(), "{view} -> {target}");
        }
    }

    #[test]
    fn footer_localizes_only_recognized_generated_statuses() {
        use crate::settings::Locale::{Czech, English};

        assert_eq!(
            localized_footer_status(Czech, "Hub connection checked."),
            "Připojení k Hubu ověřeno."
        );
        assert_eq!(
            localized_footer_status(English, "Připojení k Hubu ověřeno."),
            "Hub connection checked."
        );
        assert_eq!(
            localized_footer_status(English, "Preferences: response received"),
            "Preferences: response received"
        );
        assert_eq!(
            localized_footer_status(Czech, "Preferences: response received"),
            "Předvolby: odpověď přijata"
        );
        assert_eq!(
            localized_footer_status(English, "Předvolby: odpověď přijata"),
            "Preferences: response received"
        );
        assert_eq!(
            localized_footer_status(Czech, "Preferences: response received (display capped)"),
            "Předvolby: odpověď přijata (zobrazení je omezené)"
        );
        let evidence = "Preferences: backend reported response received";
        assert_eq!(localized_footer_status(Czech, evidence), evidence);
    }

    #[derive(Default)]
    struct MemoryStorage(HashMap<String, String>);

    impl eframe::Storage for MemoryStorage {
        fn get_string(&self, key: &str) -> Option<String> {
            self.0.get(key).cloned()
        }

        fn set_string(&mut self, key: &str, value: String) {
            self.0.insert(key.to_owned(), value);
        }

        fn remove_string(&mut self, key: &str) {
            self.0.remove(key);
        }

        fn flush(&mut self) {}
    }

    #[test]
    fn legacy_numeric_shortcuts_open_their_native_destinations() {
        for (key, destination) in [
            (egui::Key::Num1, "Overview"),
            (egui::Key::Num2, "Requests"),
            (egui::Key::Num3, "Tasks"),
            (egui::Key::Num4, "Projects"),
            (egui::Key::Num5, "Plan board"),
            (egui::Key::Num6, "Commands"),
            (egui::Key::Num8, "Model statistics"),
            (egui::Key::Num9, "Runtime health"),
            (egui::Key::Num0, "Settings"),
        ] {
            let ctx = egui::Context::default();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    events: vec![egui::Event::Key {
                        key,
                        physical_key: Some(key),
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    }],
                    ..Default::default()
                },
                |_| app.shell_shortcuts(&ctx),
            );
            assert_eq!(app.current(), destination, "shortcut {key:?}");
        }
    }

    #[test]
    fn legacy_numeric_shortcuts_do_not_navigate_while_a_text_field_is_focused() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let mut text = String::new();
        let mut frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    events,
                    ..Default::default()
                },
                |ui| {
                    ui.add(egui::TextEdit::singleline(&mut text).id_source("shortcut_text"))
                        .request_focus();
                    app.shell_shortcuts(&ctx);
                },
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(
            &mut app,
            vec![
                egui::Event::Key {
                    key: egui::Key::Num5,
                    physical_key: Some(egui::Key::Num5),
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::Text("5".into()),
            ],
        );
        assert_eq!(app.current(), "Overview");
        assert_eq!(text, "5");
    }

    #[test]
    fn more_view_search_reaches_advanced_views_and_stays_in_its_section() {
        let (models, optimization) = view_destination("Optimization").unwrap();
        assert!(
            section_views(models, "semantic", crate::settings::Locale::English)
                .contains(&optimization)
        );
        assert!(section_views(models, "service logs", crate::settings::Locale::English).is_empty());
        for (page, (_, destinations)) in PAGES.iter().enumerate() {
            let mut views = section_views(page, "", crate::settings::Locale::English);
            views.sort_unstable();
            assert_eq!(views, (0..destinations.len()).collect::<Vec<_>>());
        }
    }

    #[test]
    fn workspace_mode_reserves_direct_action_for_new_results_and_return() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Projects").unwrap();
        app.snapshot = Some(json!({"success":true,"projects":[]}));
        app.snapshot_view = "Projects".into();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let screen_rect = Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0)));
        let labels = |app: &mut Desktop| {
            let output = crate::run_ui_frame(&ctx, egui::RawInput { screen_rect, ..Default::default() }, |ui| {
                app.shell_workspace_mode(ui, &ctx);
            });
            output.platform_output.accesskit_update.unwrap().nodes.into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned)).collect::<Vec<_>>()
        };

        let ordinary_read = labels(&mut app);
        assert!(!ordinary_read.iter().any(|label| matches!(label.as_str(), "Results" | "View result" | "Workspace")));

        app.snapshot_view = "Project config".into();
        let new_result = labels(&mut app);
        assert!(new_result.iter().any(|label| label == "View result"));

        app.snapshot_view = "Projects".into();
        let key = egui::Id::unique(("workspace_panel", app.scope_id, app.current()));
        ctx.data_mut(|data| data.insert_temp(key, false));
        let return_to_form = labels(&mut app);
        assert!(return_to_form.iter().any(|label| label == "Workspace"));

        app.response_error = Some(crate::feedback::Failure::new("Projects", "read failed"));
        ctx.data_mut(|data| data.insert_temp(key, true));
        let error = labels(&mut app);
        assert!(!error.iter().any(|label| label == "View result"));
    }

    #[test]
    fn result_and_error_display_actions_are_localized() {
        assert_eq!(translations::text(crate::settings::Locale::Czech, "Results"), "Výsledky");
        assert_eq!(translations::text(crate::settings::Locale::Czech, "View error"), "Zobrazit chybu");
    }

    #[test]
    fn display_keeps_ordinary_catalog_and_error_results_reachable() {
        let mut app = Desktop::ready_for_test();
        (app.page, app.view) = view_destination("Projects").unwrap();
        app.snapshot = Some(json!({"success":true}));
        app.snapshot_view = "Projects".into();
        assert_eq!(app.workspace_display_result_action(true), Some("Results"));

        app.snapshot_view = "Operator catalog".into();
        assert_eq!(app.workspace_display_result_action(true), Some("Results"));

        app.snapshot_view = "Project config".into();
        assert_eq!(app.workspace_display_result_action(true), None, "new operation result has the direct View result action");

        app.response_error = Some(crate::feedback::Failure::new("Projects", "read failed"));
        assert_eq!(app.workspace_display_result_action(true), Some("View error"));
        assert_eq!(app.workspace_display_result_action(false), None, "workspace return remains the only mode action while viewing results");
    }

    #[test]
    fn more_view_search_filters_and_clears_across_view_and_section_changes() {
        let locale = crate::settings::Locale::English;
        let (page, optimization) = view_destination("Optimization").unwrap();
        assert!(section_views(page, "adaptive optimization", locale).contains(&optimization));
        assert!(!section_views(page, "adaptive optimization", locale)
            .contains(&view_destination("Hardware").unwrap().1));

        let mut state = State {
            navigation_page: page,
            navigation_view: view_destination("Model inventory").unwrap().1,
            navigation_query: "installed".into(),
            ..Default::default()
        };
        assert!(sync_navigation_search(
            &mut state,
            page,
            optimization,
            locale
        ));
        assert!(state.navigation_query.is_empty());
        state.navigation_reveal_pending = false;
        assert!(!sync_navigation_search(
            &mut state,
            page,
            optimization,
            locale
        ));

        state.navigation_query = "adaptive optimization".into();
        let (projects_page, projects_view) = view_destination("Projects").unwrap();
        assert!(sync_navigation_search(
            &mut state,
            projects_page,
            projects_view,
            locale
        ));
        assert!(state.navigation_query.is_empty());
        assert_eq!(state.navigation_page, projects_page);
    }

    #[test]
    fn active_more_view_group_stays_pending_until_menu_renders_it() {
        let locale = crate::settings::Locale::English;
        let (page, inventory) = view_destination("Model inventory").unwrap();
        let (_, optimization) = view_destination("Optimization").unwrap();
        let mut state = State {
            navigation_page: page,
            navigation_view: inventory,
            ..Default::default()
        };

        assert!(sync_navigation_search(
            &mut state,
            page,
            optimization,
            locale
        ));
        assert!(sync_navigation_search(
            &mut state,
            page,
            optimization,
            locale
        ));
        state.navigation_reveal_pending = false;
        assert!(!sync_navigation_search(
            &mut state,
            page,
            optimization,
            locale
        ));
    }

    #[test]
    fn sidebar_keeps_primary_navigation_and_clears_stale_view_search() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = "/nonexistent-sidebar-test".into();
        (app.page, app.view) = view_destination("Model inventory").unwrap();
        app.shell.navigation_page = app.page;
        app.shell.navigation_view = app.view;
        app.shell.navigation_query = "installed".into();
        (app.page, app.view) = view_destination("Optimization").unwrap();
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 900.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = render(&mut app);
        let output = render(&mut app);
        assert!(app.shell.navigation_query.is_empty());
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.label() == Some("Find in this section")));
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.label() == Some("Adaptive optimization")));
        for (page, (name, _)) in PAGES.iter().enumerate() {
            let label = localized_page_label(app.locale, name);
            let accessible_label = format!("{label} section");
            assert!(
                tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::Role::Button
                        && node.label() == Some(accessible_label.as_str())
                        && node.bounds().is_some_and(|bounds| bounds.x1 <= 228.0)
                }),
                "Primary page {page} missing from sidebar"
            );
        }
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn clicking_the_current_section_returns_to_its_primary_view() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Optimization").unwrap();
        app.shell.navigation_page = app.page;
        app.shell.navigation_view = app.view;
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("Models section")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Models section is accessible");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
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
        assert_eq!(app.current(), "Models & search");
    }

    #[test]
    fn long_section_finder_opens_a_searchable_destination_list() {
        for (page, (_, destinations)) in PAGES.iter().enumerate() {
            if destinations.len() <= 4 {
                continue;
            }
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.shell.collapsed = true;
            app.repo = "/repo".into();
            app.page = page;
            app.view = 0;
            app.shell.navigation_page = page;
            app.shell.navigation_view = 0;
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1200.0, 900.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = frame(&mut app, vec![]);
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let anchor = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node
                            .label()
                            .is_some_and(|label| label.starts_with("Find a view in "))
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Section finder is missing for {}", PAGES[page].0));
            let pos = egui::pos2(
                ((anchor.x0 + anchor.x1) / 2.0) as f32,
                ((anchor.y0 + anchor.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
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
            let popup_output = frame(&mut app, vec![]);
            let tree = popup_output
                .platform_output
                .accesskit_update
                .unwrap();
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::TextInput
                    && node.label() == Some("Find in this section")
                    && !node.labelled_by().is_empty()
            }));
            assert!(popup_output.shapes.iter().any(|shape| matches!(
                &shape.shape,
                egui::Shape::Text(text) if text.galley.text() == localized(app.locale, "Find within section")
            )), "Section finder identifies its scope while TextEdit carries the accessible name");
            for &name in destinations.iter() {
                app.shell.navigation_query = name.to_string();
                let filtered = frame(&mut app, vec![])
                    .platform_output
                    .accesskit_update
                    .unwrap();
                let label = view_label(name);
                assert!(
                    filtered.nodes.iter().any(|(_, node)| {
                        node.role() == egui::Role::Button && node.label() == Some(label)
                    }),
                    "Search cannot reach {label} in {}",
                    PAGES[page].0
                );
            }
            app.shell.navigation_query.clear();
            assert!(app.pending.is_none());
        }
    }

    #[test]
    fn compact_views_selector_hides_duplicate_route_buttons_in_english_and_czech() {
        use crate::settings::Locale::{Czech, English};

        for (locale, page, expected) in [
            (English, 0, &["Activity", "Agent events"][..]),
            (English, 1, &["Index inventory", "Project settings"][..]),
            (English, 2, &["Tasks", "Run history", "Plan board"][..]),
            (English, 3, &["Memory"][..]),
            (
                English,
                4,
                &["Overview", "Installed models", "Hardware"][..],
            ),
            (
                English,
                5,
                &["Observability", "Service logs", "Recent errors"][..],
            ),
            (English, 6, &["Integrations", "Updates"][..]),
            (Czech, 0, &["Aktivita", "Události agentů"][..]),
            (Czech, 1, &["Přehled indexů", "Nastavení projektu"][..]),
            (Czech, 2, &["Úkoly", "Historie běhů", "Přehled plánů"][..]),
            (Czech, 3, &["Paměť"][..]),
            (
                Czech,
                4,
                &["Přehled", "Nainstalované modely", "Hardware"][..],
            ),
            (
                Czech,
                5,
                &["Dohled nad systémem", "Protokoly služby", "Nedávné chyby"][..],
            ),
            (Czech, 6, &["Integrace", "Aktualizace"][..]),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.page = page;
            app.view = 0;
            let frame = |app: &mut Desktop| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(390.0, 700.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.shell_page_heading(ui, &ctx),
                )
            };
            let _ = frame(&mut app);
            let tree = frame(&mut app).platform_output.accesskit_update.unwrap();
            for label in expected {
                assert!(
                    !tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(*label)
                    }),
                    "Section destination must live in Views selector, not compete with content: {label}"
                );
            }
            let finder = localized(locale, "Find a view in {}")
                .replace("{}", localized_page_label(locale, PAGES[page].0));
            let extra_destinations = PAGES[page].1.len() > 1;
            assert_eq!(tree.nodes.iter().any(|(_, node)| node.label() == Some(finder.as_str())),
                extra_destinations);
            assert!(tree.nodes.iter().any(|(_, node)| node.label() == Some(localized(locale, "Details"))));
            assert!(!tree.nodes.iter().any(|(_, node)| node.label() == Some(localized(locale, "Technical data"))));
            assert!(!tree
                .nodes
                .iter()
                .any(|(_, node)| { matches!(node.label(), Some("More views" | "View options")) }));
        }
    }

    #[test]
    fn short_window_heading_keeps_the_current_view_name_visible() {
        for size in [egui::vec2(800.0, 600.0), egui::vec2(1200.0, 600.0)] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            (app.page, app.view) = view_destination("Requests").unwrap();
            let input = || egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                ..Default::default()
            };
            let _ = crate::run_ui_frame(&ctx, input(), |ui| {
                app.shell_page_heading(ui, &ctx)
            });
            let output = crate::run_ui_frame(&ctx, input(), |ui| {
                app.shell_page_heading(ui, &ctx)
            });
            let tree = output.platform_output.accesskit_update.unwrap();
            assert!(
                tree.nodes.iter().any(|(_, node)| {
                    node.label() == Some("Request history")
                        || node.value() == Some("Request history")
                }),
                "The active view name must remain visible at {size:?}"
            );
        }
    }

    #[test]
    fn section_finder_filter_and_clear_buttons_update_the_results() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.shell.collapsed = true;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Models & search").unwrap();
        app.shell.navigation_page = app.page;
        app.shell.navigation_view = app.view;
        app.shell.navigation_query = "adaptive optimization".into();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let anchor = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node
                        .label()
                        .is_some_and(|label| label.starts_with("Find a view in "))
            })
            .and_then(|(_, node)| node.bounds())
            .expect("section finder anchor");
        let click = |app: &mut Desktop, bounds: egui::Rect| {
            let pos = bounds.center();
            for pressed in [true, false] {
                let _ = frame(
                    app,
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
        };
        click(
            &mut app,
            egui::Rect::from_min_max(
                egui::pos2(anchor.x0 as f32, anchor.y0 as f32),
                egui::pos2(anchor.x1 as f32, anchor.y1 as f32),
            ),
        );
        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Adaptive optimization")
        }));
        let clear = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Clear section filter")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Clear filter button");
        click(
            &mut app,
            egui::Rect::from_min_max(
                egui::pos2(clear.x0 as f32, clear.y0 as f32),
                egui::pos2(clear.x1 as f32, clear.y1 as f32),
            ),
        );
        assert!(app.shell.navigation_query.is_empty());
        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label()
                .is_some_and(|label| label.starts_with("HARDWARE & BENCHMARKING"))
        }), "Clearing search restores grouped default view list");
        assert!(app.operations.is_empty());
    }

    #[test]
    fn search_reaches_every_protocol_view_and_uses_multiple_terms() {
        for (page, (_, views)) in PAGES.iter().enumerate() {
            for (view, name) in views.iter().enumerate() {
                assert!(search_views(name).contains(&(page, view)), "{name}");
                assert!(!view_description(name).is_empty(), "{name}");
            }
        }
        assert_eq!(
            search_views("work plan board"),
            vec![view_destination("Plan board").unwrap()]
        );
        assert!(search_views("nonexistent_view").is_empty());
    }

    #[test]
    fn search_finds_views_by_intent_and_prefers_an_exact_title() {
        assert!(search_views("restore archive")
            .contains(&view_destination("Project and diagnostics archives").unwrap()));
        assert!(search_views("accelerator memory").contains(&view_destination("GPU").unwrap()));
        assert_eq!(
            search_views("projects").first(),
            view_destination("Projects").as_ref()
        );
    }

    #[test]
    fn czech_search_uses_translated_copy_but_returns_canonical_destinations() {
        let locale = crate::settings::Locale::Czech;
        let expected = view_destination("File leases").unwrap();
        assert_eq!(
            search_views_for_locale("Zámky souborů", locale).first(),
            Some(&expected)
        );
        assert_eq!(PAGES[expected.0].1[expected.1], "File leases");
        assert!(search_views_for_locale("Znalosti o repozitáři", locale)
            .contains(&view_destination("Knowledge").unwrap()));
        let (models, embeddings) = view_destination("Search runtimes").unwrap();
        assert!(section_views(models, "vektory", locale).contains(&embeddings));
    }

    #[test]
    fn selecting_current_all_projects_keeps_the_current_view() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.installation_open = false;
        app.repo.clear();
        (app.page, app.view) = view_destination("Plan execution").unwrap();
        app.choose_repository();
        app.select_repository(&ctx, String::new());
        assert_eq!(app.current(), "Plan execution");
        assert!(!app.shell.project_open);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn returning_to_all_projects_keeps_the_view_and_clears_project_filters() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/work/project".into();
        (app.page, app.view) = view_destination("Trace index").unwrap();
        app.trace_kind = "project-only-kind".into();
        app.trace_state = "failed".into();
        app.trace_action = "project-only-action".into();
        app.trace_query = "project-only-query".into();
        app.trace_sort = "oldest".into();
        app.trace_min_ms = 250;

        app.select_repository(&ctx, String::new());

        assert!(app.repo.is_empty());
        assert_eq!(app.current(), "Trace index");
        assert!(app.trace_kind.is_empty());
        assert!(app.trace_state.is_empty());
        assert!(app.trace_action.is_empty());
        assert!(app.trace_query.is_empty());
        assert_eq!(app.trace_sort, "newest");
        assert_eq!(app.trace_min_ms, 0);
        assert_eq!(app.operations[0].conflict_scope, "");
    }

    #[test]
    fn returning_to_all_projects_keeps_unsaved_drafts_until_explicit_choice() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.repo = "/work/project".into();
        let receipt = json!({"success":true,"file_revision":"revision-1","plan":{"id":"plan-1","title":"Original","description":"","tasks":{}}});
        let mut draft = PlanDraft::from_response(&receipt, "plan-1", "").unwrap();
        draft
            .edited
            .insert("title".into(), json!("Keep this draft"));
        app.parked_plan_drafts.push_back(draft);

        app.select_repository(&ctx, String::new());

        assert_eq!(app.repo, "/work/project");
        assert!(app.drafts.pending.is_some());
        assert_eq!(app.parked_plan_drafts[0].edited["title"], "Keep this draft");
        assert!(app.operations.is_empty());
    }

    #[test]
    fn picker_uses_names_and_distinguishes_shared_path_tails() {
        let projects: [(String, String); 3] = [
            (r"C:\long\alpha\reviews\Shared".into(), "Shared".into()),
            (r"C:\long\beta\reviews\Shared".into(), "Shared".into()),
            ("/workspace/private/other".into(), "Personal tools".into()),
        ];
        assert_eq!(
            registered_project_label(&projects[0].0, &projects[0].1, &projects),
            r"Shared · alpha\reviews\Shared"
        );
        assert_eq!(
            registered_project_label(&projects[1].0, &projects[1].1, &projects),
            r"Shared · beta\reviews\Shared"
        );
        assert_eq!(
            registered_project_label(&projects[2].0, &projects[2].1, &projects),
            "Personal tools"
        );
    }

    #[test]
    fn project_switcher_opens_registered_project_selector() {
        for width in [390.0, 1100.0] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "/work/registered-project".into();
            app.installation_open = false;
            app.pending = None;
            app.drafts.pending = None;
            (app.page, app.view) = view_destination("Tasks").unwrap();
            let input = |events| egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, 120.0),
                )),
                events,
                ..Default::default()
            };
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(&ctx, input(events), |ui| app.shell_toolbar(ui, &ctx))
            };
            let output = frame(&mut app, vec![]);
            assert!(!output.shapes.iter().any(|shape| matches!(
                &shape.shape,
                egui::Shape::Text(text) if text.galley.text().contains("☰")
            )), "Compact finder must use supported text without the missing-glyph menu symbol");
            let tree = output.platform_output.accesskit_update.unwrap();
            let layout = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().map(|label| (label.to_owned(), node.bounds())))
                .collect::<Vec<_>>();
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::Button
                        && node
                            .label()
                            .is_some_and(|label| label.contains("registered-project"))
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Project switcher missing at width {width}"));
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
            let _ = frame(
                &mut app,
                vec![egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
            let _ = frame(
                &mut app,
                vec![egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
            assert_eq!(app.current(), "Tasks");
            assert_eq!(app.repo, "/work/registered-project");
            assert!(
                app.shell.project_open,
                "Project picker failed at width {width}, bounds {bounds:?}, position {position:?}, layout {layout:?}"
            );
        }
    }

    #[test]
    fn view_search_remains_pointer_accessible_at_compact_and_standard_widths() {
        for width in [390.0, 1100.0] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.installation_open = false;
            app.pending = None;
            app.drafts.pending = None;
            let input = |events| egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, 120.0),
                )),
                events,
                ..Default::default()
            };
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(&ctx, input(events), |ui| app.shell_toolbar(ui, &ctx))
            };
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::Button
                        && node
                            .label()
                            .is_some_and(|label| label.contains("Find a view"))
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("View search missing at width {width}"));
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let _ = frame(&mut app, vec![egui::Event::PointerMoved(position)]);
            let _ = frame(
                &mut app,
                vec![egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
            let _ = frame(
                &mut app,
                vec![egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                }],
            );

            assert!(
                app.shell.command_open,
                "View search failed at width {width}"
            );
        }
    }

    #[test]
    fn project_switcher_exposes_the_selected_root_at_compact_and_standard_widths() {
        for width in [390.0, 1100.0] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = r"C:\Users\operator\work\customer\registered-project".into();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 120.0),
                    )),
                    ..Default::default()
                },
                |ui| app.shell_toolbar(ui, &ctx),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            let label = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label())
                .find(|label| label.contains("Select registered project"))
                .unwrap_or_else(|| panic!("Missing accessible project switcher at width {width}"));

            assert!(label.contains(&app.repo), "{label}");
            assert!(label.contains("Ctrl/Cmd+L"), "{label}");
        }
    }

    #[test]
    fn project_switch_shortcut_yields_to_focused_text_input() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        app.pending = None;
        app.drafts.pending = None;
        let mut text = String::new();
        let mut frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    events,
                    ..Default::default()
                },
                |ui| {
                    app.shell_shortcuts(&ctx);
                    ui.add(
                        egui::TextEdit::singleline(&mut text).id_source("project_shortcut_text"),
                    )
                    .request_focus();
                },
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::L,
                physical_key: Some(egui::Key::L),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::COMMAND,
            }],
        );

        assert!(!app.shell.project_open);
    }

    #[test]
    fn project_switch_shortcut_opens_the_registered_project_picker() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        app.pending = None;
        app.drafts.pending = None;
        assert!(app.can_navigate());
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                events: vec![egui::Event::Key {
                    key: egui::Key::L,
                    physical_key: Some(egui::Key::L),
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::COMMAND,
                }],
                ..Default::default()
            },
            |_| {
                assert!(ctx.input(|input| input.key_pressed(egui::Key::L)));
                app.shell_shortcuts(&ctx);
            },
        );

        assert!(app.shell.project_open);
    }

    #[test]
    fn command_search_key_guidance_names_the_keys_in_english_and_czech() {
        let guidance = "Arrow Up/Down: select · Enter: open · Esc: close";
        assert_eq!(
            localized(crate::settings::Locale::English, guidance),
            guidance
        );
        assert_eq!(
            localized(crate::settings::Locale::Czech, guidance),
            "Šipky nahoru/dolů: vybrat · Enter: otevřít · Esc: zavřít"
        );
    }

    #[test]
    fn command_search_keeps_unique_recent_views_within_the_project() {
        let mut app = Desktop::ready_for_test();
        let initial = (app.page, app.view);
        let tasks = view_destination("Tasks").unwrap();
        let models = view_destination("Model inventory").unwrap();
        assert!(app.navigate(tasks.0, tasks.1));
        assert!(app.navigate(models.0, models.1));
        assert!(app.navigate_history(history::Direction::Back));
        let (matches, count) = app.command_matches();
        assert_eq!(&matches[..count], &[models, initial]);
        let mut all = matches;
        all.sort_unstable();
        all.dedup();
        assert_eq!(all.len(), PAGES.iter().map(|(_, views)| views.len()).sum::<usize>());
        app.shell.command_query = "project settings".into();
        let (filtered, count) = app.command_matches();
        assert_eq!(count, 0);
        assert_eq!(filtered.first().copied(), view_destination("Project config"));
        app.shell.command_query.clear();
        app.reset_scope();
        assert_eq!(app.command_matches().1, 0);
    }

    #[test]
    fn command_search_opens_a_project_view_with_enter() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.repo.clear();
        app.shell.command_open = true;
        app.shell.command_focus = true;
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    events,
                    ..Default::default()
                },
                |_| app.shell_dialogs(&ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(&mut app, vec![egui::Event::Text("project settings".into())]);
        assert_eq!(app.shell.command_query, "project settings");
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::Enter,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert_eq!(app.current(), "Project config");
        assert!(!app.shell.command_open);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn compact_navigation_keeps_all_sections_visible_and_moves_section_views_to_content() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let input = |events| egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 600.0),
            )),
            events,
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
        let tree = output
            .platform_output
            .accesskit_update
            .expect("Native navigation tree");
        for (label, _) in PAGES {
            let accessible_label = format!("{label} section");
            let node = tree
                .nodes
                .iter()
                .map(|(_, node)| node)
                .find(|node| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(accessible_label.as_str())
                })
                .unwrap_or_else(|| panic!("Missing primary navigation: {label}"));
            let rect = node.bounds().expect("Navigation target bounds");
            assert!(
                rect.y0 >= 0.0 && rect.y1 <= 570.0 && rect.x1 <= 800.0,
                "Unreachable compact section {label}: {rect:?}"
            );
        }
        assert!(!tree.nodes.iter().any(|(_, node)| node.label() == Some("Find in this section")));
        let active_label = localized_view_label(crate::settings::Locale::English, "Overview");
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label() == Some(active_label) || node.value() == Some(active_label)
        }), "Compact mode exposes the active Home destination as text: {active_label}");
        for label in [
            localized_view_label(crate::settings::Locale::English, "Activity"),
            localized_view_label(crate::settings::Locale::English, "Agent event stream"),
        ] {
            assert!(!tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            }), "Compact heading keeps route choices inside Views: {label}");
        }
        let home_views = localized(crate::settings::Locale::English, "Find a view in {}")
            .replace("{}", localized_page_label(crate::settings::Locale::English, "Home"));
        assert!(tree.nodes.iter().any(|(_, node)| node.label() == Some(home_views.as_str())));
        assert!(
            app.operations.is_empty(),
            "Changing navigation must not dispatch a Hub operation"
        );

        let find_label = if cfg!(target_os = "macos") {
            "Find a view  Cmd+K"
        } else {
            "Find a view  Ctrl+K"
        };
        let find_actions = tree
            .nodes
            .iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(find_label)
            })
            .collect::<Vec<_>>();
        assert_eq!(find_actions.len(), 1, "Compact mode has one destination launcher");
        let find_bounds = find_actions[0]
            .1
            .bounds()
            .expect("Compact hamburger exposes the named view search action");
        let position = egui::pos2(
            ((find_bounds.x0 + find_bounds.x1) / 2.0) as f32,
            ((find_bounds.y0 + find_bounds.y1) / 2.0) as f32,
        );
        let _ = crate::run_ui_frame(
            &ctx,
            input(vec![egui::Event::PointerMoved(position)]),
            |ui| app.render_ui(ui),
        );
        let _ = crate::run_ui_frame(
            &ctx,
            input(vec![egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: true,
                modifiers: egui::Modifiers::NONE,
            }]),
            |ui| app.render_ui(ui),
        );
        // A newly opened egui Window is invisible for its first sizing pass.
        let _ = crate::run_ui_frame(
            &ctx,
            input(vec![egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: false,
                modifiers: egui::Modifiers::NONE,
            }]),
            |ui| app.render_ui(ui),
        );
        assert!(app.shell.command_open, "Compact navigation opens view search");
        // The palette window needs one visible layout pass before its rows enter AccessKit.
        let _ = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
        let palette = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
        let palette_tree = palette
            .platform_output
            .accesskit_update
            .expect("Accessible destination search");
        for destination in ["Home  /  Overview", "Home  /  Activity"] {
            assert!(palette_tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(destination)
            }), "The compact navigation palette names section and destination: {destination}");
        }
    }

    #[test]
    fn popup_section_search_stays_visible_while_destinations_scroll() {
        for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.locale = locale;
            let (page, view) = view_destination("Requests").unwrap();
            app.page = page;
            app.view = view;
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO, egui::vec2(400.0, 360.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.shell_popup_section_views(ui, &ctx),
                )
            };
            let _ = frame(&mut app, vec![]);
            let before = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            let search_bounds = |tree: &egui::accesskit::TreeUpdate| {
                tree.nodes.iter().find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::TextInput
                        && node.label() == Some(localized(locale, "Find in this section")))
                        .then(|| node.bounds()).flatten()
                }).expect("Section search remains accessible")
            };
            let original = search_bounds(&before);
            let first_group = before.nodes.iter().find_map(|(_, node)| {
                if node.role() == egui::accesskit::Role::DisclosureTriangle {
                    node.label().zip(node.bounds()).map(|(label, bounds)| (label.to_owned(), bounds))
                } else {
                    None
                }
            }).expect("A section group is visible");
            let position = egui::pos2(100.0, (original.y1 + 40.0) as f32);
            let _ = frame(&mut app, vec![
                egui::Event::PointerMoved(position),
                egui::Event::MouseWheel {
                    unit: egui::MouseWheelUnit::Point,
                    delta: egui::vec2(0.0, -180.0),
                    phase: egui::TouchPhase::Move,
                    modifiers: egui::Modifiers::NONE,
                    source: egui::MouseWheelSource::Wheel,
                },
            ]);
            let after = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            assert_eq!(search_bounds(&after), original);
            let group_after = after.nodes.iter().find_map(|(_, node)| {
                (node.label() == Some(first_group.0.as_str())).then(|| node.bounds()).flatten()
            });
            assert_ne!(group_after, Some(first_group.1), "Section groups must scroll");
        }
    }

    #[test]
    fn compact_short_heading_keeps_controls_together_and_exposes_all_section_views() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let input = |events| egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(500.0, 540.0),
                )),
                events,
                ..Default::default()
            };
            let _ = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
            let output = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
            let tree = output
                .platform_output
                .accesskit_update
                .expect("Compact short heading accessibility tree");
            let bounds = |label: &str| {
                tree.nodes
                    .iter()
                    .find(|(_, node)| {
                        node.label() == Some(label) || node.value() == Some(label)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing compact heading control {label}"))
            };
            let active = bounds(localized_view_label(locale, "Overview"));
            for label in [localized(locale, "Refresh"), localized(locale, "Details")] {
                let control = bounds(label);
                assert!(
                    ((control.y0 + control.y1) - (active.y0 + active.y1)).abs() <= 2.0,
                    "Active view and {label} stay on one row: active={active:?}, control={control:?}"
                );
            }
            let section_label = localized_page_label(locale, "Home");
            let menu_label = localized(locale, "Find a view in {}").replace("{}", section_label);
            let menu = bounds(&menu_label);
            let refresh = bounds(localized(locale, "Refresh"));
            assert!(
                refresh.x0 > menu.x1 + 4.0,
                "Refresh action is visibly separated from Views: views={menu:?}, refresh={refresh:?}"
            );
            assert!(
                ((menu.y0 + menu.y1) - (active.y0 + active.y1)).abs() <= 2.0,
                "Active view and Views chooser stay on one row: active={active:?}, menu={menu:?}"
            );

            let hidden_view = localized_view_label(locale, "Agent event stream");
            assert!(
                !tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(hidden_view)
                }),
                "A quick view that does not fit is omitted from the row"
            );
            let position = egui::pos2(
                ((menu.x0 + menu.x1) / 2.0) as f32,
                ((menu.y0 + menu.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = crate::run_ui_frame(
                    &ctx,
                    input(vec![
                        egui::Event::PointerMoved(position),
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ]),
                    |ui| app.render_ui(ui),
                );
            }
            let menu_tree = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui))
                .platform_output
                .accesskit_update
                .expect("Open Views menu accessibility tree");
            for view in ["Overview", "Activity", "Agent event stream"] {
                let label = localized_view_label(locale, view);
                assert!(menu_tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                }), "The Views menu retains section destination {label}");
            }
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn narrow_requests_heading_uses_short_visible_title_with_full_accessible_name() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, view) = view_destination("Requests").unwrap();
            app.page = page;
            app.view = view;
            app.shell.navigation_page = page;
            app.shell.navigation_view = view;
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(390.0, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| app.shell_page_heading(ui, &ctx),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            let nodes = &tree.nodes;
            let full_title = localized_view_label(locale, "Requests");
            let title = nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Label
                        && node.label().or_else(|| node.value()) == Some(full_title)
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Full Requests title remains accessible");
            let button_bounds = |label: &str| {
                nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(label)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing Requests heading control {label}"))
            };
            let refresh = button_bounds(localized(locale, "Refresh"));
            let data = button_bounds(localized(locale, "Details"));
            let views_label = localized(locale, "Find a view in {}")
                .replace("{}", localized_page_label(locale, "Work"));
            let views = button_bounds(&views_label);
            for (name, bounds) in [("Views", views), ("Refresh", refresh), ("Details", data)] {
                assert!(bounds.x0 >= 0.0 && bounds.x1 <= 390.0, "{name} remains in narrow window: {bounds:?}");
                assert!(
                    ((bounds.y0 + bounds.y1) - (title.y0 + title.y1)).abs() < 12.0,
                    "{name} stays aligned with shortened Requests title: {bounds:?} / {title:?}"
                );
            }
            assert!(output.shapes.iter().any(|clipped| matches!(
                &clipped.shape,
                egui::Shape::Text(text) if text.galley.text() == localized(locale, "Requests")
            )), "Narrow heading uses localized Requests label");
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn compact_czech_heading_keeps_title_views_and_tools_together_at_125_percent() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::Czech;
        (app.page, app.view) = view_destination("Model inventory").unwrap();
        app.shell.navigation_page = app.page;
        app.shell.navigation_view = app.view;
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(640.0, 480.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output
            .platform_output
            .accesskit_update
            .expect("125 percent compact heading accessibility tree");
        let bounds = |label: &str| {
            tree.nodes
                .iter()
                .find(|(_, node)| node.label() == Some(label) || node.value() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing Czech compact heading element {label}"))
        };
        let title = bounds(localized_view_label(app.locale, "Model inventory"));
        let finder = localized(app.locale, "Find a view in {}")
            .replace("{}", localized_page_label(app.locale, PAGES[app.page].0));
        let views = bounds(&finder);
        let refresh = bounds(localized(app.locale, "Refresh"));
        let data = bounds(localized(app.locale, "Details"));
        for (label, rect) in [("Views", views), ("Refresh", refresh), ("Details", data)] {
            assert!(
                ((rect.y0 + rect.y1) - (title.y0 + title.y1)).abs() <= 2.0,
                "Title and {label} share the compact row: title={title:?}, element={rect:?}"
            );
        }
        assert!(app.operations.is_empty());
    }

    #[test]
    fn full_navigation_hides_only_the_duplicate_default_project_link() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, child_view) = view_destination("Project config").unwrap();
            app.page = page;
            app.view = child_view;
            app.shell.navigation_page = page;
            app.shell.navigation_view = child_view;
            let input = |events| egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1280.0, 800.0),
                )),
                events,
                ..Default::default()
            };

            let _ = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
            let output = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            let page_label = localized_page_label(locale, PAGES[page].0);
            let parent_label = theme::navigation_accessible_label(locale, page_label);
            let accessible_names = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or(node.value()))
                .map(str::to_owned)
                .collect::<Vec<_>>();
            let parent = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(parent_label.as_str())
                })
                .map(|(_, node)| node)
                .unwrap_or_else(|| {
                    panic!(
                        "Parent section remains available as {parent_label}; accessible names: {accessible_names:?}"
                    )
                });
            assert_eq!(parent.toggled(), Some(egui::accesskit::Toggled::True));
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label()
                        == Some(localized_view_label(locale, PAGES[page].1[child_view]))
            }));
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label()
                        == Some(localized_view_label(locale, PAGES[page].1[default_view(page) + 1]))
            }));
            let bounds = parent.bounds().unwrap();
            assert!(!tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(page_label)
                    && node.bounds().is_some_and(|candidate| {
                        candidate.x0 >= bounds.x0
                            && candidate.x0 < bounds.x1
                            && candidate.y0 > bounds.y1
                    })
            }), "The default child must not repeat its parent inside the sidebar");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = crate::run_ui_frame(
                    &ctx,
                    input(vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ]),
                    |ui| app.render_ui(ui),
                );
            }
            assert_eq!(app.current(), "Projects");
            let output = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(parent_label.as_str())
                    && node.toggled() == Some(egui::accesskit::Toggled::True)
            }));
        }
    }

    #[test]
    fn expanded_sidebar_exposes_grouped_views_without_heading_menu() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Hardware").unwrap();
        app.page = page;
        app.view = view;
        app.shell.navigation_page = page;
        app.shell.navigation_view = view;
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1280.0, 800.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output
            .platform_output
            .accesskit_update
            .expect("Native navigation tree");

        for group in [
            "MODEL LIFECYCLE",
            "HARDWARE & BENCHMARKING",
            "TELEMETRY & ROUTING",
            "LAYA & SEARCH",
        ] {
            assert!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label().is_some_and(|label| label.starts_with(group))),
                "Expanded Models sidebar must expose {group}"
            );
        }
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::TextInput
                && node.label() == Some("Find in this section")
        }));
        assert!(!tree
            .nodes
            .iter()
            .any(|(_, node)| node.label() == Some("More views")));
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.label() == Some("Accelerators")));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn short_sections_use_direct_localized_links_in_sidebar_and_views_menu() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, view) = view_destination("Overview").unwrap();
            app.page = page;
            app.view = view;
            app.shell.navigation_page = page;
            app.shell.navigation_view = view;
            let input = || egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 900.0),
                )),
                ..Default::default()
            };

            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            for destination in ["Overview", "Activity", "Agent event stream"] {
                let label = localized_view_label(locale, destination);
                assert!(tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(label)
                        && node.bounds().is_some_and(|bounds| bounds.x1 <= 228.0)
                }), "Expanded sidebar should show direct {destination} link in {locale:?}");
            }
            assert!(!tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::TextInput
                    && node.label() == Some(localized(locale, "Find in this section"))
            }));
            let short_links = ["Overview", "Activity", "Agent event stream"]
                .iter()
                .filter_map(|destination| {
                    let label = localized_view_label(locale, destination);
                    tree.nodes.iter().find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(label))
                        .then(|| node.bounds())
                        .flatten()
                    })
                })
                .collect::<Vec<_>>();
            assert_eq!(short_links.len(), 3);
            let min_y = short_links.iter().map(|bounds| bounds.y0).fold(f64::INFINITY, f64::min);
            let max_y = short_links.iter().map(|bounds| bounds.y1).fold(f64::NEG_INFINITY, f64::max);
            assert!(max_y - min_y < 110.0, "Short section links should not sit in tall empty frame: {short_links:?}");

            let menu = crate::run_ui_frame(&ctx, input(), |ui| {
                app.shell_section_views(ui, &ctx, true);
            });
            let menu_tree = menu.platform_output.accesskit_update.unwrap();
            for destination in ["Overview", "Activity", "Agent event stream"] {
                let label = localized_view_label(locale, destination);
                assert!(menu_tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(label)
                }), "Compact Views menu should show direct {destination} link in {locale:?}");
            }
            assert!(!menu_tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::TextInput
                    && node.label() == Some(localized(locale, "Find in this section"))
            }));

            let short_input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(500.0, 540.0),
                )),
                ..Default::default()
            };
            let short_menu = crate::run_ui_frame(&ctx, short_input, |ui| {
                app.shell_section_views(ui, &ctx, true);
            });
            let short_tree = short_menu.platform_output.accesskit_update.unwrap();
            for destination in ["Overview", "Activity", "Agent event stream"] {
                let label = localized_view_label(locale, destination);
                assert!(short_tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(label)
                        && node.bounds().is_some_and(|bounds| bounds.y1 <= 540.0)
                }), "Short window should keep direct {destination} choice reachable in {locale:?}");
            }
        }
    }

    #[test]
    fn expanded_sidebar_and_task_heading_actions_fit_their_available_width() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Requests").unwrap();
        app.page = page;
        app.view = view;
        app.shell.navigation_page = page;
        app.shell.navigation_view = view;
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1280.0, 800.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let sidebar = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let group_count = PAGES[page]
            .1
            .iter()
            .filter(|view| view_group(view) == view_group("Requests"))
            .count();
        let expected_group = format!(
            "{} ({group_count})",
            localized(app.locale, "Requests")
        );
        let expected_accessible_group = format!(
            "{} ({group_count})",
            localized_view_group(app.locale, "Requests")
        );
        let group_text = sidebar.shapes.iter().find_map(|clipped| match &clipped.shape {
            egui::Shape::Text(text) if text.galley.text().starts_with(&expected_group) => {
                Some((
                    clipped.clip_rect,
                    egui::Rect::from_min_size(text.pos, text.galley.size()),
                ))
            }
            _ => None,
        }).expect("Requests group heading is rendered");
        assert!(
            group_text.0.contains_rect(group_text.1),
            "Expanded Requests group heading must fit without clipping: clip={:?}, text={:?}",
            group_text.0,
            group_text.1
        );
        let tree = sidebar
            .platform_output
            .accesskit_update
            .expect("Expanded sidebar accessibility tree");
        let accessible_group = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::DisclosureTriangle
                    && node.label() == Some(expected_accessible_group.as_str())
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Full Requests group name is exposed as an accessible disclosure");
        assert!(
            accessible_group.x0 >= 0.0
                && accessible_group.x1 <= 1280.0
                && accessible_group.y0 >= 0.0
                && accessible_group.y1 <= 800.0,
            "Accessible Requests group header must remain within the window: {accessible_group:?}"
        );

        let (page, view) = view_destination("Tasks").unwrap();
        app.page = page;
        app.view = view;
        app.shell.navigation_page = page;
        app.shell.navigation_view = view;
        app.shell.expanded_actions = false;
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let heading = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = heading
            .platform_output
            .accesskit_update
            .expect("Task heading accessibility tree");
        for (label, minimum_width) in [
            ("Refresh", 40.0),
            ("Details", 40.0),
            ("Expand workspace", 90.0),
        ] {
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(localized(app.locale, label))
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing task heading button {label}"));
            assert!(
                bounds.x1 - bounds.x0 >= f64::from(minimum_width)
                    && bounds.x0 >= 0.0
                    && bounds.x1 <= 1280.0,
                "Task heading button {label} must keep natural width inside window: {bounds:?}"
            );
        }
    }

    #[test]
    fn expanded_sidebar_keeps_search_visible_and_reveals_changed_destination_once() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, initial_view) = view_destination("Hardware").unwrap();
            app.page = page;
            app.view = initial_view;
            app.shell.navigation_page = page;
            app.shell.navigation_view = initial_view;
            let input = |events| egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1280.0, 600.0),
                )),
                events,
                ..Default::default()
            };
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(&ctx, input(events), |ui| app.render_ui(ui))
            };

            let _ = frame(&mut app, vec![]);
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let search_name = localized(locale, "Find in this section");
            let search_before = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::TextInput
                        && node.label() == Some(search_name)
                        && !node.labelled_by().is_empty()
                })
                .map(|(_, node)| node.bounds().unwrap())
                .expect("Sidebar search remains accessible");
            assert!(search_before.y0 >= 0.0 && search_before.y1 < 600.0);
            assert!(output.shapes.iter().any(|shape| matches!(
                &shape.shape,
                egui::Shape::Text(text) if text.galley.text() == localized(locale, "Find")
            )), "The short localized search label should remain visible");

            let _ = frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(egui::pos2(100.0, 540.0)),
                    egui::Event::MouseWheel {
                        unit: egui::MouseWheelUnit::Point,
                        delta: egui::vec2(0.0, -900.0),
                        phase: egui::TouchPhase::Move,
                        source: egui::MouseWheelSource::Wheel,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
            let scrolled = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            let search_after_scroll = scrolled
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::TextInput
                        && node.label() == Some(search_name)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap();
            assert_eq!(search_after_scroll, search_before);

            let target_view = PAGES[page].1.len() - 1;
            app.view = target_view;
            // ScrollArea can apply the wheel offset before the reveal settles.
            for _ in 0..6 {
                let _ = frame(&mut app, vec![]);
            }
            let revealed = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            let target_name = localized_view_label(locale, PAGES[page].1[target_view]);
            let target_bounds = revealed
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(target_name)
                })
                .and_then(|(_, node)| node.bounds())
                .expect("New active view is revealed inside the results pane");
            assert!(target_bounds.y0 >= search_after_scroll.y1,
                "Active view must be below search: target={target_bounds:?}, search={search_after_scroll:?}");
            assert!(
                target_bounds.y1 < 600.0,
                "Selected view {target_name:?} ({page}:{target_view}) must fit in sidebar viewport: target={target_bounds:?}, search={search_after_scroll:?}"
            );

            app.shell.navigation_query = target_name.to_owned();
            let filtered = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            assert!(filtered.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(localized(locale, "Clear section filter"))
            }));
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn collapsed_active_group_reopens_after_destination_change_and_remains_collapsible() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, hardware) = view_destination("Hardware").unwrap();
        let (_, gpu) = view_destination("GPU").unwrap();
        app.page = page;
        app.view = hardware;
        app.shell.navigation_page = page;
        app.shell.navigation_view = hardware;
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    // This regression exercises the expanded sidebar; under 960 px the
                    // navigation intentionally switches to compact mode and hides these groups.
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1280.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let click = |app: &mut Desktop, bounds: egui::accesskit::Rect| {
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    app,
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
        };
        let click_disclosure = |app: &mut Desktop, bounds: egui::accesskit::Rect| {
            click(
                app,
                egui::accesskit::Rect {
                    x0: bounds.x0,
                    y0: bounds.y0,
                    x1: (bounds.x0 + 32.0).min(bounds.x1),
                    y1: bounds.y1,
                },
            );
        };

        let _ = frame(&mut app, vec![]);
        let mut tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let gpu_label = localized_view_label(app.locale, "GPU");
        let group_bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                node.label()
                    .is_some_and(|label| label.starts_with("HARDWARE & BENCHMARKING"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("hardware group header");
        click_disclosure(&mut app, group_bounds);
        tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert_eq!(
            tree.nodes
                .iter()
                .find_map(|(_, node)| {
                    node.label()
                        .is_some_and(|label| label.starts_with("HARDWARE & BENCHMARKING"))
                        .then_some(node.is_expanded())
                })
                .flatten(),
            Some(false),
            "manual collapse must close the hardware group"
        );
        app.view = gpu;
        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        assert_eq!(
            tree.nodes
                .iter()
                .find_map(|(_, node)| {
                    node.label()
                        .is_some_and(|label| label.starts_with("HARDWARE & BENCHMARKING"))
                        .then_some(node.is_expanded())
                })
                .flatten(),
            Some(true),
            "destination change must reveal the active hardware group"
        );

        let group_bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                node.label()
                    .is_some_and(|label| label.starts_with("HARDWARE & BENCHMARKING"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("hardware group header");
        click_disclosure(&mut app, group_bounds);
        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let tree = if tree.nodes.iter().any(|(_, node)| {
            node.label()
                .is_some_and(|label| label.starts_with("HARDWARE & BENCHMARKING"))
        }) {
            tree
        } else {
            let menu_bounds = tree
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label() == Some(gpu_label))
                        .then(|| node.bounds())
                        .flatten()
                })
                .expect("active destination menu button");
            click(&mut app, menu_bounds);
            frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap()
        };
        assert_eq!(
            tree.nodes
                .iter()
                .find_map(|(_, node)| {
                    node.label()
                        .is_some_and(|label| label.starts_with("HARDWARE & BENCHMARKING"))
                        .then_some(node.is_expanded())
                })
                .flatten(),
            Some(false),
            "manual collapse must remain after reveal"
        );
    }

    #[test]
    fn compact_section_finder_exposes_destinations_in_each_large_section() {
        let cases = [
            "Tasks",
            "Model inventory",
            "Recent errors",
            "Client integrations",
        ];
        for current in cases {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            let (page, view) = view_destination(current).unwrap();
            app.page = page;
            app.view = view;
            app.shell.navigation_page = page;
            app.shell.navigation_view = view;
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 500.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = frame(&mut app, vec![]);
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let target_menu_anchor = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node
                            .label()
                            .is_some_and(|label| label.starts_with("Find a view in "))
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Section finder is missing for {}", PAGES[page].0));
            let pos = egui::pos2(
                ((target_menu_anchor.x0 + target_menu_anchor.x1) / 2.0) as f32,
                ((target_menu_anchor.y0 + target_menu_anchor.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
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
            let _ = frame(&mut app, vec![]);
            let groups: std::collections::HashSet<_> =
                PAGES[page].1.iter().map(|name| view_group(name)).collect();
            for group in groups {
                let name = PAGES[page]
                    .1
                    .iter()
                    .find(|name| view_group(name) == group)
                    .expect("every workflow group has a destination");
                app.shell.navigation_query = name.to_string();
                let filtered = frame(&mut app, vec![])
                    .platform_output
                    .accesskit_update
                    .unwrap();
                let label = view_label(name);
                assert!(
                    filtered.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    }),
                    "{} compact search hides {label}",
                    PAGES[page].0
                );
            }
            assert!(
                app.operations.is_empty(),
                "Opening the section finder must not dispatch a Hub operation"
            );
            let target = PAGES[page]
                .1
                .iter()
                .copied()
                .find(|name| *name != current)
                .expect("Every large section has another destination");
            let target_label = view_label(target);
            app.shell.navigation_query = target_label.to_string();
            let tree = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            let target_bounds = tree
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(target_label))
                    .then(|| node.bounds())
                    .flatten()
                    .filter(|bounds| {
                        bounds.x0 >= 0.0
                            && bounds.y0 >= target_menu_anchor.y1
                            && bounds.x1 <= 800.0
                            && bounds.y1 <= 500.0
                    })
                })
                .expect("Search reveals another visible destination");
            let target_pos = egui::pos2(
                ((target_bounds.x0 + target_bounds.x1) / 2.0) as f32,
                ((target_bounds.y0 + target_bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(target_pos),
                        egui::Event::PointerButton {
                            pos: target_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            assert_eq!(
                app.current(),
                target,
                "Selecting {target_label} from compact menu did not navigate"
            );
        }
    }

    #[test]
    fn project_picker_focuses_the_recovered_registry_unless_a_path_is_being_edited() {
        for editing_path in [false, true] {
            let ctx = egui::Context::default();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.service = Some(false);
            app.repo = "/repo/original".into();
            app.choose_repository();
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1000.0, 800.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |_| app.shell_dialogs(&ctx),
                )
            };
            frame(&mut app, vec![]);
            if editing_path {
                frame(&mut app, vec![egui::Event::Text("/manual/".into())]);
                assert_eq!(app.shell.project_draft, "/manual/");
            }
            app.service = Some(true);
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique("registered_project_inventory"),
                    vec![json!({"root":"/repo/beta", "project":"Beta"})],
                );
            });
            frame(&mut app, vec![]);
            frame(&mut app, vec![egui::Event::Text("beta".into())]);
            if editing_path {
                assert_eq!(app.shell.project_draft, "/manual/beta");
                assert!(app.shell.project_query.is_empty());
            } else {
                assert_eq!(app.shell.project_draft, "/repo/original");
                assert_eq!(app.shell.project_query, "beta");
            }
        }
    }

    #[test]
    fn registered_project_filter_matches_names_and_normalized_path_substrings() {
        let projects = vec![
            (r"C:\long\alpha\reviews\Shared".to_owned(), "Shared".to_owned()),
            (r"D:\long\beta\reviews\Shared".to_owned(), "Shared".to_owned()),
            ("/workspace/private/other".to_owned(), "Personal tools".to_owned()),
        ];

        assert_eq!(matching_registered_projects(&projects, " sha ").len(), 2);
        let beta = matching_registered_projects(&projects, "beta/reviews/shared");
        assert_eq!(beta.len(), 1);
        assert_eq!(beta[0].0, r"D:\long\beta\reviews\Shared");
        let alpha = matching_registered_projects(&projects, r"ALPHA\REVIEWS\SHARED");
        assert_eq!(alpha.len(), 1);
        assert_eq!(alpha[0].0, r"C:\long\alpha\reviews\Shared");
        assert_eq!(matching_registered_projects(&projects, "missing/path").len(), 0);
    }

    #[test]
    fn same_named_registered_projects_keep_path_caption_outside_projects_view() {
        let inventory = vec![
            json!({"root":"/repo/a/Shared", "project":"Shared"}),
            json!({"root":"/repo/b/Shared", "project":"Shared"}),
        ];

        let caption = registered_project_caption("/repo/b/Shared", &inventory)
            .expect("exact registered root with same-name peer gets disambiguated caption");
        assert_eq!(caption.0, "/repo/b/Shared");
        assert!(caption.1.starts_with("Shared · "), "{}", caption.1);
        assert!(caption.1.contains("b/Shared"), "{}", caption.1);
        assert!(
            registered_project_caption("/repo/c/Shared", &inventory).is_none(),
            "matching basename alone must not grant a registered-project caption"
        );
    }

    #[test]
    fn registered_project_picker_refreshes_once_on_open() {
        assert!(should_load_project_inventory_on_open(false, true));
        assert!(!should_load_project_inventory_on_open(true, true));
        assert!(!should_load_project_inventory_on_open(false, false));

        let mut app = Desktop::ready_for_test();
        app.select_registered_project();
        assert!(app.shell.project_inventory_load_on_open);
        assert!(should_load_project_inventory_on_open(
            app.shell.project_folder_mode,
            std::mem::take(&mut app.shell.project_inventory_load_on_open),
        ));
        assert!(!app.shell.project_inventory_load_on_open);

        app.choose_repository();
        assert!(app.shell.project_folder_mode);
        assert!(!app.shell.project_inventory_load_on_open);
    }

    #[test]
    fn registered_project_inventory_states_are_localized() {
        assert_eq!(
            localized(settings::Locale::English, "Loading registered projects…"),
            "Loading registered projects…"
        );
        assert_eq!(
            localized(settings::Locale::Czech, "Loading registered projects…"),
            "Načítají se registrované projekty…"
        );
        assert_eq!(
            localized(settings::Locale::English, "Registered project list is unavailable."),
            "Registered project list is unavailable."
        );
        assert_eq!(
            localized(settings::Locale::Czech, "Registered project list is unavailable."),
            "Seznam registrovaných projektů není dostupný."
        );
    }

    #[test]
    fn project_selection_dialog_only_lists_registered_projects() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo/a/Shared".into();
        app.select_registered_project();
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique("registered_project_inventory"),
                vec![
                    json!({"root":"/repo/a/Shared", "project":"Shared"}),
                    json!({"root":"/repo/b/Shared", "project":"Shared"}),
                ],
            );
        });
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(640.0, 480.0),
                    )),
                    events,
                    ..Default::default()
                },
                |_| app.shell_dialogs(&ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(labels.contains(&"Filter registered projects"), "{labels:?}");
        assert!(labels.contains(&"Browse registered projects"), "{labels:?}");
        assert!(
            !tree
            .nodes
            .iter()
            .any(|(_, node)| node.role() == egui::accesskit::Role::ComboBox),
            "Registered mode must show rows, not a dropdown: {labels:?}"
        );
        let alpha = tree.nodes.iter().find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button
                && node.label().is_some_and(|label| {
                    label.contains("Shared · a/Shared")
                        && label.contains("Current")
                        && label.contains("/repo/a/Shared")
                }))
            .then(|| node.bounds())
            .flatten()
        });
        assert!(alpha.is_some(), "Selected exact project row missing: {labels:?}");
        let beta = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label().is_some_and(|label| {
                        label.contains("Shared · b/Shared") && label.contains("/repo/b/Shared")
                    })
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing exact registered target: {labels:?}"));
        let position = egui::pos2(
            ((beta.x0 + beta.x1) / 2.0) as f32,
            ((beta.y0 + beta.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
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
        assert_eq!(app.repo, "/repo/b/Shared");
        assert!(!app.shell.project_open, "Choosing a row must return to the view");
        for label in [
            "Choose a folder",
            "Folder path",
            "Open folder",
            "RECENT PROJECTS",
        ] {
            assert!(
                !labels.contains(&label),
                "Unexpected path-based choice: {label}"
            );
        }
    }

    #[test]
    fn registered_project_keyboard_requires_unique_enter_match_then_supports_tab_and_no_match() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo/original".into();
        app.select_registered_project();
        app.shell.project_query = "Shared".into();
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique("registered_project_inventory"),
                vec![
                    json!({"root":"/repo/a/Shared", "project":"Shared"}),
                    json!({"root":"/repo/b/Shared", "project":"Shared"}),
                ],
            );
        });
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(640.0, 480.0),
                    )),
                    events,
                    ..Default::default()
                },
                |_| app.shell_dialogs(&ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let search_focus = ctx.memory(|memory| memory.focused());
        assert!(search_focus.is_some(), "Opening registered picker focuses search");
        let key = |key, pressed| egui::Event::Key {
            key,
            physical_key: Some(key),
            pressed,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        };
        let _ = frame(&mut app, vec![key(egui::Key::Enter, true)]);
        assert_eq!(app.repo, "/repo/original", "Enter must not choose one of two matches");
        assert!(app.shell.project_open);
        assert_eq!(ctx.memory(|memory| memory.focused()), search_focus);
        let _ = frame(&mut app, vec![key(egui::Key::Enter, false)]);

        let _ = frame(&mut app, vec![key(egui::Key::Tab, true)]);
        let expected_row_focus = app.shell.project_keyboard_focus_id;
        assert!(expected_row_focus.is_some(), "Tab records the exact registered row focus target");
        assert_eq!(
            ctx.memory(|memory| memory.focused()),
            expected_row_focus,
            "Tab should focus the first matching registered row; focused widget ID: {:?}",
            ctx.memory(|memory| memory.focused()),
        );
        let _ = frame(&mut app, vec![key(egui::Key::Tab, false)]);
        assert_eq!(
            ctx.memory(|memory| memory.focused()),
            expected_row_focus,
            "The exact registered row should retain focus through a stable frame",
        );
        let _ = frame(&mut app, vec![key(egui::Key::Enter, true)]);
        assert_eq!(app.repo, "/repo/a/Shared", "Tab then Enter selects focused row target");
        assert!(!app.shell.project_open);
        let _ = frame(&mut app, vec![key(egui::Key::Enter, false)]);

        app.select_registered_project();
        app.shell.project_query = "no such project".into();
        let _ = frame(&mut app, vec![]);
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique("registered_project_inventory"),
                vec![
                    json!({"root":"/repo/a/Shared", "project":"Shared"}),
                    json!({"root":"/repo/b/Shared", "project":"Shared"}),
                ],
            );
        });
        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let labels = tree
            .nodes
            .iter()
            .flat_map(|(_, node)| [node.label(), node.value()])
            .flatten()
            .collect::<Vec<_>>();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value())
                == Some("No registered projects match the filter.")
        }), "Picker should expose no-match state; labels: {labels:?}");
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label().is_some_and(|label| {
                label.contains("/repo/a/Shared") || label.contains("/repo/b/Shared")
            })
        }));
    }

    #[test]
    fn folder_mode_keeps_manual_path_and_dropdown_without_duplicate_project_rows() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo/original".into();
        app.choose_repository();
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique("registered_project_inventory"),
                vec![json!({"root":"/repo/registered", "project":"Registered"})],
            );
        });
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(640.0, 480.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |_| app.shell_dialogs(&ctx));
        let _ = crate::run_ui_frame(&ctx, input(), |_| app.shell_dialogs(&ctx));
        let output = crate::run_ui_frame(&ctx, input(), |_| app.shell_dialogs(&ctx));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::ComboBox
                && (node.label() == Some("Registered project")
                    || node.value() == Some("Registered project"))
        }));
        for label in ["Folder path", "Open folder", "Browse registered projects"] {
            assert!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some(label)),
                "Missing accessible folder-mode control {label}; observed: {:?}",
                tree.nodes
                    .iter()
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                    .collect::<Vec<_>>(),
            );
        }
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label().is_some_and(|label| label.contains("/repo/registered"))
        }));
    }

    #[test]
    fn restored_registered_picker_does_not_take_existing_focus() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo/original".into();
        app.shell.project_open = true;
        app.shell.project_draft = app.repo.clone();
        app.shell.project_folder_mode = false;
        app.shell.project_focus = false;
        app.shell.project_registry_visible = false;
        let restore_focus_id = egui::Id::unique("restored_project_focus");
        let mut restore_text = String::new();
        let mut frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(640.0, 480.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    ui.add(
                        egui::TextEdit::singleline(&mut restore_text).id(restore_focus_id),
                    )
                    .request_focus();
                    app.shell_dialogs(&ctx);
                },
            )
        };
        let _ = frame(&mut app, vec![]);
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique("registered_project_inventory"),
                vec![json!({"root":"/repo/registered", "project":"Registered"})],
            );
        });
        let _ = frame(&mut app, vec![]);
        assert_eq!(ctx.memory(|memory| memory.focused()), Some(restore_focus_id));
    }

    #[test]
    fn project_picker_focuses_the_path_and_enter_preserves_dirty_work_before_switching() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        app.pending = None;
        app.drafts.pending = None;
        app.locale = crate::settings::Locale::English;
        app.repo = "/repo/original".into();
        let (page, view) = view_destination("Tasks").unwrap();
        app.navigate(page, view);
        app.goal = "Keep this unfinished task".into();
        app.shell.remember_repository("/work/one/shared");
        app.shell.remember_repository("/work/two/shared");
        app.choose_repository();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |_| app.shell_dialogs(&ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        for label in [
            "Browse…",
            "Open folder",
            "Open shared · /work/one/shared",
            "Open shared · /work/two/shared",
        ] {
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| {
                    panic!(
                        "Missing {label}; visible: {:?}",
                        tree.nodes
                            .iter()
                            .filter_map(|(_, node)| node.label().map(|label| (
                                label,
                                node.is_expanded(),
                                node.bounds()
                            )))
                            .collect::<Vec<_>>()
                    )
                });
            assert!(
                bounds.x0 >= 0.0 && bounds.y0 >= 0.0 && bounds.x1 <= 1000.0 && bounds.y1 <= 800.0,
                "{label}: {bounds:?}"
            );
        }
        let path = "/work/Žlutý projekt";
        let _ = frame(&mut app, vec![egui::Event::Text(path.into())]);
        assert_eq!(
            app.shell.project_draft, path,
            "Typing must replace the focused current path"
        );
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::Enter,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert!(
            app.drafts.pending.is_some(),
            "Enter must request the normal guarded project transition"
        );
        assert_eq!(app.repo, "/repo/original");
        assert_eq!(app.goal, "Keep this unfinished task");
        assert!(!app.shell.project_open);
        assert!(
            app.operations.is_empty(),
            "Switching dirty work must wait for its existing guard"
        );
    }

    #[test]
    fn project_picker_disables_open_without_a_repository_path() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        app.repo.clear();
        app.choose_repository();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |_| app.shell_dialogs(&ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::Button
                    && node.label() == Some("Open folder")
                    && node.is_disabled()
            }),
            "An empty folder path must keep Open folder disabled"
        );
    }

    #[test]
    fn recent_repositories_are_bounded_unique_and_safe_to_persist() {
        let mut state = State::default();
        for index in 0..12 {
            state.remember_repository(&format!("/repo/{index}"));
        }
        state.remember_repository("/repo/7");
        state.remember_repository("bad\npath");
        assert_eq!(state.recent_repositories.len(), 8);
        assert_eq!(state.recent_repositories[0], "/repo/7");
        assert_eq!(repository_name(r"C:\Users\operator\project\"), "project");
        assert_eq!(repository_name("/home/operator/project/"), "project");
    }

    #[test]
    fn compact_navigation_scrolls_focused_buttons_into_view() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let mut last_rect = egui::Rect::NOTHING;
        let mut clip = egui::Rect::NOTHING;
        for frame in 0..60 {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(180.0, 300.0),
                    )),
                    ..Default::default()
                },
                |ui| compact_navigation_scroll(ui, |ui| {
                    for page in 0..12 {
                        let button = navigation_rail_button(
                            ui, "Section", page, false, true, crate::settings::Locale::English,
                        );
                        if page == 11 {
                            last_rect = button.rect;
                            clip = ui.clip_rect();
                            if frame == 0 {
                                button.request_focus();
                            }
                        }
                    }
                }),
            );
            if frame == 0 {
                assert!(last_rect.bottom() > clip.bottom());
            }
        }
        assert!(last_rect.bottom() <= clip.bottom() + 1.0, "focused section must be visible");
    }

    #[test]
    fn workspace_preferences_round_trip_in_offline_storage() {
        let mut storage = MemoryStorage::default();
        storage.set_string("unrelated", "keep".into());
        storage.set_string(
            STORAGE_KEY,
            json!({"collapsed": true, "recent_repositories": ["/repo/a", "/repo/b"]}).to_string(),
        );

        let state = State::load(Some(&storage));
        assert!(state.collapsed);
        assert_eq!(state.recent_repositories, ["/repo/a", "/repo/b"]);
        state.save(&mut storage);

        let restored = State::load(Some(&storage));
        assert!(restored.collapsed);
        assert_eq!(restored.recent_repositories, ["/repo/a", "/repo/b"]);
        assert_eq!(storage.get_string("unrelated").as_deref(), Some("keep"));
    }
}
