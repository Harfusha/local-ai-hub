use super::super::*;
#[path = "i18n/transfers.rs"]
mod translations;

#[derive(Debug, PartialEq)]
enum ExportIndexState {
    NoProject,
    Unknown,
    Unregistered,
    Stale,
    MissingFolder,
    Complete,
    Partial,
    NeedsAttention,
}

struct ExportIndex<'a> {
    state: ExportIndexState,
    project: Option<&'a Value>,
}

fn export_index<'a>(root: &str, snapshot: Option<&'a Value>) -> ExportIndex<'a> {
    let unavailable = |state| ExportIndex {
        state,
        project: None,
    };
    if root.trim().is_empty() {
        return unavailable(ExportIndexState::NoProject);
    }
    let Some(snapshot) = snapshot.filter(|value| {
        value["success"] == true && value["outcome_unknown"] != true && value["hub_online"] != false
    }) else {
        return unavailable(ExportIndexState::Unknown);
    };
    let Some(projects) = snapshot["projects"].as_array() else {
        return unavailable(ExportIndexState::Unknown);
    };
    // The bridge resolves typed relative paths and symlinks before its scoped
    // read. Accept that spelling only for the exact selected path that issued
    // the read, without doing filesystem work on the UI thread.
    let expected_root = match snapshot.get("desktop_project_scope") {
        Some(scope) if scope["selected_root"].as_str() == Some(root) => {
            let Some(resolved) = scope["resolved_root"]
                .as_str()
                .filter(|value| !value.is_empty())
            else {
                return unavailable(ExportIndexState::Unknown);
            };
            resolved
        }
        Some(_) => return unavailable(ExportIndexState::Unknown),
        None => root,
    };
    let stale = records::preprocessing_status_stale(snapshot) || snapshot["stale"] == true;
    if projects.is_empty() {
        return unavailable(if stale {
            ExportIndexState::Stale
        } else {
            ExportIndexState::Unregistered
        });
    }
    // Do not substitute another checkout's inventory, including a sibling
    // worktree in the same Git repository. Path equality preserves POSIX
    // backslashes while accepting ordinary trailing path separators.
    let mut matching = projects.iter().filter(|project| {
        project["root"]
            .as_str()
            .is_some_and(|value| std::path::Path::new(value) == std::path::Path::new(expected_root))
    });
    let Some(project) = matching.next().filter(|_| matching.next().is_none()) else {
        return unavailable(ExportIndexState::Unknown);
    };
    let state = if stale || project["stale"] == true {
        ExportIndexState::Stale
    } else {
        match crate::records::project_state(project) {
            "missing" => ExportIndexState::MissingFolder,
            "error" => ExportIndexState::NeedsAttention,
            "queued" | "running" | "waiting" | "paused" | "degraded" => ExportIndexState::Partial,
            "ready" => ExportIndexState::Complete,
            _ => ExportIndexState::Unknown,
        }
    };
    ExportIndex {
        state,
        project: Some(project),
    }
}

fn export_count(project: &Value, key: &str, locale: crate::settings::Locale) -> String {
    project[key]
        .as_u64()
        .map(|count| count.to_string())
        .unwrap_or_else(|| translations::text(locale, "Not reported").into())
}

fn export_progress(project: &Value) -> Option<f32> {
    (project["phase_progress_measured"] == true)
        .then(|| project["overall_progress_pct"].as_f64())
        .flatten()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value))
        .map(|value| value as f32)
}

