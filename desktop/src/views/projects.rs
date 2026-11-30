use super::super::*;

const PROJECT_PAGE_SIZE: usize = 100;

fn project_status_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "error" | "failed" => ui.visuals().error_fg_color,
        "running" | "indexing" => theme::accent(ui),
        "ready" | "complete" | "completed" | "idle" => theme::status_color(ui, Some(true)),
        "waiting" | "paused" => ui.visuals().warn_fg_color,
        _ => theme::muted(ui),
    }
}

fn project_path_field(ui: &mut egui::Ui, label: &str, value: &mut String) {
    let label = ui.label(label);
    ui.add(
        egui::TextEdit::multiline(value)
            .desired_width(f32::INFINITY)
            .desired_rows(2)
            .hint_text("One per line"),
    )
    .labelled_by(label.id);
}

fn project_path_pair(ui: &mut egui::Ui, first: (&str, &mut String), second: (&str, &mut String)) {
    if ui.available_width() >= 680.0 {
        ui.columns(2, |columns| {
            project_path_field(&mut columns[0], first.0, first.1);
            project_path_field(&mut columns[1], second.0, second.1);
        });
    } else {
        project_path_field(ui, first.0, first.1);
        project_path_field(ui, second.0, second.1);
    }
}

impl Desktop {
    pub(super) fn projects(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Project config" {
            self.project_configuration(ui, ctx);
            return;
        }
        self.project_library_toolbar(ui);
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Projects")
            .cloned();
        let Some(snapshot) = snapshot else {
            if self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id && operation.label == "Projects"
            }) {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label("Loading your projects…");
                });
            } else {
                theme::empty_state(
                    ui,
                    "Your projects are one step away",
                    "Load the registered repositories, or choose a project folder to get started.",
                );
                if theme::primary_button(ui, "Load projects").clicked() {
                    self.refresh(ctx);
                }
            }
            return;
        };
        if snapshot["success"] == false {
            theme::empty_state(
                ui,
                "Projects could not be loaded",
                snapshot["error"]
                    .as_str()
                    .unwrap_or("The Hub did not return the project inventory."),
            );
            if theme::primary_button(ui, "Try again").clicked() {
                self.refresh(ctx);
            }
            return;
        }
        let Some(projects) = snapshot["projects"].as_array() else {
            theme::empty_state(
                ui,
                "Project inventory unavailable",
                "The response did not include a project list. Try loading it again.",
            );
            if theme::primary_button(ui, "Reload projects").clicked() {
                self.refresh(ctx);
            }
            return;
        };
        let running = projects
            .iter()
            .filter(|project| records::project_state(project) == "running")
            .count();
        let errors = projects
            .iter()
            .filter(|project| records::project_state(project) == "error")
            .count();
        ui.horizontal_wrapped(|ui| {
            ui.small(format!(
                "{} projects loaded · {running} indexing · {errors} need attention",
                projects.len()
            ));
            let enabled = match snapshot["enabled"].as_bool() {
                Some(true) => "Indexing enabled",
                Some(false) => "Indexing disabled",
                None => "Indexing state unknown",
            };
            theme::badge(ui, enabled, theme::muted(ui));
            match snapshot["paused"].as_bool() {
                Some(true) => {
                    theme::badge(ui, "Paused", ui.visuals().warn_fg_color);
                }
                Some(false) => {
                    theme::badge(ui, "Active", theme::status_color(ui, Some(true)));
                }
                None => {
                    theme::badge(ui, "Pause state unknown", theme::muted(ui));
                }
            }
        });
        ui.add_space(3.0);
        let previous = (
            self.filter.clone(),
            self.project_status_filter.clone(),
            self.project_sort.clone(),
            self.project_group_worktrees,
        );
        ui.horizontal_wrapped(|ui| {
            let label = ui.label("Find project");
            ui.add(
                egui::TextEdit::singleline(&mut self.filter)
                    .hint_text("Name, path or activity…")
                    .desired_width((ui.available_width() - 230.0).clamp(150.0, 300.0)),
            )
            .labelled_by(label.id);
            egui::ComboBox::from_label("Status")
                .selected_text(project_filter_label(&self.project_status_filter))
                .show_ui(ui, |ui| {
                    for (value, label) in [
                        ("all", "All states"),
                        ("running", "Indexing"),
                        ("waiting", "Waiting"),
                        ("error", "Needs attention"),
                        ("paused", "Paused"),
                        ("ready", "Ready"),
                    ] {
                        ui.selectable_value(
                            &mut self.project_status_filter,
                            value.to_owned(),
                            label,
                        );
                    }
                });
            ui.menu_button("View", |ui| {
                ui.label("Sort projects");
                for (value, label) in [
                    ("priority", "Operational priority"),
                    ("name", "Name"),
                    ("progress", "Progress"),
                    ("recent", "Recent activity"),
                ] {
                    ui.selectable_value(&mut self.project_sort, value.to_owned(), label);
                }
                ui.separator();
                ui.checkbox(&mut self.project_group_worktrees, "Group worktrees");
            });
        });
        if previous
            != (
                self.filter.clone(),
                self.project_status_filter.clone(),
                self.project_sort.clone(),
                self.project_group_worktrees,
            )
        {
            self.project_page = 0;
        }
        let query = self.filter.trim().to_lowercase();
        let mut matching =
            records::group_project_rows(projects.clone(), self.project_group_worktrees);
        matching.retain(|group| {
            let Some(representative) = group.first() else {
                return false;
            };
            (self.project_status_filter == "all"
                || records::project_state(representative) == self.project_status_filter)
                && (query.is_empty()
                    || group.iter().any(|project| {
                        [
                            "project",
                            "root",
                            "git_common_dir",
                            "active_detail",
                            "phase",
                        ]
                        .iter()
                        .filter_map(|key| project[*key].as_str())
                        .any(|value| value.to_lowercase().contains(&query))
                    }))
        });
        records::sort_project_groups(&mut matching, &self.project_sort);
        let project_count: usize = matching.iter().map(Vec::len).sum();
        if project_count == 0 {
            ui.add_space(8.0);
            if projects.is_empty() {
                theme::empty_state(ui, "No registered projects yet", "Choose a repository folder to open its plans, tasks and knowledge. Register it when you want the Hub to index its files.");
                if !self.repo.trim().is_empty()
                    && theme::primary_button(ui, "Register selected project")
                        .on_hover_text(&self.repo)
                        .clicked()
                {
                    self.confirm(
                        "Register selected project",
                        request(
                            "project",
                            json!({"root":self.repo, "action":"register", "confirmed":true}),
                        ),
                    );
                }
            } else {
                theme::empty_state(
                    ui,
                    "No matching projects",
                    "Try another name or path, or clear the current filters.",
                );
                if theme::quiet_button(ui, "Clear project filters").clicked() {
                    self.filter.clear();
                    self.project_status_filter = "all".into();
                    self.project_page = 0;
                }
            }
            return;
        }
        let page_count = project_count.saturating_sub(1) / PROJECT_PAGE_SIZE + 1;
        self.project_page = self.project_page.min(page_count - 1);
        let page_range =
            records::project_page_range(project_count, self.project_page, PROJECT_PAGE_SIZE);
        if project_count != projects.len() || page_count > 1 {
            ui.horizontal_wrapped(|ui| {
                ui.small(format!(
                    "Showing {}–{} of {project_count} matching projects",
                    page_range.start + 1,
                    page_range.end
                ));
                if page_count > 1 {
                    if ui
                        .add_enabled(self.project_page > 0, egui::Button::new("Previous page"))
                        .clicked()
                    {
                        self.project_page -= 1;
                    }
                    ui.small(format!("Page {} of {page_count}", self.project_page + 1));
                    if ui
                        .add_enabled(
                            self.project_page + 1 < page_count,
                            egui::Button::new("Next page"),
                        )
                        .clicked()
                    {
                        self.project_page += 1;
                    }
                }
            });
        }
        let page_range =
            records::project_page_range(project_count, self.project_page, PROJECT_PAGE_SIZE);
        let page_projects = matching
            .iter()
            .flatten()
            .skip(page_range.start)
            .take(page_range.len())
            .cloned()
            .collect();
        let mut page_groups =
            records::group_project_rows(page_projects, self.project_group_worktrees);
        records::sort_project_groups(&mut page_groups, &self.project_sort);
        ui.add_space(4.0);
        for group in &page_groups {
            if group.len() > 1 {
                ui.small(format!(
                    "{} · {} worktrees on this page",
                    group[0]["project"].as_str().unwrap_or("Repository"),
                    group.len()
                ))
                .on_hover_text(records::project_group_identity(&group[0]));
            }
            for project in group {
                self.project_entry(ui, ctx, project);
            }
        }
    }

    fn project_library_toolbar(&mut self, ui: &mut egui::Ui) {
        ui.horizontal_wrapped(|ui| {
            if theme::primary_button(ui, "Choose project…").clicked() {
                self.choose_repository();
            }
            ui.menu_button("Indexing controls", |ui| {
                ui.set_max_width(440.0);
                ui.label(theme::title("Selected project", 14.0));
                if self.repo.trim().is_empty() {
                    ui.small("Choose a project to use these actions.");
                } else {
                    ui.add(egui::Label::new(egui::RichText::new(&self.repo).small()).wrap());
                }
                ui.add_enabled_ui(!self.repo.trim().is_empty(), |ui| {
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
                                    json!({"root":self.repo, "action":action, "confirmed":true}),
                                ),
                            );
                            ui.close();
                        }
                    }
                    if ui.button("Unregister and purge project data").clicked() {
                        self.confirm(
                            "Unregister and permanently purge selected project data",
                            request(
                                "project",
                                json!({"root":self.repo, "action":"unregister", "purge_data":true, "confirmed":true}),
                            ),
                        );
                        ui.close();
                    }
                });
                ui.separator();
                ui.label(theme::title("All projects", 14.0));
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
                                json!({"action":action, "confirmed":true}),
                            ),
                        );
                        ui.close();
                    }
                }
            });
        });
    }

    fn project_entry(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, project: &Value) {
        let root = project["root"].as_str().unwrap_or("").to_owned();
        if root.is_empty() {
            theme::empty_state(ui, "Project path unavailable", "The Hub did not report this project's path. Reload the inventory before opening it.");
            return;
        }
        let name = project["project"]
            .as_str()
            .filter(|name| !name.is_empty())
            .unwrap_or("Project");
        let state = project["status"].as_str().unwrap_or("unknown");
        let phase = project["phase"].as_str().unwrap_or("Phase not reported");
        let progress = (project["phase_progress_measured"].as_bool() == Some(true))
            .then(|| project["overall_progress_pct"].as_f64())
            .flatten()
            .filter(|value| value.is_finite() && (0.0..=100.0).contains(value));
        ui.push_id(&root, |ui| {
            theme::card(ui).inner_margin(12).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.spacing_mut().item_spacing.y = 6.0;
                let wide = ui.available_width() >= 620.0;
                ui.horizontal_top(|ui| {
                    ui.vertical(|ui| {
                        if wide {
                            ui.set_width((ui.available_width() - 238.0).max(200.0));
                        }
                        ui.horizontal_wrapped(|ui| {
                            ui.label(theme::title(name, 17.0));
                            let label = match state {
                                "complete" | "completed" | "ready" => "Ready".into(),
                                "running" => "Indexing".into(),
                                "error" | "failed" => "Needs attention".into(),
                                "paused" => "Paused".into(),
                                "waiting" => "Waiting".into(),
                                "queued" => "Queued".into(),
                                "unknown" => "State unknown".into(),
                                value => value.replace('_', " "),
                            };
                            theme::badge(ui, &label, project_status_color(ui, state));
                            if project["paused"] == true && state != "paused" {
                                theme::badge(ui, "Paused", ui.visuals().warn_fg_color);
                            }
                            if project["waiting"] == true && state != "waiting" {
                                theme::badge(ui, "Waiting", ui.visuals().warn_fg_color);
                            }
                            if root == self.repo {
                                theme::badge(ui, "Current", theme::accent(ui));
                            }
                            if let Some(branch) =
                                project["branch"].as_str().filter(|value| !value.is_empty())
                            {
                                theme::badge(ui, branch, theme::muted(ui));
                            }
                        });
                    });
                    if wide {
                        self.project_entry_actions(ui, ctx, project, name, &root);
                    }
                });
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(&root)
                            .size(12.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                );
                if let Some(progress) = progress {
                    ui.add(
                        egui::ProgressBar::new(progress as f32 / 100.0)
                            .desired_width(ui.available_width())
                            .fill(project_status_color(ui, state))
                            .text(format!("{} · {progress:.0}%", phase.replace('_', " "))),
                    );
                } else if matches!(state, "running" | "indexing") {
                    ui.small("Indexing is active; progress has not been reported yet.");
                }
                ui.horizontal_wrapped(|ui| {
                    for (label, key) in [
                        ("files", "files"),
                        ("file summaries", "file_cards"),
                        ("search indexed", "rag_files"),
                    ] {
                        if let Some(count) = project[key].as_u64() {
                            ui.small(format!("{count} {label}"));
                        }
                    }
                    if project["is_worktree"] == true {
                        ui.small("Worktree");
                    }
                    if matches!(state, "running" | "indexing") {
                        if let Some(age) = project["progress_age_seconds"]
                            .as_f64()
                            .filter(|age| age.is_finite() && *age >= 0.0)
                        {
                            ui.small(format!("Updated {age:.0}s ago"));
                        }
                    }
                });
                if let Some(detail) = project["active_detail"]
                    .as_str()
                    .filter(|value| !value.is_empty())
                {
                    ui.add(egui::Label::new(detail).wrap());
                }
                for (key, prefix, color) in [
                    ("waiting_reason", "Waiting", ui.visuals().warn_fg_color),
                    (
                        "last_error_short",
                        "Needs attention",
                        ui.visuals().error_fg_color,
                    ),
                ] {
                    if let Some(value) = project[key].as_str().filter(|value| !value.is_empty()) {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(format!("{prefix}: {value}")).color(color),
                            )
                            .wrap(),
                        );
                    }
                }
                if !wide {
                    self.project_entry_actions(ui, ctx, project, name, &root);
                }
            });
        });
    }

    fn project_entry_actions(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        project: &Value,
        name: &str,
        root: &str,
    ) {
        ui.horizontal_wrapped(|ui| {
            let response = theme::primary_button(ui, "Open workspace").on_hover_text(root);
            response.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    ui.is_enabled(),
                    format!("Open workspace: {name} — {root}"),
                )
            });
            if response.clicked() {
                self.open_project_view(ctx, root.into(), "Overview");
            }
            ui.menu_button("More", |ui| {
                for (label, target) in [
                    ("Settings", "Project config"),
                    ("Plans", "Plans"),
                    ("Tasks", "Tasks"),
                    ("Results", "Run history"),
                    ("Memory", "Memory"),
                    ("Incidents", "Incidents"),
                    ("Worktrees", "Worktrees"),
                    ("Endpoint analytics", "Endpoint analytics"),
                ] {
                    if ui.button(label).clicked() {
                        self.open_project_view(ctx, root.into(), target);
                        ui.close();
                    }
                }
                ui.separator();
                ui.menu_button("Indexing details", |ui| {
                    ui.set_max_width(480.0);
                    egui::ScrollArea::vertical()
                        .max_height(280.0)
                        .show(ui, |ui| {
                            for (label, key) in [
                                ("Phase", "phase"),
                                ("Files", "files"),
                                ("File summaries", "file_cards"),
                                ("Hashed files", "hashed_files"),
                                ("Search indexed", "rag_files"),
                                ("Speed", "speed_str"),
                                ("Time remaining", "eta_str"),
                                ("Progress age (seconds)", "progress_age_seconds"),
                                ("Last completed (timestamp)", "last_complete_at"),
                            ] {
                                let value = if project[key].is_null() {
                                    "Not reported".into()
                                } else {
                                    records::display(&project[key])
                                };
                                ui.add(egui::Label::new(format!("{label}: {value}")).wrap());
                            }
                            if let Some(common_dir) = project["git_common_dir"]
                                .as_str()
                                .filter(|value| !value.is_empty())
                            {
                                ui.add(
                                    egui::Label::new(format!("Repository directory: {common_dir}"))
                                        .wrap(),
                                );
                            }
                            if let Some(indexes) = project["external_indexes"].as_object() {
                                for (index, item) in indexes {
                                    ui.label(format!(
                                        "{index}: {}",
                                        item["status"].as_str().unwrap_or("Not reported")
                                    ));
                                }
                            }
                        });
                });
            });
        });
    }

    fn project_config_actions(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, baseline: &Value) {
        let patch = project_config_update_patch(
            baseline,
            &self.project_config_exclude_paths,
            &self.project_config_force_include_paths,
            &self.project_config_model_profile,
            &self.project_config_skip_phases,
            &self.project_config_text_extensions,
            &self.project_config_binary_extensions,
            self.project_config_max_file_size_enabled,
            self.project_config_max_file_size_bytes,
            &self.project_config_entry_points,
            &self.project_config_pinned_context,
        );
        let dirty = !patch.as_object().is_some_and(serde_json::Map::is_empty);
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled_ui(
                    dirty && !self.project_config_revision.is_empty() && self.can_edit_context(),
                    |ui| theme::primary_button(ui, "Save project settings"),
                )
                .inner
                .clicked()
            {
                self.confirm(
                    &format!("Update .local-ai.toml: {}", self.repo),
                    project_config_update_request(&self.repo, &self.project_config_revision, patch),
                );
            }
            ui.small(if dirty {
                "Unsaved changes"
            } else {
                "No changes to save"
            });
            if dirty && theme::quiet_button(ui, "Discard changes and reload").clicked() {
                self.project_config_baseline = None;
                self.project_config_revision.clear();
                self.refresh(ctx);
            }
        });
        if self.project_config_revision.is_empty() && dirty {
            ui.colored_label(ui.visuals().warn_fg_color, "Your edits are kept, but the saved revision could not be confirmed. Review or copy them before reloading.");
        }
        ui.small("Saving opens a review of the changed settings.");
        ui.add_space(5.0);
    }

    fn project_configuration(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Project config")
        {
            if snapshot["success"] == true {
                ui.small(format!(
                    "{} · {}",
                    snapshot["config_file"].as_str().unwrap_or(".local-ai.toml"),
                    snapshot["sources"].as_array().map_or_else(
                        || "Sources not reported".into(),
                        |sources| format!("{} configuration sources", sources.len()),
                    ),
                ));
            } else {
                ui.colored_label(
                    egui::Color32::LIGHT_RED,
                    snapshot["error"]
                        .as_str()
                        .unwrap_or("Project configuration unavailable"),
                );
            }
        }
        if let Some(baseline) = self.project_config_baseline.clone() {
            self.project_config_actions(ui, ctx, &baseline);
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    "Indexing scope",
                    "Use repository-relative paths, one per line.",
                );
                project_path_pair(
                    ui,
                    ("Excluded paths", &mut self.project_config_exclude_paths),
                    (
                        "Always include",
                        &mut self.project_config_force_include_paths,
                    ),
                );
                ui.add_space(4.0);
                ui.label("Skip these indexing steps");
                ui.horizontal_wrapped(|ui| {
                    for (index, phase) in ["Search index", "Call graph", "Module summaries"]
                        .iter()
                        .enumerate()
                    {
                        ui.checkbox(&mut self.project_config_skip_phases[index], *phase);
                    }
                });
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    "Model & context",
                    "Keep the right model profile and project entry points together.",
                );
                egui::ComboBox::from_label("Model profile")
                    .selected_text(&self.project_config_model_profile)
                    .show_ui(ui, |ui| {
                        for profile in ["integrated", "balanced", "medium", "high", "max"] {
                            ui.selectable_value(
                                &mut self.project_config_model_profile,
                                profile.to_owned(),
                                profile,
                            );
                        }
                    });
                project_path_pair(
                    ui,
                    ("Entry points", &mut self.project_config_entry_points),
                    ("Pinned context", &mut self.project_config_pinned_context),
                );
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    "File handling",
                    "Control file types and optional size limits.",
                );
                project_path_pair(
                    ui,
                    ("Text extensions", &mut self.project_config_text_extensions),
                    (
                        "Binary extensions",
                        &mut self.project_config_binary_extensions,
                    ),
                );
                ui.checkbox(
                    &mut self.project_config_max_file_size_enabled,
                    "Limit maximum file size",
                );
                if self.project_config_max_file_size_enabled {
                    let label = ui.label("Maximum file size (bytes)");
                    ui.add(
                        egui::DragValue::new(&mut self.project_config_max_file_size_bytes)
                            .range(1..=u64::MAX),
                    )
                    .labelled_by(label.id);
                }
            });
        } else {
            theme::empty_state(
                ui,
                "Load this project’s settings",
                "Review indexing, model and file preferences before making changes.",
            );
            if theme::primary_button(ui, "Load project settings").clicked() {
                self.refresh(ctx);
            }
        }
    }
}

