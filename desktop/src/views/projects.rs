use super::super::*;

#[path = "i18n/projects.rs"]
mod translations;

const PROJECT_PAGE_SIZE: usize = 100;

fn missing_folder_count_label(locale: crate::settings::Locale, count: usize) -> &'static str {
    if count == 1 {
        translations::text(locale, "missing folder")
    } else if locale == crate::settings::Locale::Czech && (2..=4).contains(&count) {
        translations::text(locale, "missing folders 2-4")
    } else {
        translations::text(locale, "missing folders")
    }
}

fn project_status_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "error" | "failed" | "missing" => ui.visuals().error_fg_color,
        "running" | "indexing" => theme::accent(ui),
        "ready" | "complete" | "completed" | "idle" => theme::status_color(ui, Some(true)),
        "waiting" | "queued" | "paused" | "degraded" | "unavailable" | "stale" => {
            ui.visuals().warn_fg_color
        }
        _ => theme::muted(ui),
    }
}

fn project_status_display(
    locale: crate::settings::Locale,
    state: &str,
) -> (String, Option<String>) {
    let label = match state {
        "complete" | "completed" | "ready" | "idle" => Some("Ready"),
        "running" | "indexing" => Some("Indexing"),
        "error" | "failed" => Some("Needs attention"),
        "degraded" => Some("Degraded"),
        "unavailable" => Some("Unavailable"),
        "missing" => Some("Folder missing"),
        "stale" => Some("Indexing status stale"),
        "paused" => Some("Paused"),
        "waiting" => Some("Waiting"),
        "queued" => Some("Queued"),
        "unknown" => Some("State unknown"),
        _ => None,
    };
    match label {
        Some(label) => (translations::text(locale, label).into(), None),
        None => (
            translations::text(locale, "Other status").into(),
            Some(format!(
                "{}: {state}",
                translations::text(locale, "Reported status")
            )),
        ),
    }
}

fn project_path_field(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    label: &'static str,
    value: &mut String,
) {
    let label = ui.label(translations::text(locale, label));
    ui.add(
        egui::TextEdit::multiline(value)
            .desired_width(f32::INFINITY)
            .desired_rows(2)
            .hint_text(translations::text(locale, "One per line")),
    )
    .labelled_by(label.id);
}

