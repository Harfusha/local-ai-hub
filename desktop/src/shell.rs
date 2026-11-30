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

    pub(super) fn shell_toolbar(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        egui::Panel::top("toolbar")
            .frame(
                egui::Frame::new()
                    .fill(ui.visuals().window_fill)
                    .inner_margin(egui::Margin::symmetric(16, 10)),
            )
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    if ui
                        .button(if self.shell.collapsed { ">" } else { "<" })
                        .on_hover_text("Expand or collapse navigation")
                        .clicked()
                    {
                        self.shell.collapsed = !self.shell.collapsed;
                    }
                    let (mark, _) =
                        ui.allocate_exact_size(egui::vec2(22.0, 22.0), egui::Sense::hover());
                    theme::icon(ui.painter(), mark, 4, theme::accent(ui));
                    ui.label(egui::RichText::new("Local AI Hub").size(15.0).strong());
                    ui.separator();
                    ui.add_enabled_ui(self.can_edit_context(), |ui| {
                        if ui
                            .add_sized(
                                [190.0, 30.0],
                                egui::Button::new(format!(
                                    "Project: {}",
                                    repository_name(&self.repo)
                                ))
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
                                "Search views  Cmd+K"
                            } else {
                                "Search views  Ctrl+K"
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
        let compact = self.shell.collapsed || ctx.input(|i| i.content_rect().width() < 1060.0);
        let width = if compact { 84.0 } else { 286.0 };
        egui::Panel::left("navigation")
            .resizable(false)
            .exact_size(width)
            .frame(
                egui::Frame::new()
                    .fill(ui.visuals().window_fill)
                    .inner_margin(8),
            )
            .show(ui, |ui| {
                ui.add_enabled_ui(self.can_navigate(), |ui| {
                    ui.horizontal_top(|ui| {
                        ui.allocate_ui_with_layout(
                            egui::vec2(68.0, ui.available_height()),
                            egui::Layout::top_down(egui::Align::Min),
                            |ui| {
                                ui.set_width(68.0);
                                ui.spacing_mut().item_spacing.y = 5.0;
                                egui::ScrollArea::vertical()
                                    .id_salt("primary_navigation")
                                    .auto_shrink([false, false])
                                    .show(ui, |ui| {
                                        for (page, (name, _)) in PAGES.iter().enumerate() {
                                            if theme::nav_button(
                                                ui,
                                                name,
                                                page,
                                                self.page == page,
                                                true,
                                            )
                                            .on_hover_text(*name)
                                            .clicked()
                                                && self.page != page
                                            {
                                                self.open_destination(
                                                    ctx,
                                                    page,
                                                    default_view(page),
                                                );
                                            }
                                        }
                                    });
                            },
                        );
                        if !compact {
                            ui.separator();
                            ui.vertical(|ui| {
                                ui.set_width(ui.available_width());
                                ui.add_space(6.0);
                                ui.label(
                                    egui::RichText::new(PAGES[self.page].0).size(17.0).strong(),
                                );
                                ui.add_space(6.0);
                                let views = PAGES[self.page].1;
                                let mut previous_group = "";
                                egui::ScrollArea::vertical()
                                    .id_salt(("section_navigation", self.page))
                                    .auto_shrink([false, false])
                                    .show(ui, |ui| {
                                        for index in ordered_view_indices(self.page) {
                                            let view = views[index];
                                            let group = view_group(view);
                                            if group != previous_group {
                                                previous_group = group;
                                                ui.add_space(12.0);
                                                theme::section(ui, group);
                                                ui.add_space(2.0);
                                            }
                                            let active = self.view == index;
                                            let color = if active {
                                                theme::accent(ui)
                                            } else {
                                                ui.visuals().text_color()
                                            };
                                            let response = ui
                                                .add_sized(
                                                    [ui.available_width(), 32.0],
                                                    egui::Button::selectable(
                                                        active,
                                                        egui::RichText::new(view_label(view))
                                                            .color(color)
                                                            .size(12.0),
                                                    )
                                                    .truncate(),
                                                )
                                                .on_hover_text(view_description(view));
                                            if active {
                                                let marker = egui::Rect::from_min_size(
                                                    response.rect.min + egui::vec2(1.0, 9.0),
                                                    egui::vec2(3.0, 14.0),
                                                );
                                                ui.painter().rect_filled(marker, 1.5, color);
                                            }
                                            if response.clicked() {
                                                self.open_destination(ctx, self.page, index);
                                            }
                                        }
                                    });
                            });
                        }
                    });
                });
            });
    }

    pub(super) fn shell_page_heading(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let compact = self.shell.collapsed || ctx.input(|i| i.content_rect().width() < 1060.0);
        let short = ctx.input(|i| i.content_rect().height() < 650.0);
        ui.horizontal(|ui| {
            for (label, direction, shortcut) in [
                ("Back", history::Direction::Back, "Alt+Left"),
                ("Forward", history::Direction::Forward, "Alt+Right"),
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
                if ui
                    .add_enabled(
                        self.can_navigate() && target.is_some(),
                        egui::Button::new(label),
                    )
                    .on_hover_text(&hint)
                    .on_disabled_hover_text(&hint)
                    .clicked()
                {
                    self.open_history(ctx, direction);
                }
            }
            ui.separator();
            theme::section(ui, PAGES[self.page].0);
            if compact {
                let mut destination = self.view;
                egui::ComboBox::from_id_salt("compact_view_picker")
                    .selected_text(view_label(self.current()))
                    .width(180.0)
                    .show_ui(ui, |ui| {
                        for (index, name) in PAGES[self.page].1.iter().enumerate() {
                            ui.selectable_value(&mut destination, index, view_label(name));
                        }
                    });
                if destination != self.view {
                    self.open_destination(ctx, self.page, destination);
                }
            }
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if ui
                    .add_enabled(self.can_edit_context(), egui::Button::new("Refresh"))
                    .on_hover_text("Refresh this view · F5")
                    .clicked()
                {
                    self.refresh(ctx);
                }
                if self.is_task_result() || self.current() == "Overview" {
                    ui.checkbox(&mut self.raw_view, "Technical data")
                        .on_hover_text("Inspect the redacted response fields");
                }
            });
        });
        if !compact || !short {
            ui.heading(view_label(self.current()));
        }
        if !short {
            ui.label(
                egui::RichText::new(view_description(self.current()))
                    .color(ui.visuals().weak_text_color()),
            );
        }
        ui.add_space(if short { 4.0 } else { 12.0 });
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
