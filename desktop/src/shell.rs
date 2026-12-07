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
    pub results_open: bool,
    pub drafts_open: bool,
    project_draft: String,
    recent_repositories: Vec<String>,
    pub collapsed: bool,
    expanded_navigation: bool,
    pub open_plan_editor: bool,
    pub expanded_actions: bool,
    navigation_query: String,
    navigation_page: usize,
    navigation_view: usize,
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
) {
    let reveal_current = state.navigation_page != page || state.navigation_view != view;
    if reveal_current && !section_views(page, &state.navigation_query, locale).contains(&view) {
        state.navigation_query.clear();
    }
    if state.navigation_page != page {
        state.navigation_query.clear();
        state.navigation_page = page;
    }
    state.navigation_view = view;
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
        if self.can_edit_context()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::COMMAND, egui::Key::L))
        {
            self.browse_projects(ctx);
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
        self.shell.project_draft = self.repo.clone();
        self.shell.project_focus = true;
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
                    if theme::navigation_toggle(ui, compact, self.locale)
                        .on_hover_text(localized(self.locale, "Expand or collapse navigation"))
                        .clicked()
                    {
                        self.shell.collapsed = !compact;
                        self.shell.expanded_navigation = compact;
                    }
                    if ctx.input(|i| i.content_rect().width() >= 920.0) {
                        let (mark, _) =
                            ui.allocate_exact_size(egui::vec2(22.0, 22.0), egui::Sense::hover());
                        theme::icon(ui.painter(), mark, 4, theme::accent(ui));
                        ui.label(theme::title("Local AI Hub", 15.0));
                    }
                    ui.separator();
                    ui.add_enabled_ui(self.can_edit_context(), |ui| {
                        if ui
                            .add_sized(
                                [190.0, 30.0],
                                egui::Button::new(if self.repo.is_empty() {
                                    localized(self.locale, "All projects")
                                } else {
                                    repository_name(&self.repo)
                                })
                                .truncate(),
                            )
                            .on_hover_text(if self.repo.is_empty() {
                                localized(self.locale, "Browse registered projects · Ctrl/Cmd+L")
                            } else {
                                localized(self.locale, "Browse registered projects")
                            })
                            .clicked()
                        {
                            self.browse_projects(ctx);
                        }
                    });
                    for (label, glyph, direction, shortcut) in [
                        ("Back", "‹", history::Direction::Back, "Alt+Left"),
                        ("Forward", "›", history::Direction::Forward, "Alt+Right"),
                    ] {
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
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        ui.menu_button(
                            egui::RichText::new(match self.service {
                                Some(true) => localized(self.locale, "Hub online"),
                                Some(false) => localized(self.locale, "Hub offline"),
                                None => localized(self.locale, "Hub not checked"),
                            })
                            .color(theme::status_color(ui, self.service)),
                            |ui| {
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
                            },
                        );
                        if ui
                            .button(if cfg!(target_os = "macos") {
                                localized(self.locale, "Find a view  Cmd+K")
                            } else {
                                localized(self.locale, "Find a view  Ctrl+K")
                            })
                            .clicked()
                            && self.can_navigate()
                        {
                            self.shell.command_open = true;
                            self.shell.command_query.clear();
                            self.shell.command_focus = true;
                            self.shell.command_index = 0;
                        }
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
                });
            });
    }

    pub(super) fn shell_page_heading(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        sync_navigation_search(&mut self.shell, self.page, self.view, self.locale);
        let short = ctx.input(|i| i.content_rect().height() < 650.0);
        let inline_tools =
            short || ((self.current() == "Overview" || self.is_task_result()) && !self.raw_view);
        let quick = quick_navigation(self.page, short);
        fn quick_label(view: &'static str) -> &'static str {
            match view {
                "Models & search" => "Overview",
                "Knowledge" => "Knowledge",
                "Memory" => "Memory",
                "Client integrations" => "Integrations",
                _ => view_label(view),
            }
        }
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 4.0;
            ui.add_enabled_ui(self.can_navigate(), |ui| {
                ui.horizontal_wrapped(|ui| {
                    for &target in quick {
                        if theme::tab(
                            ui,
                            localized(self.locale, quick_label(target)),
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
                        let active_advanced = !quick.contains(&self.current())
                            && self.view != default_view(self.page);
                        let label = if active_advanced {
                            localized_view_label(self.locale, self.current()).to_owned()
                        } else {
                            localized(self.locale, "More views").into()
                        };
                        ui.menu_button(
                            egui::RichText::new(label).color(if active_advanced {
                                theme::accent(ui)
                            } else {
                                theme::muted(ui)
                            }),
                            |ui| {
                                ui.set_min_width(270.0);
                                let views = PAGES[self.page].1;
                                let query_label =
                                    ui.small(localized(self.locale, "Find in this section"));
                                let query_response = ui
                                    .add(
                                        egui::TextEdit::singleline(
                                            &mut self.shell.navigation_query,
                                        )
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
                                        .small_button(localized(
                                            self.locale,
                                            "Clear section filter",
                                        ))
                                        .clicked()
                                {
                                    self.shell.navigation_query.clear();
                                }
                                let matches = section_views(
                                    self.page,
                                    &self.shell.navigation_query,
                                    self.locale,
                                );
                                if matches.is_empty() {
                                    ui.label(localized(
                                        self.locale,
                                        "No matching views. Try a shorter search.",
                                    ));
                                    return;
                                }
                                egui::ScrollArea::vertical()
                                    .id_salt(("all_section_views", self.page))
                                    .max_height(
                                        (ctx.input(|i| i.content_rect().height()) - 180.0)
                                            .clamp(150.0, 440.0),
                                    )
                                    .show(ui, |ui| {
                                        let mut group = "";
                                        for index in matches {
                                            let view = views[index];
                                            let next_group = view_group(view);
                                            if group != next_group {
                                                if !group.is_empty() {
                                                    ui.add_space(10.0);
                                                }
                                                theme::section(
                                                    ui,
                                                    localized_view_group(self.locale, view),
                                                );
                                                group = next_group;
                                            }
                                            if ui
                                                .selectable_label(
                                                    self.view == index,
                                                    localized_view_label(self.locale, view),
                                                )
                                                .on_hover_text(localized_view_description(
                                                    self.locale,
                                                    view,
                                                ))
                                                .clicked()
                                            {
                                                self.open_destination(ctx, self.page, index);
                                                ui.close();
                                            }
                                        }
                                    });
                            },
                        )
                        .response
                        .on_hover_text(
                            localized(self.locale, "All {} views").replace(
                                "{}",
                                localized_page_label(self.locale, PAGES[self.page].0),
                            ),
                        );
                    }
                    if self.current() == "Trace index"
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
                        ui.separator();
                        if self.workspace_mode_in_heading() {
                            self.shell_workspace_mode(ui, ctx);
                        }
                        if ui
                            .add_enabled(
                                self.can_edit_context(),
                                egui::Button::new(localized(self.locale, "Refresh")).frame(false),
                            )
                            .on_hover_text(localized(self.locale, "Reload data for this view · F5"))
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
        ui.add_space(if short { 4.0 } else { 14.0 });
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
                ui.add_enabled_ui(self.can_edit_context(), |ui| {
                    if theme::quiet_button(ui, localized(self.locale, "Refresh"))
                        .on_hover_text(localized(self.locale, "Refresh this view · F5"))
                        .clicked()
                    {
                        self.refresh(ctx);
                    }
                });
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
            let viewport = ctx.input(|input| input.content_rect());
            let width = (viewport.width() - 72.0).clamp(280.0, 620.0);
            egui::Window::new(localized(self.locale, "Choose a project"))
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, egui::Vec2::ZERO)
                .default_width(width)
                .max_width(width)
                .show(ctx, |ui| {
                    ui.label(localized(
                        self.locale,
                        "Open a local Git repository or pick a recent project.",
                    ));
                    let label = ui.label(localized(self.locale, "Repository path"));
                    ui.horizontal(|ui| {
                        let input_width = (ui.available_width() - 106.0).max(120.0);
                        let mut edit = egui::TextEdit::singleline(&mut self.shell.project_draft)
                            .hint_text(localized(self.locale, "Paste a folder path"))
                            .desired_width(input_width)
                            .show(ui);
                        let response = edit.response.response.labelled_by(label.id);
                        if self.shell.project_focus {
                            response.request_focus();
                            edit.state.cursor.set_char_range(Some(
                                egui::text::CCursorRange::select_all_str(&self.shell.project_draft),
                            ));
                            edit.state.store(ctx, response.id);
                            self.shell.project_focus = false;
                        }
                        if response.lost_focus()
                            && ui.input(|input| input.key_pressed(egui::Key::Enter))
                            && !self.shell.project_draft.trim().is_empty()
                        {
                            selected = Some(self.shell.project_draft.trim().to_owned());
                        }
                        if ui.button(localized(self.locale, "Browse…")).clicked() {
                            if let Some(path) = rfd::FileDialog::new()
                                .set_title(localized(self.locale, "Select repository"))
                                .pick_folder()
                            {
                                self.shell.project_draft = path.to_string_lossy().into_owned();
                            }
                        }
                    });
                    ui.horizontal(|ui| {
                        if ui
                            .add_enabled_ui(!self.shell.project_draft.trim().is_empty(), |ui| {
                                theme::primary_button(ui, localized(self.locale, "Open project"))
                            })
                            .inner
                            .clicked()
                        {
                            selected = Some(self.shell.project_draft.trim().to_owned());
                        }
                        if theme::quiet_button(ui, localized(self.locale, "Browse projects"))
                            .clicked()
                        {
                            selected = Some(String::new());
                        }
                    });
                    if !self.shell.recent_repositories.is_empty() {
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
            if let Some(root) = selected {
                self.select_repository(ctx, root);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
        sync_navigation_search(&mut state, page, optimization, locale);
        assert!(state.navigation_query.is_empty());

        state.navigation_query = "adaptive optimization".into();
        let (projects_page, projects_view) = view_destination("Projects").unwrap();
        sync_navigation_search(&mut state, projects_page, projects_view, locale);
        assert!(state.navigation_query.is_empty());
        assert_eq!(state.navigation_page, projects_page);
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
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label() == Some("Find in this section")
                || (node.role() == egui::Role::Button
                    && node.label() == Some("Adaptive optimization")
                    && node.bounds().is_some_and(|bounds| bounds.x1 <= 228.0))
        }));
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
            assert!(
                destinations.iter().all(|name| {
                    let label = view_label(name);
                    tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::Role::Button && node.label() == Some(label)
                    })
                }),
                "More menu omits a destination in {}",
                PAGES[page].0
            );
            assert!(app.pending.is_none());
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
    fn project_switcher_opens_registered_projects_instead_of_recent_paths() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/work/registered-project".into();
        (app.page, app.view) = view_destination("Tasks").unwrap();
        let input = |events| egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 100.0),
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
                node.role() == egui::Role::Button && node.label() == Some("registered-project")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("project switcher is accessible");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(position),
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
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
        assert_eq!(app.current(), "Projects");
        assert!(!app.shell.project_open);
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
        assert!(
            app.operations.is_empty(),
            "Changing navigation must not dispatch a Hub operation"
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
            let output = frame(&mut app, vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            for name in PAGES[page].1 {
                let label = view_label(name);
                assert!(
                    tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    }),
                    "{} compact menu hides {label}",
                    PAGES[page].0
                );
            }
            assert!(
                app.operations.is_empty(),
                "Opening More views must not dispatch a Hub operation"
            );
            let (target, target_bounds) = PAGES[page]
                .1
                .iter()
                .copied()
                .filter(|name| *name != current)
                .find_map(|name| {
                    let label = view_label(name);
                    tree.nodes
                        .iter()
                        .find_map(|(_, node)| {
                            (node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(label))
                            .then(|| node.bounds())
                            .flatten()
                            .filter(|bounds| {
                                bounds.x0 >= 0.0
                                    && bounds.y0 >= target_menu_anchor.y1
                                    && bounds.x1 <= 800.0
                                    && bounds.y1 <= 500.0
                            })
                        })
                        .map(|bounds| (name, bounds))
                })
                .expect("Every large section has another visible destination");
            let target_label = view_label(target);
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
    fn project_picker_focuses_the_path_and_enter_preserves_dirty_work_before_switching() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.auto_probe = false;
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
        for label in [
            "Browse…",
            "Open project",
            "Open shared · /work/one/shared",
            "Open shared · /work/two/shared",
        ] {
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                bounds.x0 >= 0.0 && bounds.y0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 500.0,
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
        app.repo.clear();
        app.choose_repository();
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
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::Button
                    && node.label() == Some("Open project")
                    && node.is_disabled()
            }),
            "An empty project path must keep Open project disabled"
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
}