fn project_path_pair(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    first: (&'static str, &mut String),
    second: (&'static str, &mut String),
) {
    if ui.available_width() >= 680.0 {
        ui.columns(2, |columns| {
            project_path_field(&mut columns[0], locale, first.0, first.1);
            project_path_field(&mut columns[1], locale, second.0, second.1);
        });
    } else {
        project_path_field(ui, locale, first.0, first.1);
        project_path_field(ui, locale, second.0, second.1);
    }
}

fn project_path_preview(root: &str) -> String {
    const MAX_CHARS: usize = 56;
    if root.chars().count() <= MAX_CHARS {
        return root.to_owned();
    }
    let separator = if root.contains('\\') { '\\' } else { '/' };
    let mut tail = root
        .trim_end_matches(['/', '\\'])
        .rsplit(['/', '\\'])
        .take(3)
        .collect::<Vec<_>>();
    tail.reverse();
    let tail = tail.join(&separator.to_string());
    let tail = tail
        .chars()
        .skip(tail.chars().count().saturating_sub(MAX_CHARS - 2))
        .collect::<String>();
    format!("…{separator}{tail}")
}

impl Desktop {
    pub(super) fn projects(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let locale = self.locale;
        if self.current() == "Project config" {
            self.project_configuration(ui, ctx);
            return;
        }
        if !self.repo.trim().is_empty()
            && !std::path::Path::new(&self.repo).is_dir()
            && self
                .response_error
                .as_ref()
                .is_some_and(|failure| failure.selected_project_unavailable_for(&self.repo))
        {
            let select_another = self.response_error.as_ref().is_some_and(|failure| {
                failure.render_project_unavailable(self.locale, ui, self.can_navigate())
            });
            if select_another {
                self.select_registered_project();
            }
            return;
        }
        self.project_library_toolbar(ui);
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Projects")
            .cloned();
        let Some(snapshot) = snapshot else {
            if self.inventory_prefetch_pending()
                || self.operations.iter().any(|operation| {
                    operation.scope_id == self.scope_id && operation.label == "Projects"
                })
            {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(translations::text(locale, "Loading your projects…"));
                });
            } else {
                theme::empty_state(
                    ui,
                    translations::text(locale, "Project list not loaded"),
                    translations::text(
                        locale,
                        "Load registered repositories or open a local folder.",
                    ),
                );
                if theme::primary_button(ui, translations::text(locale, "Load projects")).clicked()
                {
                    self.refresh(ctx);
                }
            }
            return;
        };
        if snapshot["success"] == false {
            theme::empty_state(
                ui,
                translations::text(locale, "Projects could not be loaded"),
                snapshot["error"].as_str().unwrap_or(translations::text(
                    locale,
                    "The Hub did not return the project inventory.",
                )),
            );
            if theme::primary_button(ui, translations::text(locale, "Try again")).clicked() {
                self.refresh(ctx);
            }
            return;
        }
        let Some(projects) = snapshot["projects"].as_array() else {
            theme::empty_state(
                ui,
                translations::text(locale, "Project inventory unavailable"),
                translations::text(
                    locale,
                    "The response did not include a project list. Try loading it again.",
                ),
            );
            if theme::primary_button(ui, translations::text(locale, "Reload projects")).clicked() {
                self.refresh(ctx);
            }
            return;
        };
        let status_stale =
            self.response_error.is_some() || records::preprocessing_status_stale(&snapshot);
        if !status_stale {
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique("registered_project_inventory"),
                    projects.clone(),
                );
            });
        }
        let running = projects
            .iter()
            .filter(|project| records::project_state(project) == "running")
            .count();
        let errors = projects
            .iter()
            .filter(|project| !status_stale && records::project_state(project) == "error")
            .count();
        let missing = projects
            .iter()
            .filter(|project| project_is_missing(project))
            .count();
        let compact = ui.available_width() < 360.0;
        let count_label = if projects.len() == 1 {
            "{projects} project loaded · {running} indexing · {errors} need attention"
        } else {
            "{projects} projects loaded · {running} indexing · {errors} need attention"
        };
        let summary = translations::text(locale, count_label)
            .replace("{projects}", &projects.len().to_string())
            .replace(
                "{running}",
                &if status_stale {
                    "—".into()
                } else {
                    running.to_string()
                },
            )
            .replace(
                "{errors}",
                &if status_stale {
                    "—".into()
                } else {
                    errors.to_string()
                },
            );
        let indexing = (snapshot["enabled"].as_bool(), snapshot["paused"].as_bool());
        ui.horizontal_wrapped(|ui| {
            if !compact || projects.is_empty() {
                ui.small(&summary);
            }
            if missing > 0
                && ui
                    .selectable_label(
                        self.project_status_filter == "missing",
                        format!(
                            "{} {missing} {}",
                            translations::text(locale, "Show"),
                            missing_folder_count_label(locale, missing)
                        ),
                    )
                    .clicked()
            {
                self.project_status_filter = if self.project_status_filter == "missing" {
                    "all".into()
                } else {
                    "missing".into()
                };
                self.project_page = 0;
            }
            if !compact || projects.is_empty() || indexing != (Some(true), Some(false)) {
                let (label, color) = match indexing {
                    (Some(false), _) => (
                        translations::text(locale, "Indexing disabled"),
                        theme::muted(ui),
                    ),
                    (Some(true), Some(true)) => (
                        translations::text(locale, "Indexing paused"),
                        ui.visuals().warn_fg_color,
                    ),
                    (Some(true), Some(false)) => (
                        translations::text(locale, "Indexing enabled"),
                        theme::status_color(ui, Some(true)),
                    ),
                    _ => (
                        translations::text(locale, "Indexing state unknown"),
                        theme::muted(ui),
                    ),
                };
                theme::badge(ui, label, color);
            }
        });
        if projects.is_empty() {
            theme::empty_state(
                ui,
                translations::text(locale, "No registered projects yet"),
                translations::text(locale, "Open a folder to use its plans, tasks and knowledge. Register it to index its files."),
            );
            if !self.repo.trim().is_empty()
                && theme::primary_button(
                    ui,
                    translations::text(locale, "Register selected project"),
                )
                .on_hover_text(&self.repo)
                .clicked()
            {
                self.confirm(
                    translations::text(locale, "Register selected project"),
                    request(
                        "project",
                        json!({"root":self.repo, "action":"register", "confirmed":true}),
                    ),
                );
            }
            return;
        }
        ui.add_space(3.0);
        let previous = (
            self.filter.clone(),
            self.project_status_filter.clone(),
            self.project_sort.clone(),
            self.project_group_worktrees,
        );
        ui.horizontal_wrapped(|ui| {
            let search_label = translations::text(locale, "Find project");
            let label = (!compact).then(|| ui.label(search_label));
            let width = (ui.available_width() - 138.0).clamp(100.0, 300.0);
            let search = ui.add(
                egui::TextEdit::singleline(&mut self.filter)
                    .hint_text(if compact {
                        search_label
                    } else {
                        translations::text(locale, "Name, path or activity…")
                    })
                    .desired_width(width),
            );
            if let Some(label) = label {
                search.labelled_by(label.id);
            } else {
                search.widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::TextInput, ui.is_enabled(), search_label)
                });
            }
            ui.menu_button(translations::text(locale, "Filters & sort"), |ui| {
                if compact {
                    ui.small(&summary);
                }
                egui::ComboBox::from_label(translations::text(locale, "Status"))
                    .selected_text(project_filter_label(locale, &self.project_status_filter))
                    .show_ui(ui, |ui| {
                        for value in [
                            "all",
                            "running",
                            "waiting",
                            "queued",
                            "error",
                            "missing",
                            "paused",
                            "degraded",
                            "unavailable",
                            "ready",
                            "unknown",
                        ] {
                            ui.selectable_value(
                                &mut self.project_status_filter,
                                value.to_owned(),
                                project_filter_label(locale, value),
                            );
                        }
                    });
                ui.label(translations::text(locale, "Sort projects"));
                for (value, label) in [
                    (
                        "priority",
                        translations::text(locale, "Operational priority"),
                    ),
                    ("name", translations::text(locale, "Name")),
                    ("progress", translations::text(locale, "Progress")),
                    ("recent", translations::text(locale, "Recent activity")),
                ] {
                    ui.selectable_value(&mut self.project_sort, value.to_owned(), label);
                }
                ui.separator();
                ui.checkbox(
                    &mut self.project_group_worktrees,
                    translations::text(locale, "Group worktrees"),
                );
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
        let visible_projects = projects
            .iter()
            .filter(|project| {
                self.project_status_filter == "all"
                    || (self.project_status_filter == "missing" && project_is_missing(project))
                    || (self.project_status_filter == "error"
                        && !status_stale
                        && records::project_state(project) == "error")
                    || (self.project_status_filter == "unknown"
                        && status_stale
                        && records::project_state(project) == "error")
                    || records::project_state(project) == self.project_status_filter
            })
            .cloned()
            .collect();
        let mut matching =
            records::group_project_rows(visible_projects, self.project_group_worktrees);
        matching.retain(|group| {
            if group.is_empty() {
                return false;
            }
            query.is_empty()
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
                })
        });
        records::sort_project_groups(&mut matching, &self.project_sort);
        let project_count: usize = matching.iter().map(Vec::len).sum();
        let group_count = matching.len();
        if group_count == 0 {
            ui.add_space(8.0);
            theme::empty_state(
                ui,
                translations::text(locale, "No matching projects"),
                translations::text(
                    locale,
                    "Try another name or path, or clear the current filters.",
                ),
            );
            if theme::quiet_button(ui, translations::text(locale, "Clear project filters"))
                .clicked()
            {
                self.filter.clear();
                self.project_status_filter = "all".into();
                self.project_page = 0;
            }
            return;
        }
        let page_count = group_count.saturating_sub(1) / PROJECT_PAGE_SIZE + 1;
        self.project_page = self.project_page.min(page_count - 1);
        let page_range =
            records::project_page_range(group_count, self.project_page, PROJECT_PAGE_SIZE);
        if project_count != projects.len() || page_count > 1 {
            ui.horizontal_wrapped(|ui| {
                ui.small(
                    translations::text(
                        locale,
                        if self.project_group_worktrees {
                            "Showing {start}–{end} of {count} matching repository groups"
                        } else {
                            "Showing {start}–{end} of {count} matching projects"
                        },
                    )
                    .replace("{start}", &(page_range.start + 1).to_string())
                    .replace("{end}", &page_range.end.to_string())
                    .replace("{count}", &group_count.to_string()),
                );
                if page_count > 1 {
                    if ui
                        .add_enabled(
                            self.project_page > 0,
                            egui::Button::new(translations::text(locale, "Previous page")),
                        )
                        .clicked()
                    {
                        self.project_page -= 1;
                    }
                    ui.small(format!(
                        "{} {} {} {page_count}",
                        translations::text(locale, "Page"),
                        self.project_page + 1,
                        translations::text(locale, "of")
                    ));
                    if ui
                        .add_enabled(
                            self.project_page + 1 < page_count,
                            egui::Button::new(translations::text(locale, "Next page")),
                        )
                        .clicked()
                    {
                        self.project_page += 1;
                    }
                }
            });
        }
        let page_groups = matching[page_range].to_vec();
        let page_projects = page_groups.into_iter().flatten().collect::<Vec<_>>();
        let (available_projects, missing_projects): (Vec<_>, Vec<_>) = page_projects
            .into_iter()
            .partition(|project| !project_is_missing(project));
        let mut page_groups =
            records::group_project_rows(available_projects, self.project_group_worktrees);
        let mut missing_groups =
            records::group_project_rows(missing_projects, self.project_group_worktrees);
        records::sort_project_groups(&mut page_groups, &self.project_sort);
        records::sort_project_groups(&mut missing_groups, &self.project_sort);
        ui.add_space(4.0);
        for group in &page_groups {
            render_project_group(self, ui, ctx, group, locale);
        }
        let missing_count = missing_groups.iter().map(Vec::len).sum::<usize>();
        if missing_count > 0 {
            egui::CollapsingHeader::new(format!(
                "{} · {missing_count}",
                translations::text(locale, "Missing folders")
            ))
            .id_salt("missing-project-roots")
            .default_open(self.project_status_filter == "missing" || missing_count <= 3)
            .show(ui, |ui| {
                let refresh_in_flight = self.inventory_prefetch_pending()
                    || self.operations.iter().any(|operation| {
                        operation.scope_id == self.scope_id && operation.label == "Projects"
                    });
                ui.label(translations::text(
                    locale,
                    if refresh_in_flight {
                        "Loading your projects…"
                    } else if status_stale {
                        "Reload projects to check the last reported missing folders."
                    } else {
                        "Restore the folders at their registered paths, then reload projects. If a folder moved, open its current location."
                    },
                ));
                if ui
                    .add_enabled_ui(!refresh_in_flight, |ui| {
                        theme::primary_button(ui, translations::text(locale, "Reload projects"))
                    })
                    .inner
                    .clicked()
                {
                    self.refresh(ctx);
                }
                for group in &missing_groups {
                    render_project_group(self, ui, ctx, group, locale);
                }
            });
        }
    }

    fn project_library_toolbar(&mut self, ui: &mut egui::Ui) {
        ui.horizontal_wrapped(|ui| {
            if theme::quiet_button(ui, translations::text(self.locale, "Open folder…")).clicked() {
                self.choose_repository();
            }
            ui.menu_button(translations::text(self.locale, "Indexing controls"), |ui| {
                ui.set_max_width(440.0);
                ui.label(theme::title(translations::text(self.locale, "Selected project"), 14.0));
                if self.repo.trim().is_empty() {
                    ui.small(translations::text(self.locale, "Choose a project to use these actions."));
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
                        let title = translations::text(self.locale, title);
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
                    if ui.button(translations::text(self.locale, "Unregister and purge project data")).clicked() {
                        self.confirm(
                            translations::text(self.locale, "Unregister and permanently purge selected project data"),
                            request(
                                "project",
                                json!({"root":self.repo, "action":"unregister", "purge_data":true, "confirmed":true}),
                            ),
                        );
                        ui.close();
                    }
                });
                ui.separator();
                ui.label(theme::title(translations::text(self.locale, "All projects"), 14.0));
                for (title, action) in [
                    ("Pause all", "pause"),
                    ("Resume all", "resume"),
                    ("Cleanup missing", "cleanup_deleted"),
                ] {
                    let title = translations::text(self.locale, title);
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
            theme::empty_state(ui, translations::text(self.locale, "Project path unavailable"), translations::text(self.locale, "The Hub did not report this project's path. Reload the inventory before opening it."));
            return;
        }
        let name = project["project"]
            .as_str()
            .filter(|name| !name.is_empty())
            .unwrap_or(translations::text(self.locale, "Project"));
        let reported_state = records::project_state(project);
        let status_stale = self.response_error.is_some()
            || self
                .snapshot
                .as_ref()
                .is_some_and(records::preprocessing_status_stale);
        let state = if status_stale {
            "stale"
        } else {
            reported_state
        };
        let phase = project["phase"]
            .as_str()
            .unwrap_or(translations::text(self.locale, "Phase not reported"));
        let progress = (!status_stale
            && project["phase_progress_measured"].as_bool() == Some(true))
        .then(|| project["overall_progress_pct"].as_f64())
        .flatten()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value));
        ui.push_id(&root, |ui| {
            theme::card(ui).inner_margin(9).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.spacing_mut().item_spacing.y = 5.0;
                ui.horizontal_wrapped(|ui| {
                    ui.label(theme::title(name, 15.0));
                    let (label, detail) = project_status_display(self.locale, state);
                    let badge = theme::badge(ui, &label, project_status_color(ui, state));
                    if let Some(detail) = detail {
                        badge.on_hover_text(detail);
                    }
                    if !status_stale && project["paused"] == true && state != "paused" {
                        theme::badge(
                            ui,
                            translations::text(self.locale, "Paused"),
                            ui.visuals().warn_fg_color,
                        );
                    }
                    if !status_stale && project["waiting"] == true && state != "waiting" {
                        theme::badge(
                            ui,
                            translations::text(self.locale, "Waiting"),
                            ui.visuals().warn_fg_color,
                        );
                    }
                    if root == self.repo {
                        theme::badge(
                            ui,
                            translations::text(self.locale, "Current"),
                            theme::accent(ui),
                        );
                    }
                });
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(project_path_preview(&root))
                            .size(12.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                )
                .on_hover_text(&root)
                .widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::Label,
                        ui.is_enabled(),
                        format!(
                            "{}: {root}",
                            translations::text(self.locale, "Project root")
                        ),
                    )
                });
                self.project_entry_actions(ui, ctx, project, name, &root);
                if let Some(progress) = progress {
                    ui.horizontal_wrapped(|ui| {
                        let (phase_label, detail) = preprocessing_phase_display(self.locale, phase);
                        let phase_response = ui.label(
                            egui::RichText::new(format!("{phase_label} · {progress:.0}%")).strong(),
                        );
                        if let Some(detail) = detail {
                            phase_response.on_hover_text(detail);
                        }
                        ui.add(
                            egui::ProgressBar::new(progress as f32 / 100.0)
                                .desired_width(ui.available_width())
                                .fill(project_status_color(ui, state)),
                        );
                    });
                } else if matches!(state, "running" | "indexing") {
                    ui.small(translations::text(
                        self.locale,
                        "Indexing is active; progress has not been reported yet.",
                    ));
                }
                if !status_stale {
                    if let Some((label, detail)) = records::project_current_detail(project) {
                        let text = if matches!(label, "" | "Waiting") {
                            detail.to_owned()
                        } else {
                            format!("{}: {detail}", translations::text(self.locale, label))
                        };
                        let color = match label {
                            "Waiting" => ui.visuals().warn_fg_color,
                            "Last indexing error" => ui.visuals().error_fg_color,
                            _ => theme::muted(ui),
                        };
                        ui.add(egui::Label::new(egui::RichText::new(text).color(color)).wrap());
                    }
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
        let compact = ui.available_width() < 340.0;
        ui.horizontal_wrapped(|ui| {
            let available = !project_is_missing(project);
            let status_stale = self.response_error.is_some()
                || self
                    .snapshot
                    .as_ref()
                    .is_some_and(records::preprocessing_status_stale);
            let can_select = available && self.can_navigate();
            let response = ui
                .add_enabled_ui(can_select, |ui| {
                    theme::primary_button(ui, translations::text(self.locale, "Open project"))
                })
                .inner
                .on_hover_text(root)
                .on_disabled_hover_text(translations::text(
                    self.locale,
                    if available {
                        "Resolve the open prompt before switching projects."
                    } else if status_stale {
                        "Folder was last reported missing. Refresh projects to check again."
                    } else {
                        "This registered folder is missing."
                    },
                ));
            response.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    can_select,
                    format!(
                        "{}: {name} — {root}",
                        translations::text(self.locale, "Open project")
                    ),
                )
            });
            if response.clicked() {
                self.open_project_view(ctx, root.to_owned(), "Overview");
            }
            let can_open_knowledge = available && self.can_navigate();
            let knowledge_label = translations::text(self.locale, "Project knowledge");
            let knowledge_button = if compact {
                translations::text(self.locale, "Knowledge")
            } else {
                knowledge_label
            };
            let knowledge = ui
                .add_enabled(
                    can_open_knowledge,
                    egui::Button::new(knowledge_button).frame(false),
                )
                .on_hover_text(root)
                .on_disabled_hover_text(translations::text(
                    self.locale,
                    if available {
                        "Resolve the open prompt before switching projects."
                    } else {
                        "This registered folder is missing."
                    },
                ));
            knowledge.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    can_open_knowledge,
                    format!("{knowledge_label}: {name} — {root}"),
                )
            });
            if knowledge.clicked() {
                self.open_project_view(ctx, root.to_owned(), "Knowledge");
            }
            ui.menu_button(translations::text(self.locale, "More"), |ui| {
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
                    if ui
                        .add_enabled(
                            can_select,
                            egui::Button::new(translations::text(self.locale, label)),
                        )
                        .on_disabled_hover_text(translations::text(
                            self.locale,
                            if available {
                                "Resolve the open prompt before switching projects."
                            } else {
                                "This registered folder is missing."
                            },
                        ))
                        .clicked()
                    {
                        self.open_project_view(ctx, root.into(), target);
                        ui.close();
                    }
                }
                ui.separator();
                ui.menu_button(translations::text(self.locale, "Indexing details"), |ui| {
                    ui.set_max_width(480.0);
                    if self.response_error.is_some()
                        || self
                            .snapshot
                            .as_ref()
                            .is_some_and(records::preprocessing_status_stale)
                    {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            translations::text(self.locale, "Indexing status stale"),
                        );
                    }
                    egui::ScrollArea::vertical()
                        .max_height(280.0)
                        .show(ui, |ui| {
                            ui.add(
                                egui::Label::new(format!(
                                    "{}: {root}",
                                    translations::text(self.locale, "Project root")
                                ))
                                .wrap(),
                            );
                            for (label, key) in [
                                ("Phase", "phase"),
                                ("Files", "files"),
                                ("File summaries", "file_cards"),
                                ("Hashed files", "hashed_files"),
                                ("Searchable files", "rag_indexed_files"),
                                ("Search chunks", "rag_chunks"),
                                ("Speed", "speed_str"),
                                ("Time remaining", "eta_str"),
                                ("Progress age (seconds)", "progress_age_seconds"),
                                ("Last completed (timestamp)", "last_complete_at"),
                            ] {
                                let value = if project[key].is_null() {
                                    translations::text(self.locale, "Not reported").into()
                                } else {
                                    records::display(&project[key])
                                };
                                ui.add(
                                    egui::Label::new(format!(
                                        "{}: {value}",
                                        translations::text(self.locale, label)
                                    ))
                                    .wrap(),
                                );
                            }
                            if let Some(branch) =
                                project["branch"].as_str().filter(|v| !v.is_empty())
                            {
                                ui.label(format!(
                                    "{}: {branch}",
                                    translations::text(self.locale, "Branch")
                                ));
                            }
                            if project["is_worktree"] == true {
                                ui.label(translations::text(self.locale, "Worktree"));
                            }
                            if let Some(common_dir) = project["git_common_dir"]
                                .as_str()
                                .filter(|value| !value.is_empty())
                            {
                                ui.add(
                                    egui::Label::new(format!(
                                        "{}: {common_dir}",
                                        translations::text(self.locale, "Repository directory")
                                    ))
                                    .wrap(),
                                );
                            }
                            if let Some(indexes) = project["external_indexes"].as_object() {
                                for (index, item) in indexes {
                                    let (status, detail) = item["status"]
                                        .as_str()
                                        .map(|state| project_status_display(self.locale, state))
                                        .unwrap_or_else(|| {
                                            (
                                                translations::text(self.locale, "Not reported")
                                                    .into(),
                                                None,
                                            )
                                        });
                                    let response = ui.label(format!("{index}: {status}"));
                                    if let Some(detail) = detail {
                                        response.on_hover_text(detail);
                                    }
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
                    |ui| {
                        theme::primary_button(
                            ui,
                            translations::text(self.locale, "Save project settings"),
                        )
                    },
                )
                .inner
                .clicked()
            {
                self.confirm(
                    &format!(
                        "{}: {}",
                        translations::text(self.locale, "Update .local-ai.toml"),
                        self.repo
                    ),
                    project_config_update_request(&self.repo, &self.project_config_revision, patch),
                );
            }
            ui.small(if dirty {
                translations::text(self.locale, "Unsaved changes")
            } else {
                translations::text(self.locale, "No changes to save")
            });
            if dirty
                && theme::quiet_button(
                    ui,
                    translations::text(self.locale, "Discard changes and reload"),
                )
                .clicked()
            {
                self.project_config_baseline = None;
                self.project_config_revision.clear();
                self.refresh(ctx);
            }
        });
        if self.project_config_revision.is_empty() && dirty {
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Your edits are kept, but the saved revision could not be confirmed. Review or copy them before reloading."));
        }
        ui.small(translations::text(
            self.locale,
            "Saving opens a review of the changed settings.",
        ));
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
                        || translations::text(self.locale, "Sources not reported").into(),
                        |sources| format!(
                            "{} {}",
                            sources.len(),
                            translations::text(self.locale, "configuration sources")
                        ),
                    ),
                ));
            } else {
                ui.colored_label(
                    egui::Color32::LIGHT_RED,
                    snapshot["error"].as_str().unwrap_or(translations::text(
                        self.locale,
                        "Project configuration unavailable",
                    )),
                );
            }
        }
        if let Some(baseline) = self.project_config_baseline.clone() {
            self.project_config_actions(ui, ctx, &baseline);
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Indexing scope"),
                    translations::text(self.locale, "Use repository-relative paths, one per line."),
                );
                project_path_pair(
                    ui,
                    self.locale,
                    ("Excluded paths", &mut self.project_config_exclude_paths),
                    (
                        "Always include",
                        &mut self.project_config_force_include_paths,
                    ),
                );
                ui.add_space(4.0);
                ui.label(translations::text(self.locale, "Skip these indexing steps"));
                ui.horizontal_wrapped(|ui| {
                    for (index, phase) in ["Search index", "Call graph", "Module summaries"]
                        .iter()
                        .enumerate()
                    {
                        ui.checkbox(
                            &mut self.project_config_skip_phases[index],
                            translations::text(self.locale, phase),
                        );
                    }
                });
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Model & context"),
                    translations::text(
                        self.locale,
                        "Keep the right model profile and project entry points together.",
                    ),
                );
                egui::ComboBox::from_label(translations::text(self.locale, "Model profile"))
                    .selected_text(translations::model_profile_label(
                        self.locale,
                        &self.project_config_model_profile,
                    ))
                    .show_ui(ui, |ui| {
                        for profile in ["integrated", "balanced", "medium", "high", "max"] {
                            ui.selectable_value(
                                &mut self.project_config_model_profile,
                                profile.to_owned(),
                                translations::model_profile_label(self.locale, profile),
                            );
                        }
                    });
                project_path_pair(
                    ui,
                    self.locale,
                    ("Entry points", &mut self.project_config_entry_points),
                    ("Pinned context", &mut self.project_config_pinned_context),
                );
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "File handling"),
                    translations::text(self.locale, "Control file types and optional size limits."),
                );
                project_path_pair(
                    ui,
                    self.locale,
                    ("Text extensions", &mut self.project_config_text_extensions),
                    (
                        "Binary extensions",
                        &mut self.project_config_binary_extensions,
                    ),
                );
                ui.checkbox(
                    &mut self.project_config_max_file_size_enabled,
                    translations::text(self.locale, "Limit maximum file size"),
                );
                if self.project_config_max_file_size_enabled {
                    let label =
                        ui.label(translations::text(self.locale, "Maximum file size (bytes)"));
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
                translations::text(self.locale, "Load this project’s settings"),
                translations::text(
                    self.locale,
                    "Review indexing, model and file preferences before making changes.",
                ),
            );
            if theme::primary_button(ui, translations::text(self.locale, "Load project settings"))
                .clicked()
            {
                self.refresh(ctx);
            }
        }
    }
}