fn render_export_index(
    ui: &mut egui::Ui,
    index: &ExportIndex<'_>,
    snapshot: Option<&Value>,
    locale: crate::settings::Locale,
) {
    let (label, detail) = match index.state {
        ExportIndexState::NoProject => (
            "Choose a project",
            "Select the folder whose indexed data you want to export.",
        ),
        ExportIndexState::Unknown => (
            "Index status unavailable",
            "Refresh the index status to review the selected project's data before exporting.",
        ),
        ExportIndexState::Unregistered => (
            "No registered index",
            "The Hub did not report a registered index for this folder. Open project indexing to review or register it.",
        ),
        ExportIndexState::Stale => (
            "Index status needs a refresh",
            "These are previous observations. Refresh before using them to judge index completeness.",
        ),
        ExportIndexState::MissingFolder => (
            "Project folder missing",
            "The folder was unavailable at the last check. Export will validate the selected folder again.",
        ),
        ExportIndexState::Complete => (
            "Indexing complete",
            "The last reported indexing pass is complete. Export includes the portable data available when it runs.",
        ),
        ExportIndexState::Partial => (
            "Partial index",
            "Indexing is incomplete. You can export the currently available data or wait for indexing to finish.",
        ),
        ExportIndexState::NeedsAttention => (
            "Indexing needs attention",
            "The last indexing attempt reported an error. Existing indexed data can still be exported.",
        ),
    };
    let color = match index.state {
        ExportIndexState::Complete => theme::status_color(ui, Some(true)),
        ExportIndexState::NeedsAttention | ExportIndexState::MissingFolder => {
            ui.visuals().error_fg_color
        }
        ExportIndexState::Partial | ExportIndexState::Stale => ui.visuals().warn_fg_color,
        _ => theme::muted(ui),
    };
    ui.horizontal_wrapped(|ui| {
        theme::badge(ui, translations::text(locale, label), color);
        if matches!(
            index.state,
            ExportIndexState::Stale | ExportIndexState::Unknown
        ) {
            return;
        }
        if snapshot.is_some_and(|value| value["enabled"] == false) {
            theme::badge(
                ui,
                translations::text(locale, "Indexing disabled"),
                theme::muted(ui),
            );
        } else if snapshot.is_some_and(|value| value["paused"] == true) {
            theme::badge(
                ui,
                translations::text(locale, "Indexing paused"),
                ui.visuals().warn_fg_color,
            );
        } else if let Some(project) = index.project {
            let state = match records::project_state(project) {
                "paused" => Some(translations::text(locale, "Indexing paused")),
                "waiting" => Some(translations::text(locale, "Waiting to index")),
                "queued" => Some(translations::text(locale, "Queued to index")),
                "running" => Some(translations::text(locale, "Indexing in progress")),
                _ => None,
            };
            if let Some(state) = state {
                theme::badge(ui, state, theme::muted(ui));
            }
        }
    });
    ui.add(
        egui::Label::new(
            egui::RichText::new(translations::text(locale, detail))
                .size(12.0)
                .color(theme::muted(ui)),
        )
        .wrap(),
    );
    let Some(project) = index.project else { return };
    ui.add_space(6.0);
    let metrics = [
        (
            translations::text(locale, "File references"),
            "files",
            translations::text(locale, "Files recorded for this project."),
        ),
        (
            translations::text(locale, "File cards"),
            "file_cards",
            translations::text(locale, "Files with a stored content card."),
        ),
        (
            translations::text(locale, "Processed search files"),
            "rag_files",
            translations::text(locale, "Project files recorded as processed for search."),
        ),
        (
            translations::text(locale, "Search chunks"),
            "rag_chunks",
            translations::text(locale, "Stored chunks in this project's search workspace."),
        ),
    ];
    let columns = if ui.available_width() >= 580.0 { 4 } else { 2 };
    for row in metrics.chunks(columns) {
        ui.columns(columns, |uis| {
            for (ui, (label, key, description)) in uis.iter_mut().zip(row) {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(*label)
                            .size(11.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                )
                .on_hover_text(translations::text(locale, description));
                ui.add(
                    egui::Label::new(theme::title(export_count(project, key, locale), 18.0)).wrap(),
                );
            }
        });
    }
    if let Some(progress) = export_progress(project) {
        ui.add_space(4.0);
        ui.small(format!(
            "{} · {progress:.0}%",
            translations::text(locale, "Last observed index progress")
        ));
        ui.add(
            egui::ProgressBar::new(progress / 100.0)
                .desired_width(ui.available_width())
                .desired_height(8.0)
                .fill(color),
        );
    }
    let explanation = (index.state != ExportIndexState::Stale)
        .then(|| crate::records::project_current_detail(project))
        .flatten()
        .map(|(_, detail)| detail);
    if let Some(explanation) = explanation {
        let text: String = explanation.chars().take(320).collect();
        ui.add(
            egui::Label::new(egui::RichText::new(text).size(12.0).color(theme::muted(ui))).wrap(),
        );
    }
}