fn project_filter_label(value: &str) -> &'static str {
    match value {
        "running" => "Indexing",
        "waiting" => "Waiting",
        "error" => "Needs attention",
        "paused" => "Paused",
        "ready" => "Ready",
        _ => "All states",
    }
}

#[cfg(test)]
mod project_context_tests {
    use super::*;

    fn fixture() -> Desktop {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.service = Some(true);
        app.install.root = "/nonexistent-project-ui-test-installation".into();
        app.repo = "/repo/current".into();
        (app.page, app.view) = view_destination("Projects").unwrap();
        app.snapshot_view = "Projects".into();
        app.project_group_worktrees = false;
        app.snapshot = Some(
            json!({"success":true,"enabled":true,"paused":false,"projects":[
                {"project":"Shared","root":"/repo/alpha/shared","status":"running","phase":"files","phase_progress_measured":true,"overall_progress_pct":40.0,"files":20,"file_cards":8,"rag_files":8},
                {"project":"Shared","root":"/repo/beta/shared","status":"complete","phase":"complete","files":12,"file_cards":12,"rag_files":12}
            ]}),
        );
        app
    }

    fn frame(
        app: &mut Desktop,
        ctx: &egui::Context,
        size: egui::Vec2,
        full_window: bool,
        events: Vec<egui::Event>,
    ) -> egui::FullOutput {
        crate::run_ui_frame(
            ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                events,
                ..Default::default()
            },
            |ui| {
                if full_window {
                    app.render_ui(ui);
                } else {
                    app.projects(ui, ctx);
                }
            },
        )
    }

    #[test]
    fn compact_project_library_keeps_first_workspace_action_and_path_visible() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        for label in [
            "Choose project…",
            "Open workspace: Shared — /repo/alpha/shared",
        ] {
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 444.0,
                "Primary project action must fit: {label} {bounds:?}"
            );
        }
        let (clip, text) = output
            .shapes
            .iter()
            .find_map(|clipped| {
                if let egui::Shape::Text(shape) = &clipped.shape {
                    if shape.galley.job.text == "/repo/alpha/shared" {
                        return Some((
                            clipped.clip_rect,
                            shape.galley.rect.translate(shape.pos.to_vec2()),
                        ));
                    }
                }
                None
            })
            .expect("The exact project path must be painted");
        assert!(
            clip.contains_rect(text),
            "The identifying path must be fully visible: {clip:?}, {text:?}"
        );
        assert!(
            !tree
                .nodes
                .iter()
                .any(|(_, node)| node.label() == Some("Previous page")),
            "One-page inventories should not spend space on pagination"
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn same_name_projects_open_the_exact_root_from_their_own_card() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 900.0);
        let _ = frame(&mut app, &ctx, size, false, vec![]);
        let output = frame(&mut app, &ctx, size, false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let buttons = tree
            .nodes
            .iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node
                        .label()
                        .is_some_and(|label| label.starts_with("Open workspace: Shared — "))
            })
            .collect::<Vec<_>>();
        assert_eq!(buttons.len(), 2);
        assert_ne!(
            buttons[0].0, buttons[1].0,
            "Project roots must provide distinct widget identities"
        );
        let bounds = buttons
            .iter()
            .find(|(_, node)| node.label() == Some("Open workspace: Shared — /repo/beta/shared"))
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                false,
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
        assert_eq!(app.repo, "/repo/beta/shared");
        assert_eq!(app.current(), "Overview");
        assert!(
            app.pending.is_none(),
            "Opening a workspace must not stage a mutation"
        );
    }

    #[test]
    fn project_context_actions_resolve_to_existing_views() {
        for target in [
            "Overview",
            "Project config",
            "Plans",
            "Tasks",
            "Run history",
            "Memory",
            "Incidents",
            "Worktrees",
            "Endpoint analytics",
        ] {
            assert!(
                view_destination(target).is_some(),
                "missing project target: {target}"
            );
        }
    }
}