fn project_is_missing(project: &Value) -> bool {
    project["root_available"] == false
        || project["status"].as_str() == Some("missing")
        || records::project_state(project) == "missing"
}

fn render_project_group(
    app: &mut Desktop,
    ui: &mut egui::Ui,
    ctx: &egui::Context,
    group: &[Value],
    locale: crate::settings::Locale,
) {
    if group.len() > 1 {
        let name = group[0]["project"]
            .as_str()
            .unwrap_or(translations::text(locale, "Repository"));
        let identity = group[0]["git_common_dir"]
            .as_str()
            .or_else(|| group[0]["canonical_root"].as_str())
            .or_else(|| group[0]["root"].as_str())
            .unwrap_or("unknown");
        egui::CollapsingHeader::new(format!(
            "{name} · {} {}",
            group.len(),
            translations::text(locale, "related folders")
        ))
        .id_salt(identity)
        .show(ui, |ui| {
            for project in group {
                app.project_entry(ui, ctx, project);
            }
        })
        .header_response
        .on_hover_text(identity);
    } else if let Some(project) = group.first() {
        app.project_entry(ui, ctx, project);
    }
}

fn preprocessing_phase_display(
    locale: crate::settings::Locale,
    phase: &str,
) -> (String, Option<String>) {
    let label = match phase {
        "inventory" => Some("Inventory"),
        "hash" => Some("File hashing"),
        "code_index" => Some("Code indexing"),
        "deterministic" => Some("Deterministic processing"),
        "lexical" => Some("Lexical indexing"),
        "rag" => Some("RAG indexing"),
        "files" => Some("File processing"),
        "serena" | "serena_optional" => Some("Optional Serena integration"),
        "modules" => Some("Module summaries"),
        "project" => Some("Project summary"),
        "hot_queries" => Some("Hot queries"),
        "file_card_enrichment" => Some("File card enrichment"),
        "diagnostics" => Some("Diagnostics"),
        "complete" => Some("Complete"),
        _ => None,
    };
    match label {
        Some(label) => (translations::text(locale, label).into(), None),
        None => (
            translations::text(locale, "Other phase").into(),
            Some(format!(
                "{}: {phase}",
                translations::text(locale, "Reported phase")
            )),
        ),
    }
}