impl Desktop {
    pub(super) fn transfers(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let project_selected = !self.repo.trim().is_empty();
        ui.horizontal_wrapped(|ui| {
            if project_selected {
                ui.label(format!(
                    "{}: {}",
                    translations::text(self.locale, "Project"),
                    shell::repository_name(&self.repo)
                ))
                .on_hover_text(&self.repo);
                if theme::quiet_button(ui, translations::text(self.locale, "Change project…"))
                    .clicked()
                {
                    self.choose_repository();
                }
            } else {
                ui.label(translations::text(
                    self.locale,
                    "Choose a project to import or export its data.",
                ));
                if theme::quiet_button(ui, translations::text(self.locale, "Choose project…"))
                    .clicked()
                {
                    self.choose_repository();
                }
            }
        });
        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            theme::section_heading(
                ui,
                translations::text(self.locale, "Choose an archive and action"),
                translations::text(self.locale, "Export to a new ZIP path, or import from an existing ZIP file."),
            );
            let label = ui.label(translations::text(self.locale, "ZIP path"));
            ui.add(
                egui::TextEdit::singleline(&mut self.archive_path)
                    .hint_text(translations::text(self.locale, "Choose a ZIP file or destination…"))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                if ui.button(translations::text(self.locale, "Choose ZIP to import…")).clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter(translations::text(self.locale, "ZIP archive"), &["zip"])
                        .pick_file()
                    {
                        self.archive_path = path.to_string_lossy().into_owned();
                    }
                }
                if ui.button(translations::text(self.locale, "Choose export destination…")).clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter(translations::text(self.locale, "ZIP archive"), &["zip"])
                        .save_file()
                    {
                        self.archive_path = path.to_string_lossy().into_owned();
                    }
                }
            });
            ui.add_space(6.0);
            let file_selected = !self.archive_path.trim().is_empty();
            ui.horizontal_wrapped(|ui| {
                for (title, description, op) in [
                    (translations::text(self.locale, "Export project"), translations::text(self.locale, "Save the selected project's indexes and cards. Requires a project and a new ZIP destination; existing files are never overwritten."), "bundle_export"),
                    (translations::text(self.locale, "Import project"), translations::text(self.locale, "Restore indexed data into the selected project. Requires a project and an existing ZIP file."), "bundle_import"),
                    (translations::text(self.locale, "Export encrypted diagnostics"), translations::text(self.locale, "Save an encrypted support archive to a new ZIP path. No project is required; the password is shown in the result."), "diagnostics_export"),
                ] {
                    let enabled = file_selected && (project_selected || op == "diagnostics_export");
                    let button = ui.add_enabled_ui(enabled, |ui| {
                        if op == "bundle_export" {
                            theme::primary_button(ui, title)
                        } else {
                            ui.button(title)
                        }
                    }).inner.on_hover_text(description);
                    if button.clicked() {
                        self.confirm(title, request(op, json!({"file": self.archive_path, "root": self.repo, "confirmed": true})));
                    }
                }
            });
            ui.add(egui::Label::new(egui::RichText::new(match (project_selected, file_selected) {
                (false, false) => translations::text(self.locale, "Choose a ZIP path. Project export and import also require a selected project."),
                (false, true) => translations::text(self.locale, "Choose a project to export or import its data. Diagnostics can be exported without a project."),
                (true, false) => translations::text(self.locale, "Choose a ZIP path to enable these actions. Use a new filename when exporting."),
                (true, true) => translations::text(self.locale, "Each action opens a review of the exact file and project before the transfer starts."),
            }).size(12.0).color(theme::muted(ui))).wrap());
        });
        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            theme::section_heading(
                ui,
                translations::text(self.locale, "Project export readiness"),
                translations::text(
                    self.locale,
                    "Observed indexed data for the selected project.",
                ),
            );
            let snapshot = match self.snapshot_view.as_str() {
                "Project and diagnostics archives" => self.snapshot.as_ref(),
                "Export project" | "Export encrypted diagnostics"
                    if self.service != Some(false) =>
                {
                    self.archive_index_observation
                        .as_ref()
                        .filter(|(observed_at, _)| {
                            observed_at.elapsed() < inventory_prefetch::FRESH_FOR
                        })
                        .map(|(_, snapshot)| snapshot)
                }
                _ => None,
            };
            let index = export_index(&self.repo, snapshot);
            render_export_index(ui, &index, snapshot, self.locale);
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(
                        project_selected && !self.current_read_is_pending(),
                        egui::Button::new(translations::text(self.locale, "Refresh index status")),
                    )
                    .clicked()
                {
                    self.refresh(ctx);
                }
                if ui
                    .add_enabled(
                        project_selected && self.can_navigate(),
                        egui::Button::new(translations::text(self.locale, "View project indexing")),
                    )
                    .clicked()
                {
                    self.open_project_view(ctx, self.repo.clone(), "Projects");
                }
            });
        });
    }
}

#[cfg(test)]
#[path = "transfers_readiness_tests.rs"]
mod readiness_tests;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn archive_actions_require_their_file_and_project_inputs() {
        let mut app = Desktop::new();
        for (root, path, expected) in [
            ("", "", [false, false, false]),
            ("", "archive.zip", [false, false, true]),
            ("/repo", "archive.zip", [true, true, true]),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            app.repo = root.into();
            app.archive_path = path.into();
            let output =
                crate::run_ui_frame(&ctx, Default::default(), |ui| app.transfers(ui, &ctx));
            let tree = output.platform_output.accesskit_update.unwrap();
            for (label, enabled) in [
                "Export project",
                "Import project",
                "Export encrypted diagnostics",
            ]
            .into_iter()
            .zip(expected)
            {
                let button = tree
                    .nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(label))
                        .then_some(node)
                    })
                    .unwrap_or_else(|| panic!("Missing archive action: {label}"));
                assert_eq!(!button.is_disabled(), enabled, "{label}");
            }
        }
    }
}
