//! Workspace navigation and chrome, independent of the transport protocol.
use super::*;

const STORAGE_KEY: &str = "desktop_workspace_preferences_v1";

#[derive(Default)]
pub(super) struct State {
    pub command_open: bool,
    pub command_query: String,
    command_index: usize,
    command_focus: bool,
    pub project_open: bool,
    pub results_open: bool,
    pub drafts_open: bool,
    project_draft: String,
    recent_repositories: Vec<String>,
    pub collapsed: bool,
    expanded_navigation: bool,
    pub open_plan_editor: bool,
    pub expanded_actions: bool,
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
            self.choose_repository();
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
        self.shell.project_open = true;
    }

    fn select_repository(&mut self, ctx: &egui::Context, root: String) {
        if !self.can_edit_context() {
            return;
        }
        if root == self.repo {
            self.shell.project_open = false;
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
        self.repo = root;
        self.shell.remember_repository(&self.repo);
        self.shell.project_open = false;
        if let Some(target) = destination.or_else(|| self.repo.is_empty().then_some("Projects")) {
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
        if self.snapshot.is_none() && (!needs_repository(self.current()) || !self.repo.is_empty()) {
            self.refresh(ctx);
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
                    if theme::navigation_toggle(ui, compact)
                        .on_hover_text("Expand or collapse navigation")
                        .clicked()
                    {
                        self.shell.collapsed = !compact;
                        self.shell.expanded_navigation = compact;
                    }
                    let (mark, _) =
                        ui.allocate_exact_size(egui::vec2(22.0, 22.0), egui::Sense::hover());
                    theme::icon(ui.painter(), mark, 4, theme::accent(ui));
                    if ctx.input(|i| i.content_rect().width() >= 920.0) {
                        ui.label(theme::title("Local AI Hub", 15.0));
                    }
                    ui.separator();
                    ui.add_enabled_ui(self.can_edit_context(), |ui| {
                        if ui
                            .add_sized(
                                [190.0, 30.0],
                                egui::Button::new(if self.repo.is_empty() {
                                    "Choose a project"
                                } else {
                                    repository_name(&self.repo)
                                })
                                .truncate(),
                            )
                            .on_hover_text(if self.repo.is_empty() {
                                "Choose a repository · Ctrl/Cmd+L"
                            } else {
                                &self.repo
                            })
                            .clicked()
                        {
                            self.choose_repository();
                        }
                    });
                    for (label, glyph, direction, shortcut) in [
                        ("Back", "‹", history::Direction::Back, "Alt+Left"),
                        ("Forward", "›", history::Direction::Forward, "Alt+Right"),
                    ] {
                        let target = self.history.target(direction);
                        let hint = target.map_or_else(
                            || format!("No {label} history in this project"),
                            |(page, view)| {
                                format!(
                                    "{label} to {} · {shortcut}",
                                    view_label(PAGES[page].1[view])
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
                            egui::WidgetInfo::labeled(egui::Role::Button, enabled, label)
                        });
                        if response.clicked() {
                            self.open_history(ctx, direction);
                        }
                    }
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        ui.menu_button(
                            egui::RichText::new(match self.service {
                                Some(true) => "Hub online",
                                Some(false) => "Hub offline",
                                None => "Hub not checked",
                            })
                            .color(theme::status_color(ui, self.service)),
                            |ui| {
                                ui.strong("Hub service");
                                ui.small(format!("Activity mode: {}", self.mode));
                                ui.separator();
                                ui.add_enabled_ui(self.can_navigate(), |ui| {
                                    for (label, action) in [
                                        ("Start Hub", "start"),
                                        ("Stop Hub", "stop"),
                                        ("Restart Hub", "restart"),
                                    ] {
                                        if ui.button(label).clicked() {
                                            self.lifecycle(ctx, action);
                                            ui.close();
                                        }
                                    }
                                    if ui.button("Check connection").clicked() {
                                        self.submit(
                                            ctx,
                                            "Check service".into(),
                                            request("probe", json!({})),
                                        );
                                        ui.close();
                                    }
                                    ui.separator();
                                    if ui.button("Activity mode…").clicked() {
                                        let (page, view) =
                                            view_destination("Settings — activity mode").unwrap();
                                        self.open_destination(ctx, page, view);
                                        ui.close();
                                    }
                                    if ui.button("Hub installation…").clicked() {
                                        self.installation_open = true;
                                        ui.close();
                                    }
                                });
                                ui.separator();
                                ui.checkbox(&mut self.auto_probe, "Check health while focused");
                            },
                        );
                        if ui
                            .button(if cfg!(target_os = "macos") {
                                "Search  Cmd+K"
                            } else {
                                "Search  Ctrl+K"
                            })
                            .clicked()
                            && self.can_navigate()
                        {
                            self.shell.command_open = true;
                            self.shell.command_query.clear();
                            self.shell.command_focus = true;
                        }
                    });
                });
            });
    }

    pub(super) fn shell_navigation(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let compact = self.navigation_is_compact(ctx);
        let width = if compact { 76.0 } else { 204.0 };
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
                    if !compact {
                        ui.add_space(10.0);
                        ui.horizontal(|ui| {
                            ui.add_space(10.0);
                            theme::section(ui, "WORKSPACE");
                        });
                        ui.add_space(10.0);
                    }
                    egui::ScrollArea::vertical()
                        .id_salt("primary_navigation")
                        .auto_shrink([false, false])
                        .show(ui, |ui| {
                            ui.spacing_mut().item_spacing.y = 4.0;
                            for (page, (name, _)) in PAGES.iter().enumerate() {
                                if theme::nav_button(ui, name, page, self.page == page, compact)
                                    .on_hover_text(*name)
                                    .clicked()
                                    && self.page != page
                                {
                                    self.open_destination(ctx, page, default_view(page));
                                }
                            }
                            if !compact {
                                ui.add_space(24.0);
                                ui.separator();
                                ui.add_space(12.0);
                                if theme::quiet_button(ui, "Find a view…").clicked() {
                                    self.shell.command_open = true;
                                    self.shell.command_query.clear();
                                    self.shell.command_focus = true;
                                }
                                ui.horizontal(|ui| {
                                    ui.add_space(12.0);
                                    ui.label(
                                        egui::RichText::new(if cfg!(target_os = "macos") {
                                            "Cmd+K to jump anywhere"
                                        } else {
                                            "Ctrl+K to jump anywhere"
                                        })
                                        .size(11.0)
                                        .color(theme::muted(ui)),
                                    );
                                });
                            }
                        });
                });
            });
    }

    pub(super) fn shell_page_heading(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let short = ctx.input(|i| i.content_rect().height() < 650.0);
        let inline_tools =
            short || ((self.current() == "Overview" || self.is_task_result()) && !self.raw_view);
        let quick: &[&str] = match self.page {
            0 => &["Overview", "Activity", "Agent event stream"],
            1 => &["Projects", "Project config"],
            2 => &["Tasks", "Plan board", "Requests", "Run history"],
            3 => &["Knowledge", "Memory"],
            4 => &["Models & search", "Model inventory", "Hardware"],
            5 => &["Runtime health", "Service health", "Recent errors"],
            6 => &["Settings", "Client integrations", "Updates"],
            _ => &[],
        };
        fn quick_label(view: &str) -> &str {
            match view {
                "Models & search" => "Overview",
                "Model inventory" => "Library",
                "Knowledge" => "Knowledge",
                "Memory" => "Memory",
                "Requests" => "Requests",
                "Client integrations" => "Integrations",
                "Project config" => "Configuration",
                _ => view_label(view),
            }
        }
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 4.0;
            ui.add_enabled_ui(self.can_navigate(), |ui| {
                ui.horizontal_wrapped(|ui| {
                    for &target in quick {
                        if theme::tab(ui, quick_label(target), self.current() == target).clicked() {
                            let (page, view) =
                                view_destination(target).expect("Known navigation view");
                            self.open_destination(ctx, page, view);
                        }
                    }
                    if inline_tools {
                        ui.add_space(16.0);
                        if theme::quiet_button(ui, "Refresh")
                            .on_hover_text("Refresh this view · F5")
                            .clicked()
                            && self.can_edit_context()
                        {
                            self.refresh(ctx);
                        }
                        if self.is_task_result() {
                            ui.checkbox(&mut self.raw_view, "Technical data");
                        } else {
                            ui.menu_button("View options", |ui| {
                                ui.checkbox(&mut self.raw_view, "Technical data");
                            });
                        }
                    }
                    if PAGES[self.page].1.len() > quick.len() {
                        let active_advanced = !quick.contains(&self.current());
                        let label = if active_advanced {
                            view_label(self.current()).to_owned()
                        } else {
                            "More views".into()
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
                                egui::ScrollArea::vertical()
                                    .id_salt(("all_section_views", self.page))
                                    .max_height(
                                        (ctx.input(|i| i.content_rect().height()) - 180.0)
                                            .clamp(150.0, 440.0),
                                    )
                                    .show(ui, |ui| {
                                        let mut group = "";
                                        for index in ordered_view_indices(self.page) {
                                            let view = views[index];
                                            let next_group = view_group(view);
                                            if group != next_group {
                                                if !group.is_empty() {
                                                    ui.add_space(10.0);
                                                }
                                                theme::section(ui, next_group);
                                                group = next_group;
                                            }
                                            if ui
                                                .selectable_label(
                                                    self.view == index,
                                                    view_label(view),
                                                )
                                                .on_hover_text(view_description(view))
                                                .clicked()
                                            {
                                                self.open_destination(ctx, self.page, index);
                                                ui.close();
                                            }
                                        }
                                    });
                            },
                        );
                    }
                });
            });
        });
        ui.add_space(if short { 4.0 } else { 14.0 });
        if inline_tools {
            return;
        }
        ui.horizontal(|ui| {
            let tools_width = if self.is_task_result() { 210.0 } else { 180.0 };
            let title_width = (ui.available_width() - tools_width).max(100.0);
            ui.allocate_ui_with_layout(
                egui::vec2(title_width, 0.0),
                egui::Layout::top_down(egui::Align::Min),
                |ui| {
                    ui.set_width(title_width);
                    ui.add(
                        egui::Label::new(theme::title(
                            view_label(self.current()),
                            if short { 23.0 } else { 28.0 },
                        ))
                        .truncate(),
                    )
                    .on_hover_text(view_label(self.current()));
                },
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if self.is_task_result() {
                    ui.checkbox(&mut self.raw_view, "Technical data")
                        .on_hover_text("Inspect the bounded response fields");
                } else {
                    ui.menu_button("View options", |ui| {
                        ui.checkbox(&mut self.raw_view, "Technical data")
                            .on_hover_text("Inspect the bounded response fields");
                    });
                }
                ui.add_enabled_ui(self.can_edit_context(), |ui| {
                    if theme::quiet_button(ui, "Refresh")
                        .on_hover_text("Refresh this view · F5")
                        .clicked()
                    {
                        self.refresh(ctx);
                    }
                });
            });
        });
        if !short {
            ui.label(
                egui::RichText::new(view_description(self.current()))
                    .size(12.5)
                    .color(theme::muted(ui)),
            );
        }
        ui.add_space(if short { 8.0 } else { 16.0 });
    }

    pub(super) fn shell_dialogs(&mut self, ctx: &egui::Context) {
        if self.shell.command_open {
            let mut open = true;
            let mut selected = None;
            egui::Window::new("Go to a view")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_TOP, [0.0, 88.0])
                .default_width(520.0)
                .show(ctx, |ui| {
                    let label = ui.label("Search views");
                    let input = ui
                        .add(
                            egui::TextEdit::singleline(&mut self.shell.command_query)
                                .hint_text("Search tasks, models, settings…")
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
                    let matches = search_views(&self.shell.command_query);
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
                    ui.small("Arrow keys to choose · Enter to open · Escape to close");
                    egui::ScrollArea::vertical()
                        .max_height(350.0)
                        .show(ui, |ui| {
                            for (index, &(page, view)) in matches.iter().enumerate() {
                                let label = format!(
                                    "{}  /  {}",
                                    PAGES[page].0,
                                    view_label(PAGES[page].1[view])
                                );
                                let row = ui.add_sized(
                                    [ui.available_width(), 32.0],
                                    egui::Button::new(label)
                                        .selected(index == self.shell.command_index)
                                        .frame(false),
                                );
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
                                ui.label("No matching views. Try a different name.");
                            }
                        });
                });
            if let Some((page, view)) = selected {
                self.open_destination(ctx, page, view);
                open = false;
            }
            self.shell.command_open = open;
        }
        activity_center::render(
            ctx,
            &mut self.shell.results_open,
            &self.operations,
            &mut self.background_results,
            self.scope_id,
        );
        if self.shell.project_open {
            let mut open = true;
            let mut selected = None;
            egui::Window::new("Choose a project")
                .open(&mut open)
                .collapsible(false)
                .default_width(550.0)
                .show(ctx, |ui| {
                    ui.label("Select the repository you want to work in.");
                    ui.small(
                        "If you have unsaved work, you can review it before switching projects.",
                    );
                    let label = ui.label("Repository path");
                    ui.horizontal(|ui| {
                        ui.add(
                            egui::TextEdit::singleline(&mut self.shell.project_draft)
                                .hint_text("Repository path")
                                .desired_width(370.0),
                        )
                        .labelled_by(label.id);
                        if ui.button("Browse…").clicked() {
                            if let Some(path) = rfd::FileDialog::new()
                                .set_title("Select repository")
                                .pick_folder()
                            {
                                self.shell.project_draft = path.to_string_lossy().into_owned();
                            }
                        }
                    });
                    ui.horizontal(|ui| {
                        if ui
                            .add_enabled(
                                !self.shell.project_draft.trim().is_empty(),
                                egui::Button::new("Open project"),
                            )
                            .clicked()
                        {
                            selected = Some(self.shell.project_draft.trim().to_owned());
                        }
                        if ui.button("Show all projects").clicked() {
                            selected = Some(String::new());
                        }
                    });
                    if !self.shell.recent_repositories.is_empty() {
                        ui.separator();
                        theme::section(ui, "RECENT PROJECTS");
                        for root in &self.shell.recent_repositories {
                            if ui
                                .button(repository_name(root))
                                .on_hover_text(root)
                                .clicked()
                            {
                                selected = Some(root.clone());
                            }
                            ui.small(root);
                        }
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
    fn search_reaches_every_protocol_view_and_uses_multiple_terms() {
        for (page, (_, views)) in PAGES.iter().enumerate() {
            for (view, name) in views.iter().enumerate() {
                assert!(search_views(name).contains(&(page, view)), "{name}");
            }
        }
        assert_eq!(
            search_views("work plan board"),
            vec![view_destination("Plan board").unwrap()]
        );
        assert!(search_views("nonexistent_view").is_empty());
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
            let node = tree
                .nodes
                .iter()
                .map(|(_, node)| node)
                .find(|node| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(*label)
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
                node.role() == egui::accesskit::Role::Button && node.label() == Some("Home")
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