fn project_filter_label(locale: crate::settings::Locale, value: &str) -> &'static str {
    match value {
        "running" => translations::text(locale, "Indexing"),
        "waiting" => translations::text(locale, "Waiting"),
        "error" => translations::text(locale, "Needs attention"),
        "missing" => translations::text(locale, "Folder missing"),
        "paused" => translations::text(locale, "Paused"),
        "degraded" => translations::text(locale, "Degraded"),
        "unavailable" => translations::text(locale, "Unavailable"),
        "ready" => translations::text(locale, "Ready"),
        "queued" => translations::text(locale, "Queued"),
        "unknown" => translations::text(locale, "State unknown"),
        _ => translations::text(locale, "All states"),
    }
}

#[cfg(test)]
mod project_context_tests {
    use super::*;

    #[test]
    fn missing_folder_summary_uses_czech_plural_forms() {
        assert_eq!(
            missing_folder_count_label(crate::settings::Locale::Czech, 1),
            "chybějící složku"
        );
        for count in [2, 3, 4] {
            assert_eq!(
                missing_folder_count_label(crate::settings::Locale::Czech, count),
                "chybějící složky"
            );
        }
        assert_eq!(
            missing_folder_count_label(crate::settings::Locale::Czech, 5),
            "chybějících složek"
        );
        assert_eq!(
            missing_folder_count_label(crate::settings::Locale::English, 2),
            "missing folders"
        );
    }

