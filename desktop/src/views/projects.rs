use super::super::*;

const PROJECT_PAGE_SIZE: usize = 100;

impl Desktop {
    pub(super) fn projects(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Project config" {
            ui.heading("Project configuration");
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
                let label = ui.label("Excluded paths, one relative path per line");
                ui.text_edit_multiline(&mut self.project_config_exclude_paths)
                    .labelled_by(label.id);
                let label = ui.label("Forced include paths, one relative path per line");
                ui.text_edit_multiline(&mut self.project_config_force_include_paths)
                    .labelled_by(label.id);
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
                ui.label("Skip phases");
                for (index, phase) in ["rag", "call_graph", "modules"].iter().enumerate() {
                    ui.checkbox(&mut self.project_config_skip_phases[index], *phase);
                }
                let label = ui.label("Text extensions, one suffix per line");
                ui.text_edit_multiline(&mut self.project_config_text_extensions)
                    .labelled_by(label.id);
                let label = ui.label("Binary extensions, one suffix per line");
                ui.text_edit_multiline(&mut self.project_config_binary_extensions)
                    .labelled_by(label.id);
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
                let label = ui.label("Entry points, one repository-relative path per line");
                ui.text_edit_multiline(&mut self.project_config_entry_points)
                    .labelled_by(label.id);
                let label = ui.label("Pinned context paths, one repository-relative path per line");
                ui.text_edit_multiline(&mut self.project_config_pinned_context)
                    .labelled_by(label.id);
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
        ui.heading("Projects");
        ui.small("Registered repository roots and their preprocessing status.");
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
            ui.label(format!("Preprocessing: {enabled} · {paused}"));
            let Some(projects) = status["projects"].as_array() else {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    "Project inventory response did not include a project list.",
                );
                return;
            };
            ui.label(format!("{} registered projects", projects.len()));
            ui.horizontal_wrapped(|ui| {
                ui.label("Filter by project or path");
                ui.text_edit_singleline(&mut self.filter);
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
                            ui.selectable_value(&mut self.project_sort, value.to_owned(), label);
                        }
                    });
                ui.checkbox(&mut self.project_group_worktrees, "Group worktrees");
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
                    ui.group(|ui| {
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
    }

    fn project_entry(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, project: &Value) {
        let root = project["root"].as_str().unwrap_or("").to_owned();
        if root.is_empty() {
            return;
        }
        let name = project["project"].as_str().unwrap_or("Project");
        let phase = project["phase"].as_str().unwrap_or("unknown");
        let state = project["status"].as_str().unwrap_or("unknown");
        let progress = if project["phase_progress_measured"].as_bool() == Some(true) {
            project["overall_progress_pct"]
                .as_f64()
                .map(|value| format!("{value:.0}%"))
                .unwrap_or_else(|| "unknown".into())
        } else {
            "not measured".into()
        };
        ui.group(|ui| {
            ui.horizontal_wrapped(|ui| {
                ui.strong(name);
                ui.label(format!("{state} · {phase} · {progress}"));
                if project["paused"].as_bool() == Some(true) {
                    ui.label("paused");
                }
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
                    if ui.button(label).clicked() {
                        self.open_project_view(ctx, root.clone(), target);
                    }
                }
            });
            ui.monospace(format!("Root  {root}"));
            if let Some(branch) = project["branch"].as_str().filter(|value| !value.is_empty()) {
                ui.small(format!("Branch  {branch}"));
            }
            if project["is_worktree"].as_bool() == Some(true) {
                ui.small(format!(
                    "Worktree · repository {}",
                    project["git_common_dir"].as_str().unwrap_or("not reported")
                ));
            } else if let Some(common_dir) = project["git_common_dir"]
                .as_str()
                .filter(|value| !value.is_empty())
            {
                ui.small(format!("Git common directory  {common_dir}"));
            }
            ui.small(format!(
                "Files {} · cards {} · hashed {} · RAG {}",
                project["files"]
                    .as_u64()
                    .map_or_else(|| "unknown".into(), |n| n.to_string()),
                project["file_cards"]
                    .as_u64()
                    .map_or_else(|| "unknown".into(), |n| n.to_string()),
                project["hashed_files"]
                    .as_u64()
                    .map_or_else(|| "unknown".into(), |n| n.to_string()),
                project["rag_files"]
                    .as_u64()
                    .map_or_else(|| "unknown".into(), |n| n.to_string()),
            ));
            if let Some(reason) = project["waiting_reason"]
                .as_str()
                .filter(|value| !value.is_empty())
            {
                ui.label(format!("Waiting: {reason}"));
            }
            ui.small(format!(
                "Speed {} · ETA {} · progress age {}s · last complete {}",
                project["speed_str"].as_str().unwrap_or("unknown"),
                project["eta_str"].as_str().unwrap_or("unknown"),
                project["progress_age_seconds"]
                    .as_f64()
                    .map_or_else(|| "unknown".into(), |n| format!("{n:.0}")),
                project["last_complete_at"]
                    .as_f64()
                    .map_or_else(|| "never or unknown".into(), |n| format!("{n:.0}")),
            ));
            if let Some(error) = project["last_error_short"]
                .as_str()
                .filter(|value| !value.is_empty())
            {
                ui.colored_label(egui::Color32::LIGHT_RED, format!("Error: {error}"));
            }
            if let Some(indexes) = project["external_indexes"].as_object() {
                for (name, item) in indexes {
                    ui.small(format!(
                        "{name}: {}",
                        item["status"].as_str().unwrap_or("unknown")
                    ));
                }
            }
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
