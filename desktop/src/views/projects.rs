use super::super::*;

const PROJECT_PAGE_SIZE: usize = 100;

fn project_status_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "error" | "failed" => ui.visuals().error_fg_color,
        "running" | "indexing" => theme::accent(ui),
        "ready" | "completed" | "idle" => theme::status_color(ui, Some(true)),
        "waiting" | "paused" => ui.visuals().warn_fg_color,
        _ => theme::muted(ui),
    }
}

fn project_path_field(ui: &mut egui::Ui, label: &str, value: &mut String) {
    let label = ui.label(label);
    ui.add(
        egui::TextEdit::multiline(value)
            .desired_width(f32::INFINITY)
            .desired_rows(3),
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
            theme::section_heading(
                ui,
                "Project configuration",
                "Choose what the Hub indexes and which context it keeps close.",
            );
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Project config")
            {
                if snapshot["success"] == true {
                    ui.small(format!(
                        "{} · sources: {}",
                        snapshot["config_file"].as_str().unwrap_or(".local-ai.toml"),
                        snapshot["sources"].as_array().map_or(0, Vec::len),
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
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    theme::section_heading(
                        ui,
                        "Indexing scope",
                        "Use repository-relative paths, one per line.",
                    );
                    project_path_pair(
                        ui,
                        (
                            "Excluded paths, one relative path per line",
                            &mut self.project_config_exclude_paths,
                        ),
                        (
                            "Forced include paths, one relative path per line",
                            &mut self.project_config_force_include_paths,
                        ),
                    );
                    ui.add_space(4.0);
                    ui.label("Skip phases");
                    ui.horizontal_wrapped(|ui| {
                        for (index, phase) in ["rag", "call_graph", "modules"].iter().enumerate() {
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
                        (
                            "Entry points, one repository-relative path per line",
                            &mut self.project_config_entry_points,
                        ),
                        (
                            "Pinned context paths, one repository-relative path per line",
                            &mut self.project_config_pinned_context,
                        ),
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
                        (
                            "Text extensions, one suffix per line",
                            &mut self.project_config_text_extensions,
                        ),
                        (
                            "Binary extensions, one suffix per line",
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
                let patch = project_config_update_patch(
                    &baseline,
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
                if ui
                    .add_enabled(
                        !patch.as_object().is_some_and(serde_json::Map::is_empty)
                            && !self.project_config_revision.is_empty()
                            && self.can_edit_context(),
                        egui::Button::new("Save project settings"),
                    )
                    .clicked()
                {
                    self.confirm(
                        &format!("Update .local-ai.toml: {}", self.repo),
                        project_config_update_request(
                            &self.repo,
                            &self.project_config_revision,
                            patch,
                        ),
                    );
                }
                ui.small("Only changed fields are saved. Refresh after saving to edit again.");
                if self.project_config_revision.is_empty() && self.project_settings_dirty() {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        "Your changes are kept, but their saved revision could not be confirmed. Review or copy them before reloading.");
                }
                if self.project_settings_dirty()
                    && ui.button("Discard changes and reload").clicked()
                {
                    self.project_config_baseline = None;
                    self.project_config_revision.clear();
                    self.refresh(ctx);
                }
            } else {
                ui.small("Load / refresh project configuration before editing.");
            }
            return;
        }
        theme::section_heading(
            ui,
            "Projects",
            "Your repositories, indexing progress and next steps.",
        );
        let status = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Projects")
            .cloned();
        if status
            .as_ref()
            .is_some_and(|status| status["success"] == false)
        {
            let error = status
                .as_ref()
                .and_then(|value| value["error"].as_str())
                .unwrap_or("status request failed");
            ui.colored_label(
                egui::Color32::LIGHT_RED,
                format!("Project inventory failed: {error}"),
            );
        } else if let Some(status) = status.as_ref() {
            let enabled = match status["enabled"].as_bool() {
                Some(true) => "enabled",
                Some(false) => "disabled",
                None => "unknown",
            };
            let paused = match status["paused"].as_bool() {
                Some(true) => "paused",
                Some(false) => "active",
                None => "unknown",
            };
            let Some(projects) = status["projects"].as_array() else {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    "Project inventory response did not include a project list.",
                );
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
            let metric_columns = if ui.available_width() >= 600.0 { 3 } else { 1 };
            ui.columns(metric_columns, |columns| {
                for (index, (label, value, detail)) in [
                    ("Registered projects", projects.len(), "Across this Hub"),
                    ("Indexing now", running, "Reported running projects"),
                    ("Need attention", errors, "Reported project errors"),
                ]
                .into_iter()
                .enumerate()
                {
                    let ui = &mut columns[index % metric_columns];
                    let color = if label == "Need attention" {
                        if errors > 0 {
                            ui.visuals().error_fg_color
                        } else {
                            theme::status_color(ui, Some(true))
                        }
                    } else {
                        theme::accent(ui)
                    };
                    theme::metric(ui, label, &value.to_string(), detail, color);
                }
            });
            ui.horizontal_wrapped(|ui| {
                ui.small("Preprocessing");
                let presentation_color = theme::muted(ui);
                theme::badge(ui, enabled, presentation_color);
                let presentation_color = if paused == "active" {
                    theme::status_color(ui, Some(true))
                } else {
                    theme::muted(ui)
                };
                theme::badge(ui, paused, presentation_color);
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    let label = ui.label("Filter by project or path");
                    ui.add(
                        egui::TextEdit::singleline(&mut self.filter)
                            .hint_text("Search repositories…")
                            .desired_width(240.0),
                    )
                    .labelled_by(label.id);
                    egui::ComboBox::from_label("Project status")
                        .selected_text(match self.project_status_filter.as_str() {
                            "running" => "Running",
                            "waiting" => "Waiting",
                            "error" => "Error",
                            "paused" => "Paused",
                            "ready" => "Ready",
                            _ => "All states",
                        })
                        .show_ui(ui, |ui| {
                            for (value, label) in [
                                ("all", "All states"),
                                ("running", "Running"),
                                ("waiting", "Waiting"),
                                ("error", "Error"),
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
                    egui::ComboBox::from_label("Sort projects")
                        .selected_text(match self.project_sort.as_str() {
                            "name" => "Name",
                            "progress" => "Progress",
                            "recent" => "Recent activity",
                            _ => "Operational priority",
                        })
                        .show_ui(ui, |ui| {
                            for (value, label) in [
                                ("priority", "Operational priority"),
                                ("name", "Name"),
                                ("progress", "Progress"),
                                ("recent", "Recent activity"),
                            ] {
                                ui.selectable_value(
                                    &mut self.project_sort,
                                    value.to_owned(),
                                    label,
                                );
                            }
                        });
                    ui.checkbox(&mut self.project_group_worktrees, "Group worktrees");
                });
            });
            let query = self.filter.trim().to_lowercase();
            let projects = projects.clone();
            let mut matching = records::group_project_rows(projects, self.project_group_worktrees);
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
            ui.small(format!(
                "{} repository group(s) · {project_count} project entries",
                matching.len()
            ));
            let page_count = project_count.saturating_sub(1) / PROJECT_PAGE_SIZE + 1;
            self.project_page = self.project_page.min(page_count - 1);
            ui.horizontal(|ui| {
                if ui
                    .add_enabled(self.project_page > 0, egui::Button::new("Previous page"))
                    .clicked()
                {
                    self.project_page -= 1;
                }
                ui.label(format!("Page {} of {page_count}", self.project_page + 1));
                if ui
                    .add_enabled(
                        self.project_page + 1 < page_count,
                        egui::Button::new("Next page"),
                    )
                    .clicked()
                {
                    self.project_page += 1;
                }
            });
            if project_count == 0 {
                ui.label(if query.is_empty() {
                    "No registered projects yet."
                } else {
                    "No projects match this filter."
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
            for group in &page_groups {
                if group.len() > 1 {
                    ui.vertical(|ui| {
                        ui.strong(format!(
                            "{} · {} entries on this page",
                            records::project_group_identity(&group[0]),
                            group.len()
                        ));
                        for project in group {
                            self.project_entry(ui, ctx, project);
                        }
                    });
                } else if let Some(project) = group.first() {
                    self.project_entry(ui, ctx, project);
                }
            }
        } else {
            ui.label("Project inventory has not been loaded for this view.");
        }
        theme::card(ui).show(ui, |ui| {
        ui.set_width(ui.available_width());
        theme::section_heading(ui, "Selected project", "Manage the repository selected in the workspace toolbar.");
        ui.add(egui::Label::new(egui::RichText::new(&self.repo).small().monospace()).wrap());
        ui.horizontal_wrapped(|ui| {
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
                            json!({"root": self.repo,
                        "action": action, "confirmed": true}),
                        ),
                    );
                }
            }
        });
        if ui.button("Unregister and purge project data").clicked() {
            self.confirm("Unregister and permanently purge selected project data", request("project", json!({"root": self.repo, "action": "unregister", "purge_data": true, "confirmed": true})));
        }
        });
        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            theme::section_heading(
                ui,
                "All projects",
                "Preprocessing controls for the entire Hub.",
            );
            ui.horizontal_wrapped(|ui| {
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
                                json!({"action": action, "confirmed": true}),
                            ),
                        );
                    }
                }
            });
        });
    }

    fn project_entry(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, project: &Value) {
        let root = project["root"].as_str().unwrap_or("").to_owned();
        if root.is_empty() {
            return;
        }
        let name = project["project"].as_str().unwrap_or("Project");
        let phase = project["phase"].as_str().unwrap_or("unknown");
        let state = project["status"].as_str().unwrap_or("unknown");
        let progress = (project["phase_progress_measured"].as_bool() == Some(true))
            .then(|| project["overall_progress_pct"].as_f64())
            .flatten()
            .filter(|value| value.is_finite() && (0.0..=100.0).contains(value));
        ui.push_id(&root, |ui| {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.label(egui::RichText::new(name).size(19.0).strong());
                    let presentation_color = project_status_color(ui, state);
                    theme::badge(ui, state, presentation_color);
                    if project["paused"].as_bool() == Some(true) {
                        let presentation_color = ui.visuals().warn_fg_color;
                        theme::badge(ui, "paused", presentation_color);
                    }
                    if let Some(branch) =
                        project["branch"].as_str().filter(|value| !value.is_empty())
                    {
                        let presentation_color = theme::muted(ui);
                        theme::badge(ui, branch, presentation_color);
                    }
                });
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(format!("Root  {root}"))
                            .small()
                            .monospace()
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                );
                if let Some(progress) = progress {
                    ui.add(
                        egui::ProgressBar::new(progress as f32 / 100.0)
                            .desired_width(ui.available_width())
                            .fill(project_status_color(ui, state))
                            .text(format!("{phase} · {progress:.0}%")),
                    );
                } else {
                    ui.small(format!("{phase} · progress not measured"));
                }
                ui.horizontal_wrapped(|ui| {
                    for (label, key) in [
                        ("Files", "files"),
                        ("Cards", "file_cards"),
                        ("Hashed", "hashed_files"),
                        ("RAG", "rag_files"),
                    ] {
                        ui.label(
                            egui::RichText::new(
                                project[key]
                                    .as_u64()
                                    .map_or_else(|| "—".into(), |count| count.to_string()),
                            )
                            .strong(),
                        );
                        ui.small(label);
                        ui.add_space(10.0);
                    }
                });
                if let Some(reason) = project["waiting_reason"]
                    .as_str()
                    .filter(|value| !value.is_empty())
                {
                    ui.colored_label(ui.visuals().warn_fg_color, format!("Waiting: {reason}"));
                }
                if let Some(error) = project["last_error_short"]
                    .as_str()
                    .filter(|value| !value.is_empty())
                {
                    ui.colored_label(ui.visuals().error_fg_color, format!("Error: {error}"));
                }
                ui.horizontal_wrapped(|ui| {
                    ui.small(format!(
                        "Speed {}",
                        project["speed_str"].as_str().unwrap_or("unknown")
                    ));
                    ui.small(format!(
                        "ETA {}",
                        project["eta_str"].as_str().unwrap_or("unknown")
                    ));
                    ui.small(format!(
                        "Progress age {}s",
                        project["progress_age_seconds"]
                            .as_f64()
                            .map_or_else(|| "unknown".into(), |n| format!("{n:.0}"))
                    ));
                    ui.small(format!(
                        "Last complete {}",
                        project["last_complete_at"]
                            .as_f64()
                            .map_or_else(|| "never or unknown".into(), |n| format!("{n:.0}"))
                    ));
                });
                if project["is_worktree"].as_bool() == Some(true) {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(format!(
                                "Worktree · repository {}",
                                project["git_common_dir"].as_str().unwrap_or("not reported")
                            ))
                            .small(),
                        )
                        .wrap(),
                    );
                } else if let Some(common_dir) = project["git_common_dir"]
                    .as_str()
                    .filter(|value| !value.is_empty())
                {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(format!("Git common directory  {common_dir}"))
                                .small(),
                        )
                        .wrap(),
                    );
                }
                if let Some(indexes) = project["external_indexes"].as_object() {
                    ui.horizontal_wrapped(|ui| {
                        for (name, item) in indexes {
                            let presentation_color = theme::muted(ui);
                            theme::badge(
                                ui,
                                &format!(
                                    "{name}: {}",
                                    item["status"].as_str().unwrap_or("unknown")
                                ),
                                presentation_color,
                            );
                        }
                    });
                }
                ui.add_space(4.0);
                ui.separator();
                ui.horizontal_wrapped(|ui| {
                    if ui.button("Inspect configuration").clicked() {
                        self.open_project(ctx, root.clone());
                    }
                    for (label, target) in [
                        ("Plans", "Plans"),
                        ("Tasks", "Tasks"),
                        ("Results", "Run history"),
                        ("Memory", "Memory"),
                        ("Incidents", "Incidents"),
                        ("Worktrees", "Worktrees"),
                        ("Endpoint analytics", "Endpoint analytics"),
                    ] {
                        if ui.small_button(label).clicked() {
                            self.open_project_view(ctx, root.clone(), target);
                        }
                    }
                });
            });
        });
    }
}

#[cfg(test)]
mod project_context_tests {
    use super::super::super::view_destination;

    #[test]
    fn project_context_actions_resolve_to_existing_views() {
        for target in ["Plans", "Tasks", "Run history"] {
            assert!(
                view_destination(target).is_some(),
                "missing project target: {target}"
            );
        }
    }
}