    #[test]
    fn project_status_labels_localize_known_states_and_keep_unknown_values_in_details() {
        assert_eq!(
            project_status_display(crate::settings::Locale::English, "indexing"),
            ("Indexing".to_owned(), None)
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "failed"),
            ("Vyžaduje pozornost".to_owned(), None)
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "unavailable"),
            ("Nedostupné".to_owned(), None)
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "degraded"),
            ("Degradováno".to_owned(), None)
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::English, "unavailable"),
            "Unavailable"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::Czech, "degraded"),
            "Degradováno"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::English, "queued"),
            "Queued"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::Czech, "queued"),
            "Ve frontě"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::English, "unknown"),
            "State unknown"
        );
        assert_eq!(
            project_filter_label(crate::settings::Locale::Czech, "unknown"),
            "Neznámý stav"
        );
        assert_eq!(
            project_status_display(crate::settings::Locale::Czech, "future_state"),
            (
                "Jiný stav".to_owned(),
                Some("Nahlášený stav: future_state".to_owned())
            )
        );
    }

    #[test]
    fn preprocessing_phase_labels_are_localized_and_unknown_phases_remain_visible() {
        let phases = [
            ("inventory", "Inventory", "Inventář"),
            ("hash", "File hashing", "Hašování souborů"),
            ("code_index", "Code indexing", "Indexování kódu"),
            (
                "deterministic",
                "Deterministic processing",
                "Deterministické zpracování",
            ),
            ("lexical", "Lexical indexing", "Lexikální indexování"),
            ("rag", "RAG indexing", "Indexování RAG"),
            ("files", "File processing", "Zpracování souborů"),
            (
                "serena_optional",
                "Optional Serena integration",
                "Volitelná integrace Serena",
            ),
            (
                "serena",
                "Optional Serena integration",
                "Volitelná integrace Serena",
            ),
            ("modules", "Module summaries", "Souhrny modulů"),
            ("project", "Project summary", "Souhrn projektu"),
            ("hot_queries", "Hot queries", "Často používané dotazy"),
            (
                "file_card_enrichment",
                "File card enrichment",
                "Obohacení karet souborů",
            ),
            ("diagnostics", "Diagnostics", "Diagnostika"),
            ("complete", "Complete", "Dokončeno"),
        ];
        for (phase, english, czech) in phases {
            assert_eq!(
                preprocessing_phase_display(crate::settings::Locale::English, phase),
                (english.to_owned(), None)
            );
            assert_eq!(
                preprocessing_phase_display(crate::settings::Locale::Czech, phase),
                (czech.to_owned(), None)
            );
        }
        assert_eq!(
            preprocessing_phase_display(crate::settings::Locale::Czech, "future_phase"),
            (
                "Jiná fáze".to_owned(),
                Some("Nahlášená fáze: future_phase".to_owned())
            )
        );
    }

    #[test]
    fn index_inventory_has_one_control_and_preserves_the_selected_scope() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let mut inventory_buttons = tree.nodes.iter().filter(|(_, node)| {
            node.role() == egui::accesskit::Role::Button && node.label() == Some("Index inventory")
        });
        let bounds = inventory_buttons
            .next()
            .and_then(|(_, node)| node.bounds())
            .expect("Index inventory button is accessible");
        assert!(inventory_buttons.next().is_none());
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                true,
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

        assert_eq!(app.current(), "Search workspaces");
        assert_eq!(app.repo, "/repo/current");
        let request = app.inventory_request("Search workspaces", true);
        assert_eq!(request.payload["args"]["root"], "/repo/current");
        assert!(app
            .operations
            .iter()
            .any(|operation| { operation.label == "Search workspaces" }));
    }

    #[test]
    fn empty_project_library_hides_filters_and_reports_indexing_disabled() {
        let mut app = fixture();
        app.snapshot =
            Some(json!({"success": true, "projects": [], "enabled": false, "paused": false}));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let _ = frame(&mut app, &ctx, egui::vec2(800.0, 500.0), true, vec![]);
        let output = frame(&mut app, &ctx, egui::vec2(800.0, 500.0), true, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Indexing disabled"));
        assert!(!labels.contains(&"Active"));
        assert!(!labels.contains(&"Find project"));
    }

    #[test]
    fn single_missing_project_uses_singular_folder_label() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["status"] = json!("missing");
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);

        assert!(output.shapes.iter().any(|clipped| matches!(
            &clipped.shape,
            egui::Shape::Text(text) if text.galley.job.text == "Show 1 missing folder"
        )));
    }

    #[test]
    fn missing_folder_summary_toggles_filter_and_resets_paging() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["root_available"] = json!(false);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let mut output = frame(&mut app, &ctx, size, true, vec![]);
        app.project_page = 4;

        for expected_filter in ["missing", "all"] {
            let tree = output
                .platform_output
                .accesskit_update
                .as_ref()
                .expect("Projects screen exposes accessible controls");
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| node.label() == Some("Show 1 missing folder"))
                .and_then(|(_, node)| node.bounds())
                .expect("Missing-folder summary is accessible");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let _ = frame(
                &mut app,
                &ctx,
                size,
                true,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed: true,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
            output = frame(
                &mut app,
                &ctx,
                size,
                true,
                vec![egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
            assert_eq!(app.project_status_filter, expected_filter);
            assert_eq!(app.project_page, 0);
        }
    }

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
                {"project":"Shared","root":"/repo/alpha/shared","status":"running","phase":"files","phase_progress_measured":true,"overall_progress_pct":40.0,"files":20,"file_cards":8,"rag_indexed_files":8,"rag_chunks":47},
                {"project":"Shared","root":"/repo/beta/shared","status":"complete","phase":"complete","files":12,"file_cards":12,"rag_indexed_files":12}
            ]}),
        );
        app
    }

    #[test]
    fn selected_project_missing_shows_recovery_action_and_preserves_error_details() {
        let mut app = fixture();
        app.repo = "/nonexistent-project-ui-test-root".into();
        app.response_error = Some(feedback::Failure::new(
            "Knowledge catalog",
            "[WinError 3] The system cannot find the path specified: '/nonexistent-project-ui-test-root'",
        ));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let output = frame(&mut app, &ctx, egui::vec2(390.0, 700.0), false, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Selected project unavailable"));
        assert!(labels.contains(&"Select another project"));
        assert!(labels.contains(&"Error details"));
        assert!(!labels.contains(&"Index inventory"));
        assert!(app
            .response_error
            .as_ref()
            .unwrap()
            .selected_project_unavailable_for(&app.repo),);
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

    fn click_project_button(app: &mut Desktop, ctx: &egui::Context, size: egui::Vec2, label: &str) {
        let _ = frame(app, ctx, size, false, vec![]);
        let output = frame(app, ctx, size, false, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing project action {label}"));
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                app,
                ctx,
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
    }

    #[test]
    fn cleanup_missing_is_accessible_and_waits_for_confirmation() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 700.0);

        click_project_button(&mut app, &ctx, size, "Indexing controls");
        click_project_button(&mut app, &ctx, size, "Cleanup missing");

        let pending = app
            .pending
            .as_ref()
            .expect("Cleanup must request confirmation");
        assert_eq!(pending.label, "Cleanup missing");
        assert_eq!(
            pending.payload,
            json!({
                "op":"global_preprocess",
                "args":{"action":"cleanup_deleted", "confirmed":true}
            })
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn compact_project_library_keeps_first_workspace_action_and_path_visible() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["files"] = json!(1);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        for label in [
            "Index inventory",
            "Open project: Shared — /repo/alpha/shared",
            "Project knowledge: Shared — /repo/alpha/shared",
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
        assert!(output.shapes.iter().any(|clipped| {
            matches!(&clipped.shape, egui::Shape::Text(text)
                if text.galley.job.text == "File processing · 40%"
                    && clipped.clip_rect.contains_rect(text.galley.rect.translate(text.pos.to_vec2())))
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn narrow_project_card_keeps_identity_status_and_primary_actions_accessible() {
        let mut app = fixture();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(390.0, 700.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.value().or_else(|| node.label()) == Some("Indexing")));

        for label in [
            "Open project: Shared — /repo/alpha/shared",
            "Project knowledge: Shared — /repo/alpha/shared",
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
                bounds.x0 >= 0.0 && bounds.x1 <= 390.0 && bounds.y1 <= 700.0,
                "Project action must remain visible at 390px: {label} {bounds:?}"
            );
        }
        let text_top = |expected: &str| {
            output
                .shapes
                .iter()
                .filter_map(|clipped| match &clipped.shape {
                    egui::Shape::Text(text) if text.galley.job.text == expected => Some(f64::from(
                        text.galley.rect.translate(text.pos.to_vec2()).top(),
                    )),
                    _ => None,
                })
                .min_by(f64::total_cmp)
                .unwrap_or_else(|| panic!("Missing painted text {expected}"))
        };
        let button_top = |label: &str| {
            tree.nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .map(|bounds| bounds.y0)
                .unwrap_or_else(|| panic!("Missing button {label}"))
        };
        let name_top = text_top("Shared");
        let status_top = text_top("Indexing");
        let path_top = text_top("/repo/alpha/shared");
        let open_top = button_top("Open project: Shared — /repo/alpha/shared");
        let knowledge_top = button_top("Project knowledge: Shared — /repo/alpha/shared");
        assert!(name_top <= status_top, "Name must lead status row");
        assert!(status_top < path_top, "Path must follow project status");
        assert!(
            path_top < open_top,
            "Primary action must follow project identity"
        );
        assert!(
            open_top <= knowledge_top,
            "Open action must lead secondary knowledge action"
        );
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.value().or_else(|| node.label()) == Some("Project root: /repo/alpha/shared")
        }));
        assert!(output.shapes.iter().any(|clipped| {
            matches!(&clipped.shape, egui::Shape::Text(text)
                if text.galley.job.text == "/repo/alpha/shared"
                    && clipped.clip_rect.contains_rect(text.galley.rect.translate(text.pos.to_vec2())))
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn missing_project_remains_visible_without_enabling_workspace_navigation() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["root_available"] = json!(false);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 500.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label() == Some("Open project: Shared — /repo/alpha/shared") && node.is_disabled()
        }));
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value()) == Some("Folder missing")
            }),
            "Missing-folder status is absent from the accessible tree: {:?}",
            tree.nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>()
        );
    }

    #[test]
    fn missing_project_reload_is_accessible_deduplicated_and_restores_open_action() {
        let mut app = fixture();
        app.snapshot.as_mut().unwrap()["projects"][0]["root_available"] = json!(false);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 720.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let reload = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Reload projects")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Missing projects expose an accessible reload action");
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Restore the folders at their registered paths, then reload projects. If a folder moved, open its current location.")
        }));
        let pos = egui::pos2(
            ((reload.x0 + reload.x1) / 2.0) as f32,
            ((reload.y0 + reload.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                true,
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
        assert_eq!(
            app.operations
                .iter()
                .filter(|operation| operation.label == "Projects")
                .count(),
            1,
            "Reload submits one Projects inventory request"
        );

        // The real worker can finish before the next frame. Control the reply
        // so the loading and recovery states each render at least once.
        let operation = app
            .operations
            .iter_mut()
            .find(|operation| operation.label == "Projects")
            .unwrap();
        let (sender, receiver) = std::sync::mpsc::channel();
        operation.receiver = receiver;
        let request_id = operation.request_id;
        let scope_id = operation.scope_id;

        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Reload projects")
                && node.is_disabled()
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Loading your projects…")
        }));

        let mut recovered = app.snapshot.clone().unwrap();
        recovered["projects"][0]["root_available"] = json!(true);
        sender
            .send(crate::Completed {
                request_id,
                scope_id,
                view_id: app.view_id,
                label: "Projects".into(),
                result: Ok(recovered),
                probe: false,
                live: false,
            })
            .unwrap();
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Open project: Shared — /repo/alpha/shared")
                && !node.is_disabled()
        }));
    }

    #[test]
    fn missing_roots_are_separated_and_large_missing_section_starts_collapsed() {
        let mut app = fixture();
        let projects = app.snapshot.as_mut().unwrap()["projects"]
            .as_array_mut()
            .unwrap();
        projects[0]["root_available"] = json!(false);
        projects[1]["root_available"] = json!(false);
        for index in 0..3 {
            let mut project = projects[0].clone();
            project["root"] = json!(format!("/repo/missing-{index}"));
            projects.push(project);
        }
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(800.0, 700.0);
        let _ = frame(&mut app, &ctx, size, true, vec![]);
        let output = frame(&mut app, &ctx, size, true, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| { node.label() == Some("Missing folders · 5") }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label() == Some("Open project: Shared — /repo/alpha/shared")
        }));
    }

    #[test]
    fn project_groups_use_repository_identity_and_never_project_name_alone() {
        let groups = records::group_project_rows(
            vec![
                json!({"project":"Shared", "root":"/repo/one"}),
                json!({"project":"Shared", "root":"/repo/two"}),
                json!({"project":"Other", "root":"/worktrees/feature", "git_common_dir":"/repo/.git"}),
                json!({"project":"Different display name", "root":"/repo", "git_common_dir":"/repo/.git"}),
            ],
            true,
        );
        let mut sizes = groups.iter().map(Vec::len).collect::<Vec<_>>();
        sizes.sort_unstable();
        assert_eq!(sizes, [1, 1, 2]);
    }

    #[test]
    fn canonical_group_pagination_keeps_all_seventy_two_roots_on_one_page() {
        let projects = (0..72)
            .map(|index| {
                json!({
                    "project":"Hub",
                    "root":format!("/worktrees/hub-{index}"),
                    "git_common_dir":"/hub/.git",
                    "is_worktree":true,
                    "root_available":true
                })
            })
            .collect();
        let groups = records::group_project_rows(projects, true);
        let page_range = records::project_page_range(groups.len(), 0, PROJECT_PAGE_SIZE);
        let page_roots = groups[page_range].iter().map(Vec::len).sum::<usize>();
        assert_eq!(groups.len(), 1);
        assert_eq!(page_roots, 72);
    }

    #[test]
    fn explicit_missing_status_is_classified_as_missing_even_when_root_is_available() {
        assert!(project_is_missing(
            &json!({"root_available":true, "status":"missing"})
        ));
        assert!(project_is_missing(
            &json!({"root_available":false, "status":"ready"})
        ));
        assert!(!project_is_missing(
            &json!({"root_available":true, "status":"ready"})
        ));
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
                        .is_some_and(|label| label.starts_with("Open project: Shared — "))
            })
            .collect::<Vec<_>>();
        assert_eq!(buttons.len(), 2);
        assert_ne!(
            buttons[0].0, buttons[1].0,
            "Project roots must provide distinct widget identities"
        );
        let bounds = buttons
            .iter()
            .find(|(_, node)| node.label() == Some("Open project: Shared — /repo/beta/shared"))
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
    fn long_unicode_windows_project_path_is_compact_but_keeps_exact_identity() {
        let mut app = fixture();
        let root = r"C:\Users\FixtureUser\资料\非常長いプロジェクト名\nested-checkout-location-name\Répô\東京\repo";
        app.snapshot.as_mut().unwrap()["projects"][0]["root"] = json!(root);
        let preview = project_path_preview(root);
        assert!(preview.starts_with("…\\"));
        assert!(preview.chars().count() <= 56);
        assert!(preview.ends_with("Répô\\東京\\repo"));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let size = egui::vec2(1000.0, 900.0);
        let _ = frame(&mut app, &ctx, size, false, vec![]);
        let output = frame(&mut app, &ctx, size, false, vec![]);
        assert!(output.shapes.iter().any(|clipped| matches!(
            &clipped.shape,
            egui::Shape::Text(text) if text.galley.job.text == preview
        )));
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(format!("Open project: Shared — {root}").as_str())
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Open project action retains the exact root identity");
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
        assert_eq!(app.repo, root);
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
