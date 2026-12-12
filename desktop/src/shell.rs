//! Workspace navigation and chrome, independent of the transport protocol.
#[path = "i18n/shell.rs"]
mod translations;

use super::*;

fn localized(locale: crate::settings::Locale, english: &'static str) -> &'static str {
    translations::text(locale, english)
}

const STORAGE_KEY: &str = "desktop_workspace_preferences_v1";

#[derive(Default)]
pub(super) struct State {
    pub command_open: bool,
    pub command_query: String,
    command_index: usize,
    command_focus: bool,
    pub project_open: bool,
    project_focus: bool,
    project_registry_visible: bool,
    project_folder_mode: bool,
    pub telemetry_focus_view: Option<u64>,
    pub results_open: bool,
    pub drafts_open: bool,
    project_draft: String,
    project_query: String,
    recent_repositories: Vec<String>,
    pub collapsed: bool,
    expanded_navigation: bool,
    pub open_plan_editor: bool,
    pub expanded_actions: bool,
    navigation_query: String,
    navigation_page: usize,
    navigation_view: usize,
    navigation_reveal_pending: bool,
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
    let query = query.trim().to_lowercase();
    projects
        .iter()
        .filter(|(_, name)| query.is_empty() || name.to_lowercase().contains(&query))
        .collect()
}

fn section_views(page: usize, query: &str, locale: crate::settings::Locale) -> Vec<usize> {
    let matches = search_views_for_locale(query, locale);
    ordered_view_indices(page)
        .into_iter()
        .filter(|view| query.trim().is_empty() || matches.contains(&(page, *view)))
        .collect()
}

fn quick_navigation(page: usize, short: bool) -> &'static [&'static str] {
    match page {
        0 => &["Activity", "Agent event stream"],
        1 => &["Search workspaces", "Project config"],
        2 if short => &["Tasks", "Run history", "Plan board"],
        2 => &["Tasks", "Run history", "Plan board", "Requests"],
        3 => &["Memory"],
        4 => &["Models & search", "Model inventory", "Hardware"],
        5 => &["Runtime health", "Service health", "Recent errors"],
        6 => &["Client integrations", "Updates"],
        _ => &[],
    }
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
            && !self.shell.project_open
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
        if (self.shell.command_open || self.shell.project_open || self.shell.drafts_open)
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
        self.shell.project_folder_mode = folder_mode;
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
            if root.is_empty() {
                let (page, view) = view_destination("Projects").unwrap();
                self.open_destination(ctx, page, view);
            }
            return;
        }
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
    ) {
        self.reset_scope();
        self.trace_kind.clear();
        self.trace_state.clear();
        self.trace_action.clear();
        self.trace_query.clear();
        self.trace_sort = "newest".into();
        self.trace_min_ms = 0;
        self.repo = root;
        self.shell.remember_repository(&self.repo);
        self.shell.project_open = false;
        if let Some(target) = destination.or_else(|| self.repo.is_empty().then_some("Overview")) {
            let (page, view) = view_destination(target).unwrap();
            self.page = page;
            self.view = view;
        }
        self.refresh(ctx);
    }

    pub(super) fn open_destination(&mut self, ctx: &egui::Context, page: usize, view: usize) {
        if !self.can_navigate() {
            return;
        }
        if !self.navigate(page, view) {
            return;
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

    fn navigation_is_compact(&self, ctx: &egui::Context) -> bool {
        self.shell.collapsed
            || (!self.shell.expanded_navigation && ctx.input(|i| i.content_rect().width() < 960.0))
    }

    pub(super) fn shell_toolbar(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        egui::Panel::top("toolbar")
            .frame(
                egui::Frame::new()
                    .fill(ui.visuals().window_fill)
                    .inner_margin(egui::Margin::symmetric(16, 10)),
            )
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    let compact = self.navigation_is_compact(ctx);
                    let toolbar_width = ui.available_width();
                    let narrow = toolbar_width < 560.0;
                    if theme::navigation_toggle(ui, compact, self.locale)
                        .on_hover_text(localized(self.locale, "Expand or collapse navigation"))
                        .clicked()
                    {
                        self.shell.collapsed = !compact;
                        self.shell.expanded_navigation = compact;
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
                        190.0
                    };
                    let project_switcher = ui
                        .add_enabled_ui(project_switcher_enabled, |ui| {
                            ui.add_sized(
                                egui::vec2(project_width, 30.0),
                                egui::Button::new(if self.repo.is_empty() {
                                    localized(self.locale, "Select project…")
                                } else {
                                    repository_name(&self.repo)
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
                        self.shell.command_open = true;
                        self.shell.command_query.clear();
                        self.shell.command_focus = true;
                        self.shell.command_index = 0;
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
                                            localized(self.locale, "Check service").into(),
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
                    });
                });
            });
    }

    pub(super) fn shell_navigation(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let compact = self.navigation_is_compact(ctx);
        let width = if compact { 76.0 } else { 228.0 };
        egui::Panel::left("navigation")
            .resizable(false)
            .exact_size(width)
            .frame(
                egui::Frame::new()
                    .fill(ui.visuals().window_fill)
                    .inner_margin(10),
            )
            .show(ui, |ui| {
                ui.add_enabled_ui(self.can_navigate(), |ui| {
                    ui.add_space(6.0);
                    egui::ScrollArea::vertical()
                        .id_salt("primary_navigation")
                        .max_height(if compact {
                            ui.available_height()
                        } else {
                            306.0
                        })
                        .auto_shrink([false, true])
                        .show(ui, |ui| {
                            ui.spacing_mut().item_spacing.y = 4.0;
                            for (page, (name, _)) in PAGES.iter().enumerate() {
                                let label = localized_page_label(self.locale, name);
                                if theme::nav_button(ui, label, page, self.page == page, compact)
                                    .on_hover_text(label)
                                    .clicked()
                                    && (self.page != page || self.view != default_view(page))
                                {
                                    self.open_destination(ctx, page, default_view(page));
                                }
                            }
                        });
                    if !compact {
                        ui.separator();
                        self.shell_section_views(ui, ctx, false);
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
        let query_label = ui.small(localized(self.locale, "Find in this section"));
        let query_response = ui
            .add(
                egui::TextEdit::singleline(&mut self.shell.navigation_query)
                    .hint_text(localized(self.locale, "Name or purpose…"))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(query_label.id);
        query_response.widget_info(|| {
            egui::WidgetInfo::labeled(
                egui::Role::TextInput,
                ui.is_enabled(),
                localized(self.locale, "Find in this section"),
            )
        });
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
        egui::ScrollArea::vertical()
            .id_salt(("all_section_views", self.page))
            .max_height(ui.available_height().clamp(150.0, 440.0))
            .show(ui, |ui| {
                let filter_active = !self.shell.navigation_query.trim().is_empty();
                let active_group = view_group(self.current());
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
                    egui::CollapsingHeader::new(format!(
                        "{} ({})",
                        localized_view_group(self.locale, first),
                        group_matches.len(),
                    ))
                    .id_salt(("section_views_group", self.page, group))
                    .default_open(group == active_group || filter_active)
                    .open(
                        (filter_active || (reveal_active_group && group == active_group))
                            .then_some(true),
                    )
                    .show(ui, |ui| {
                        for &index in group_matches {
                            let view = views[index];
                            if ui
                                .selectable_label(
                                    self.view == index,
                                    localized_view_label(self.locale, view),
                                )
                                .on_hover_text(localized_view_description(self.locale, view))
                                .clicked()
                            {
                                self.open_destination(ctx, self.page, index);
                                if close_on_select {
                                    ui.close();
                                }
                            }
                        }
                    });
                    start = end;
                }
            });
        if active_group_was_rendered {
            self.shell.navigation_reveal_pending = false;
        }
    }

    pub(super) fn shell_page_heading(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let compact = self.navigation_is_compact(ctx);
        let window = ctx.input(|i| i.content_rect().size());
        let short = window.y < 650.0;
        let narrow_heading = window.x < 540.0 && !short;
        let inline_tools = short
            || narrow_heading
            || ((self.current() == "Overview" || self.is_task_result()) && !self.raw_view);
        let selected_trace = self.has_selected_trace();
        let show_shell_refresh = !selected_trace || self.raw_view || self.shell.expanded_actions;
        let quick = if narrow_heading {
            &[]
        } else {
            quick_navigation(self.page, short)
        };
        fn quick_label(locale: crate::settings::Locale, view: &'static str) -> &'static str {
            match view {
                "Models & search" => navigation::localized_page_label(locale, "Overview"),
                "Knowledge" => navigation::localized_page_label(locale, "Knowledge"),
                "Memory" => navigation::localized_page_label(locale, "Memory"),
                "Client integrations" => navigation::localized_page_label(locale, "Integrations"),
                _ => navigation::localized_view_label(locale, view),
            }
        }
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 4.0;
            ui.add_enabled_ui(self.can_navigate(), |ui| {
                ui.horizontal_wrapped(|ui| {
                    if compact || narrow_heading {
                        for &target in quick {
                            if theme::tab(
                                ui,
                                quick_label(self.locale, target),
                                self.current() == target,
                            )
                            .clicked()
                            {
                                let (page, view) =
                                    view_destination(target).expect("Known navigation view");
                                self.open_destination(ctx, page, view);
                            }
                        }
                        if PAGES[self.page].1.len() > quick.len() {
                            let active_advanced = narrow_heading
                                || (!quick.contains(&self.current())
                                    && self.view != default_view(self.page));
                            let label = if active_advanced {
                                localized_view_label(self.locale, self.current()).to_owned()
                            } else {
                                localized(self.locale, "More views").into()
                            };
                            ui.push_id(("section_views_menu", self.page), |ui| {
                                egui::containers::menu::MenuButton::new(
                                    egui::RichText::new(label).color(if active_advanced {
                                        theme::accent(ui)
                                    } else {
                                        theme::muted(ui)
                                    }),
                                )
                                .config(
                                    egui::containers::menu::MenuConfig::new().close_behavior(
                                        egui::PopupCloseBehavior::CloseOnClickOutside,
                                    ),
                                )
                                .ui(ui, |ui| {
                                    ui.set_min_width(270.0);
                                    self.shell_section_views(ui, ctx, true);
                                })
                                .0
                                .on_hover_text(
                                    localized(self.locale, "All {} views").replace(
                                        "{}",
                                        localized_page_label(self.locale, PAGES[self.page].0),
                                    ),
                                );
                            });
                        }
                    }
                    if self.current() == "Trace index"
                        && !selected_trace
                        && theme::quiet_button(
                            ui,
                            localized_view_label(self.locale, "Vision review"),
                        )
                        .clicked()
                    {
                        let (page, view) =
                            view_destination("Vision review").expect("Known navigation view");
                        self.open_destination(ctx, page, view);
                    }
                    if inline_tools {
                        if !narrow_heading {
                            ui.separator();
                        }
                        if self.workspace_mode_in_heading() {
                            self.shell_workspace_mode(ui, ctx);
                        }
                        if show_shell_refresh
                            && ui
                                .add_enabled(
                                    self.can_edit_context(),
                                    egui::Button::new(localized(self.locale, "Refresh"))
                                        .frame(false),
                                )
                                .on_hover_text(localized(
                                    self.locale,
                                    "Reload data for this view · F5",
                                ))
                                .clicked()
                        {
                            self.refresh(ctx);
                        }
                        if self.is_task_result() {
                            ui.checkbox(
                                &mut self.raw_view,
                                localized(self.locale, "Technical data"),
                            );
                        } else {
                            ui.menu_button(localized(self.locale, "View options"), |ui| {
                                self.shell_view_options(ui)
                            });
                        }
                    }
                });
            });
        });
        if !selected_trace || compact || inline_tools {
            ui.add_space(if short || narrow_heading { 4.0 } else { 14.0 });
        }
        if inline_tools {
            return;
        }
        ui.horizontal(|ui| {
            let tools_width = if self.workspace_mode_in_heading() {
                300.0
            } else if self.is_task_result() {
                210.0
            } else {
                180.0
            };
            let title_width = (ui.available_width() - tools_width).max(100.0);
            ui.allocate_ui_with_layout(
                egui::vec2(title_width, 0.0),
                egui::Layout::top_down(egui::Align::Min),
                |ui| {
                    ui.set_width(title_width);
                    ui.add(
                        egui::Label::new(theme::title(
                            localized_view_label(self.locale, self.current()),
                            28.0,
                        ))
                        .truncate(),
                    )
                    .on_hover_text(localized_view_label(self.locale, self.current()));
                },
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if self.is_task_result() {
                    ui.checkbox(&mut self.raw_view, localized(self.locale, "Technical data"))
                        .on_hover_text(localized(
                            self.locale,
                            "Inspect the bounded response fields",
                        ));
                } else {
                    ui.menu_button(localized(self.locale, "View options"), |ui| {
                        self.shell_view_options(ui)
                    });
                }
                if show_shell_refresh {
                    ui.add_enabled_ui(self.can_edit_context(), |ui| {
                        if theme::quiet_button(ui, localized(self.locale, "Refresh"))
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
        ui.label(
            egui::RichText::new(localized_view_description(self.locale, self.current()))
                .size(12.5)
                .color(theme::muted(ui)),
        );
        ui.add_space(16.0);
    }

    pub(super) fn workspace_mode_in_heading(&self) -> bool {
        !self.shell.expanded_actions
            && matches!(self.current(), "Projects" | "Project config" | "Knowledge")
    }

    fn shell_workspace_mode(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let key = egui::Id::unique(("workspace_panel", self.scope_id, self.current()));
        let workspace = ctx
            .data_mut(|data| data.get_temp::<bool>(key))
            .unwrap_or(true)
            && !self.raw_view;
        let result_ready = self.snapshot.is_some()
            && self.snapshot_view != self.current()
            && self.snapshot_view != "Operator catalog";
        let label = if !workspace {
            localized(self.locale, "Workspace")
        } else if result_ready {
            localized(self.locale, "View result")
        } else {
            localized(self.locale, "Results")
        };
        if theme::quiet_button(ui, label)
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
            .clicked()
        {
            if !workspace {
                self.raw_view = false;
            }
            ctx.data_mut(|data| data.insert_temp(key, !workspace));
        }
    }

    fn shell_view_options(&mut self, ui: &mut egui::Ui) {
        ui.checkbox(&mut self.raw_view, localized(self.locale, "Technical data"))
            .on_hover_text(localized(
                self.locale,
                "Inspect the bounded response fields",
            ));
        if self.current() == "Tasks" && !self.shell.expanded_actions {
            ui.separator();
            if ui
                .button(localized(self.locale, "Expand workspace"))
                .on_hover_text(localized(
                    self.locale,
                    "Open all task controls. Your result and edits are kept.",
                ))
                .clicked()
            {
                self.shell.expanded_actions = true;
                ui.close();
            }
        }
    }

    pub(super) fn shell_dialogs(&mut self, ctx: &egui::Context) {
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
                    let label = ui.label(localized(self.locale, "Where do you want to go?"));
                    let input = ui
                        .add(
                            egui::TextEdit::singleline(&mut self.shell.command_query)
                                .hint_text(localized(self.locale, "Search by view name or action…"))
                                .desired_width(f32::INFINITY),
                        )
                        .labelled_by(label.id);
                    if self.shell.command_focus {
                        input.request_focus();
                        self.shell.command_focus = false;
                    }
                    if input.changed() {
                        self.shell.command_index = 0;
                    }
                    let matches = search_views_for_locale(&self.shell.command_query, self.locale);
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowDown))
                    {
                        self.shell.command_index =
                            (self.shell.command_index + 1).min(matches.len().saturating_sub(1));
                    }
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowUp)) {
                        self.shell.command_index = self.shell.command_index.saturating_sub(1);
                    }
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Enter)) {
                        selected = matches.get(self.shell.command_index).copied();
                    }
                    ui.small(localized(
                        self.locale,
                        "↑ ↓ Select · Enter Open · Esc Close",
                    ));
                    egui::ScrollArea::vertical()
                        .max_height(350.0)
                        .show(ui, |ui| {
                            for (index, &(page, view)) in matches.iter().enumerate() {
                                let label = format!(
                                    "{}  /  {}",
                                    localized_page_label(self.locale, PAGES[page].0),
                                    localized_view_label(self.locale, PAGES[page].1[view])
                                );
                                let row = ui
                                    .add_sized(
                                        [ui.available_width(), 32.0],
                                        egui::Button::new(label)
                                            .selected(index == self.shell.command_index)
                                            .frame(false),
                                    )
                                    .on_hover_text(localized_view_description(
                                        self.locale,
                                        PAGES[page].1[view],
                                    ));
                                if row.clicked() {
                                    selected = Some((page, view));
                                }
                                if index == self.shell.command_index
                                    && ctx.input(|i| {
                                        i.key_pressed(egui::Key::ArrowUp)
                                            || i.key_pressed(egui::Key::ArrowDown)
                                    })
                                {
                                    row.scroll_to_me(Some(egui::Align::Center));
                                }
                            }
                            if matches.is_empty() {
                                ui.label(localized(
                                    self.locale,
                                    "No matching views. Try a shorter search.",
                                ));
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
            let registered_projects = current_projects
                .or(cached_projects)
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
                    if using_cached_projects {
                        ui.small(localized(self.locale, "Showing the last loaded project list. Refresh Projects for current data."));
                    }
                    let mut matching_projects = Vec::new();
                    if !registered_projects.is_empty() {
                        let label = ui.label(localized(self.locale, "Filter registered projects"));
                        let search = ui.add(
                            egui::TextEdit::singleline(&mut self.shell.project_query)
                                .id(egui::Id::unique("registered_project_filter"))
                                .hint_text(localized(self.locale, "Project name…"))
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
                            }
                        }
                    }
                    ui.horizontal_wrapped(|ui| {
                        if registered_projects.is_empty() {
                            ui.small(localized(
                                self.locale,
                                if inventory_loaded {
                                    "No registered projects are available in this view."
                                } else if self.service == Some(false) {
                                    "Connect to the Hub to load registered projects."
                                } else {
                                    "Registered projects are not loaded yet."
                                },
                            ));
                        } else if matching_projects.is_empty() {
                            ui.small(localized(self.locale, "No registered projects match the filter."));
                        } else {
                            let selected_name = registered_projects.iter()
                                .find(|(root, _)| root == &self.repo)
                                .map(|(root, name)| registered_project_label(root, name, &registered_projects))
                                .unwrap_or_else(|| localized(self.locale, "Select a registered project…").to_owned());
                            let dropdown_width = width.min(420.0) - 24.0;
                            egui::ComboBox::from_label(localized(self.locale, "Registered project"))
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
                        }
                        if theme::primary_button(
                            ui,
                            localized(self.locale, "Browse registered projects"),
                        )
                        .clicked()
                        {
                            browse_registered_projects = true;
                        }
                        if !self.repo.is_empty()
                            && theme::quiet_button(ui, localized(self.locale, "All projects"))
                                .clicked()
                        {
                            selected = Some(String::new());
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
            let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
    fn more_views_opens_a_searchable_advanced_destination_list() {
        for (page, (_, destinations)) in PAGES.iter().enumerate() {
            let quick_count = match page {
                0 | 1 => 2,
                2 => 4,
                3 => 1,
                4..=5 => 3,
                6 => 2,
                _ => 0,
            };
            if destinations.len() <= quick_count {
                continue;
            }
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::new();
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
                        && node.label() == Some("More views")
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("More views menu is missing for {}", PAGES[page].0));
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
            let tree = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::TextInput && node.label() == Some("Find in this section")
            }));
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
    fn compact_quick_navigation_exposes_english_and_czech_labels() {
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
            let mut app = Desktop::new();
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
                            egui::vec2(390.0, 600.0),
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
                    tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(*label)
                    }),
                    "Missing quick navigation button label: {label}"
                );
            }
        }
    }

    #[test]
    fn quick_navigation_does_not_repeat_the_primary_destination() {
        for (page, (section, _)) in PAGES.iter().enumerate() {
            for short in [false, true] {
                assert!(
                    !quick_navigation(page, short).contains(section),
                    "page {page} repeats its primary destination"
                );
            }
        }
    }

    #[test]
    fn more_views_filter_and_clear_buttons_update_the_menu_results() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::new();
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
                node.role() == egui::accesskit::Role::Button && node.label() == Some("More views")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("More views menu anchor");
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
            node.role() == egui::accesskit::Role::Button && node.label() == Some("Hardware")
        }));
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
        assert!(section_views(models, "vektory reranker", locale).contains(&embeddings));
    }

    #[test]
    fn browsing_projects_from_unscoped_home_opens_the_project_library() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.repo.clear();
        app.choose_repository();
        app.select_repository(&ctx, String::new());
        assert_eq!(app.current(), "Projects");
        assert!(!app.shell.project_open);
    }

    #[test]
    fn returning_to_all_projects_restores_aggregate_home_and_clears_project_filters() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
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
        assert_eq!(app.current(), "Overview");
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
        let mut app = Desktop::new();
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
            let mut app = Desktop::new();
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
            let mut app = Desktop::new();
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
            let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
    fn command_search_opens_a_project_view_with_enter() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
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
    fn compact_navigation_keeps_all_sections_visible_and_can_be_expanded() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::new();
        app.auto_probe = false;
        let input = |events| egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 500.0),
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
                rect.y0 >= 0.0 && rect.y1 <= 470.0 && rect.x1 <= 800.0,
                "Unreachable compact section {label}: {rect:?}"
            );
        }
        let toggle = tree
            .nodes
            .iter()
            .map(|(_, node)| node)
            .find(|node| node.label() == Some("Expand navigation"))
            .expect("Accessible navigation toggle")
            .bounds()
            .unwrap();
        let position = egui::pos2(
            ((toggle.x0 + toggle.x1) / 2.0) as f32,
            ((toggle.y0 + toggle.y1) / 2.0) as f32,
        );
        let _ = crate::run_ui_frame(
            &ctx,
            input(vec![
                egui::Event::PointerMoved(position),
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ]),
            |ui| app.render_ui(ui),
        );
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
        let output = crate::run_ui_frame(&ctx, input(vec![]), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.label() == Some("Collapse navigation")));
        let home = tree
            .nodes
            .iter()
            .map(|(_, node)| node)
            .find(|node| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some("Home section")
            })
            .unwrap()
            .bounds()
            .unwrap();
        assert!(
            home.x1 - home.x0 >= 170.0,
            "A narrow window must honor explicit expansion: {home:?}"
        );
        let search = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::TextInput
                    && node.label() == Some("Find in this section"))
                .then(|| node.bounds())
                .flatten()
            })
            .expect("Expanded sidebar search");
        assert!(
            search.y1 <= 470.0,
            "Search must be visible in a short window: {search:?}"
        );
        assert!(
            app.operations.is_empty(),
            "Changing navigation must not dispatch a Hub operation"
        );
    }

    #[test]
    fn expanded_sidebar_exposes_grouped_views_without_heading_menu() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::new();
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
    fn collapsed_active_group_reopens_after_destination_change_and_remains_collapsible() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut app = Desktop::new();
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
    fn compact_more_views_menu_exposes_every_destination_in_each_large_section() {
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
            let mut app = Desktop::new();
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
                        && node.label() == Some("More views")
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("More views menu is missing for {}", PAGES[page].0));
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
                "Opening More views must not dispatch a Hub operation"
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
            let mut app = Desktop::new();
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
    fn registered_project_filter_matches_names_not_root_paths() {
        let projects = vec![("C:\\work\\alpha".to_owned(), "Alpha".to_owned())];

        assert_eq!(matching_registered_projects(&projects, " alp ").len(), 1);
        assert!(matching_registered_projects(&projects, "work").is_empty());
    }

    #[test]
    fn project_selection_dialog_only_lists_registered_projects() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo.clear();
        app.select_registered_project();
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique("registered_project_inventory"),
                vec![json!({"root":"/repo/alpha", "project":"Alpha"})],
            );
        });
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                },
                |_| app.shell_dialogs(&ctx),
            )
        };
        let _ = frame(&mut app);
        let output = frame(&mut app);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(labels.contains(&"Registered project"), "{labels:?}");
        assert!(labels.contains(&"Browse registered projects"), "{labels:?}");
        let project_picker = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::ComboBox
                    && node.value() == Some("Select a registered project…")
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing registered-project chooser: {labels:?}"));
        let position = egui::pos2(
            ((project_picker.x0 + project_picker.x1) / 2.0) as f32,
            ((project_picker.y0 + project_picker.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events: vec![egui::Event::PointerButton {
                        pos: position,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    }],
                    ..Default::default()
                },
                |_| app.shell_dialogs(&ctx),
            );
        }
        let output = frame(&mut app);
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label().or_else(|| node.value()).is_some_and(|label| {
                        label.starts_with("Alpha") && label.contains("/repo/alpha")
                    })
            }),
            "The chooser must expose a registered project name and path to assistive technology"
        );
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
    fn project_picker_focuses_the_path_and_enter_preserves_dirty_work_before_switching() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
