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
    let stale = records::preprocessing_status_stale(snapshot)
        || snapshot["stale"] == true
        || snapshot["snapshot_stale"] == true;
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

impl Desktop {
    pub(crate) fn export_confirmation_notice(&self, root: &str) -> (String, bool) {
        let snapshot = match self.snapshot_view.as_str() {
            "Project and diagnostics archives" => self.snapshot.as_ref(),
            "Export project" if self.service != Some(false) => self
                .archive_index_observation
                .as_ref()
                .filter(|(observed_at, _)| {
                    observed_at.elapsed() < inventory_prefetch::FRESH_FOR
                })
                .map(|(_, snapshot)| snapshot),
            _ => None,
        };
        let state = if root != self.repo {
            ExportIndexState::Unknown
        } else {
            export_index(root, snapshot).state
        };
        let notice = translations::text(
            self.locale,
            "Project ZIPs include saved references, cards and search records, but not source files or separate code symbols.",
        );
        let (readiness, limited) = match state {
            ExportIndexState::Complete => (
                "Hub reports indexing complete for this project.",
                false,
            ),
            ExportIndexState::Partial => (
                "Indexing is partial; files still awaiting indexing are absent.",
                true,
            ),
            ExportIndexState::NoProject => (
                "No project is selected, so project index readiness cannot be checked.",
                true,
            ),
            ExportIndexState::Unknown
            | ExportIndexState::Unregistered
            | ExportIndexState::Stale
            | ExportIndexState::MissingFolder
            | ExportIndexState::NeedsAttention => (
                "Readiness is unverified for this project; refresh indexing in Projects.",
                true,
            ),
        };
        (
            format!("{} {}", notice, translations::text(self.locale, readiness)),
            limited,
        )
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

fn project_context_name(root: &str) -> String {
    let path = std::path::Path::new(root);
    let project = shell::repository_name(root);
    let parent = path
        .parent()
        .and_then(std::path::Path::file_name)
        .map(|name| name.to_string_lossy())
        .filter(|name| !name.is_empty());
    parent.map_or_else(|| project.to_string(), |name| format!("{name} / {project}"))
}

fn short_project_path(root: &str) -> String {
    use std::path::Component;

    let parts: Vec<_> = std::path::Path::new(root).components().collect();
    if parts.len() <= 3 {
        return root.to_owned();
    }
    let suffix = &parts[parts.len() - 3..];
    if suffix
        .iter()
        .all(|part| matches!(part, Component::Normal(_)))
    {
        let suffix = suffix
            .iter()
            .map(|part| part.as_os_str().to_string_lossy())
            .collect::<Vec<_>>()
            .join(std::path::MAIN_SEPARATOR_STR);
        format!("…{separator}{suffix}", separator = std::path::MAIN_SEPARATOR)
    } else {
        root.to_owned()
    }
}

fn render_export_project_action(
    ui: &mut egui::Ui,
    selected: bool,
    can_select: bool,
    locale: crate::settings::Locale,
    root: &str,
) -> bool {
    let accessible_label = if selected {
        "Current project"
    } else {
        "Use for export"
    };
    let visible_label = if selected {
        translations::text(locale, accessible_label)
    } else {
        translations::text(locale, "Use")
    };
    let accessible_name = format!("{} · {root}", translations::text(locale, accessible_label));
    let response = ui.add_enabled_ui(can_select && !selected, |ui| {
        ui.add_sized(
            egui::vec2(96.0, ui.spacing().interact_size.y),
            egui::Button::new(visible_label),
        )
    })
    .inner
    .on_hover_text(accessible_name.as_str());
    response.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::Button,
            can_select && !selected,
            accessible_name.as_str(),
        )
    });
    response.clicked()
}

fn render_export_project_picker_unavailable(
    ui: &mut egui::Ui,
    pending: bool,
    can_select: bool,
    locale: crate::settings::Locale,
) -> Option<ExportProjectChoice> {
    let mut choice = None;
    ui.horizontal(|ui| {
        ui.strong(translations::text(locale, "Registered project indexes"));
        if ui
            .button(translations::text(locale, "Back to export"))
            .clicked()
        {
            choice = Some(ExportProjectChoice::Cancel);
        }
    });
    if choice.is_some() {
        return choice;
    }
    ui.separator();
    let message = if pending {
        "Loading registered projects…"
    } else {
        "Project list unavailable. Refresh it here, or choose another folder."
    };
    ui.small(translations::text(locale, message));
    if ui
        .add_enabled(
            !pending,
            egui::Button::new(translations::text(locale, "Refresh project list")),
        )
        .clicked()
    {
        choice = Some(ExportProjectChoice::Refresh);
    }
    if ui
        .add_enabled(
            can_select,
            egui::Button::new(translations::text(locale, "Choose another folder…")),
        )
        .clicked()
    {
        choice = Some(ExportProjectChoice::Browse);
    }
    choice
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
            "Export includes only index data currently available.",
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
        ui.label(theme::title(translations::text(locale, "Project export readiness"), 18.0));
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
    if let Some(progress) = export_progress(project) {
        let caption = format!("{} · {progress:.0}%",
            translations::text(locale, "Last observed index progress"));
        if ui.available_width() >= 440.0 {
            ui.horizontal(|ui| {
                ui.small(caption);
                theme::meter(ui, progress / 100.0, None, ui.available_width(), color);
            });
        } else {
            theme::meter(ui, progress / 100.0, Some(&caption), ui.available_width(), color);
        }
    }
    ui.add_space(4.0);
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
                // Chunks are not files. Only file-based counts share this denominator.
                if matches!(*key, "file_cards" | "rag_files") {
                    let coverage = project[*key].as_u64().zip(project["files"].as_u64())
                        .filter(|&(done, total)| total > 0 && done <= total);
                    if let Some((done, total)) = coverage {
                        let fraction = (done as f64 / total as f64) as f32;
                        let tint = if index.state == ExportIndexState::Stale {
                            theme::muted(ui)
                        } else {
                            theme::series_color(ui, if *key == "file_cards" { 2 } else { 0 })
                        };
                        let percentage = format!("{:.1}%", fraction * 100.0);
                        ui.horizontal(|ui| {
                            let track_width = (ui.available_width() - 66.0).max(0.0);
                            theme::progress_track(ui, fraction, track_width, tint)
                                .on_hover_text(format!("{label} · {done} / {total}"));
                            ui.label(egui::RichText::new(percentage).color(tint).size(12.0).strong());
                        });
                    }
                }
            }
        });
    }
    let explanation = (index.state != ExportIndexState::Stale)
        .then(|| crate::records::project_current_detail(project))
        .flatten()
        .map(|(_, detail)| detail);
    if let Some(explanation) = explanation {
        // The localized queue badge already states this. Keep other backend
        // details, including queue explanations carrying additional context.
        let text: String = if explanation == "Queued for worker execution" {
            if records::project_state(project) == "queued"
                && !snapshot.is_some_and(|s| s["enabled"] == false || s["paused"] == true) {
                return;
            }
            translations::text(locale, "Queued to index").to_owned()
        } else {
            explanation.chars().take(320).collect()
        };
        ui.add(
            egui::Label::new(egui::RichText::new(text).size(12.0).color(theme::muted(ui))).wrap(),
        );
    }
}

enum ExportProjectChoice {
    Registered(String),
    Browse,
    Refresh,
    Cancel,
}

#[derive(Clone)]
struct PendingExportPath {
    origin_scope: u64,
    origin_root: String,
    target_root: String,
    path: String,
}

#[derive(Clone, Debug)]
struct PendingRestoreTab {
    origin_scope: u64,
    origin_root: String,
    target_root: String,
}

fn render_export_project_overview(
    ui: &mut egui::Ui,
    projects: &[Value],
    selected_root: &str,
    can_select: bool,
    locale: crate::settings::Locale,
) -> Option<ExportProjectChoice> {
    let mut selected = None;
    ui.horizontal(|ui| {
        ui.strong(format!(
            "{} ({})",
            translations::text(locale, "Registered project indexes"),
            projects.len()
        ));
        if ui
            .button(translations::text(locale, "Back to export"))
            .clicked()
        {
            selected = Some(ExportProjectChoice::Cancel);
        }
    });
    if selected.is_some() {
        return selected;
    }
    ui.separator();
    let table_width = (ui.available_width() - 12.0).max(0.0);
    let narrow = table_width < 760.0;
    if projects.is_empty() {
        ui.small(translations::text(locale, "No registered projects are available."));
    } else {
        fn cell(ui: &mut egui::Ui, width: f32, height: f32, draw: impl FnOnce(&mut egui::Ui)) {
            ui.allocate_ui_with_layout(
                egui::vec2(width, height),
                egui::Layout::left_to_right(egui::Align::Center),
                |ui| {
                    ui.set_width(width);
                    draw(ui);
                },
            );
        }
        let columns = if narrow {
            [0.0; 7]
        } else {
            let gap = 6.0;
            ui.spacing_mut().item_spacing.y = 2.0;
            let available = (table_width - gap * 6.0).max(0.0);
            let fixed_action = 152.0_f32.min(available * 0.22);
            let data = (available - fixed_action).max(0.0);
            [
                data * 0.18,
                data * 0.22,
                data * 0.15,
                data * 0.11,
                data * 0.20,
                data * 0.14,
                fixed_action,
            ]
        };
        if !narrow {
            let labels = [
                "Project",
                "Path",
                "Index status",
                "File references",
                "Processed search files",
                "File cards",
            ];
            let gap = 6.0;
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = gap;
                for (width, label) in columns[..6].iter().copied().zip(labels) {
                    cell(ui, width, 40.0, |ui| {
                        ui.add(
                            egui::Label::new(egui::RichText::new(
                                translations::text(locale, label),
                            ).strong())
                            .wrap(),
                        );
                    });
                }
                cell(ui, columns[6], 40.0, |ui| {
                    ui.small(translations::text(locale, "Use for export"));
                });
            });
            ui.separator();
        }
        for project in projects {
            let Some(root) = project["root"]
                .as_str()
                .filter(|root| !root.trim().is_empty())
            else {
                continue;
            };
            let state_label = match records::project_state(project) {
                "ready" => "Indexing complete",
                "running" => "Indexing in progress",
                "queued" => "Queued to index",
                "waiting" => "Waiting to index",
                "paused" => "Indexing paused",
                "missing" => "Project folder missing",
                "error" | "degraded" => "Indexing needs attention",
                _ => "Index status unavailable",
            };
            if narrow {
                ui.vertical(|ui| {
                    ui.spacing_mut().item_spacing.y = 3.0;
                    ui.horizontal_wrapped(|ui| {
                        let name = project_context_name(root);
                        let response = ui.strong(&name).on_hover_text(root);
                        response.widget_info(|| {
                            egui::WidgetInfo::labeled(
                                egui::Role::Label,
                                true,
                                format!("{name} · {root}"),
                            )
                        });
                        let status = translations::text(locale, state_label);
                        ui.small(status).on_hover_text(status);
                        if render_export_project_action(
                            ui,
                            root == selected_root,
                            can_select,
                            locale,
                            root,
                        ) {
                            selected = Some(ExportProjectChoice::Registered(root.to_owned()));
                        }
                    });
                    let path = short_project_path(root);
                    let response = ui
                        .add(egui::Label::new(egui::RichText::new(path).small()).truncate())
                        .on_hover_text(root);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, true, root)
                    });
                    ui.horizontal_wrapped(|ui| {
                        for (key, label) in [
                            ("files", "File references"),
                            ("rag_files", "Processed search files"),
                            ("file_cards", "File cards"),
                        ]
                        .into_iter()
                        {
                            ui.horizontal(|ui| {
                                ui.small(translations::text(locale, label));
                                ui.small("·");
                                ui.label(export_count(project, key, locale));
                            });
                        }
                    });
                });
            } else {
                let gap = 6.0;
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = gap;
                    cell(ui, columns[0], 36.0, |ui| {
                        let name = project_context_name(root);
                        let response = ui.add(
                            egui::Label::new(egui::RichText::new(&name).strong()).truncate(),
                        ).on_hover_text(root);
                        response.widget_info(|| {
                            egui::WidgetInfo::labeled(
                                egui::Role::Label,
                                true,
                                format!("{name} · {root}"),
                            )
                        });
                    });
                    cell(ui, columns[1], 36.0, |ui| {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(short_project_path(root))
                                    .small()
                                    .color(theme::muted(ui)),
                            )
                            .truncate(),
                        )
                        .on_hover_text(root);
                    });
                    cell(ui, columns[2], 36.0, |ui| {
                        let full_status = translations::text(locale, state_label);
                        let compact_status = match records::project_state(project) {
                            "paused" => "Paused",
                            "waiting" => "Waiting",
                            _ => state_label,
                        };
                        let display_status = translations::text(locale, compact_status);
                        let response = ui
                            .add(egui::Label::new(display_status).truncate())
                            .on_hover_text(full_status);
                        response.widget_info(|| {
                            egui::WidgetInfo::labeled(
                                egui::Role::Label,
                                true,
                                full_status,
                            )
                        });
                    });
                    for (index, (key, label)) in [
                        ("files", "File references"),
                        ("rag_files", "Processed search files"),
                        ("file_cards", "File cards"),
                    ]
                    .into_iter()
                    .enumerate()
                    {
                        cell(ui, columns[index + 3], 36.0, |ui| {
                            let value = export_count(project, key, locale);
                            let response = ui.label(&value);
                            response.widget_info(|| {
                                egui::WidgetInfo::labeled(
                                    egui::Role::Label,
                                    true,
                                    format!(
                                        "{} · {value}",
                                        translations::text(locale, label)
                                    ),
                                )
                            });
                        });
                    }
                    cell(ui, columns[6], 36.0, |ui| {
                        if render_export_project_action(
                            ui,
                            root == selected_root,
                            can_select,
                            locale,
                            root,
                        ) {
                            selected = Some(ExportProjectChoice::Registered(root.to_owned()));
                        }
                    });
                });
            }
            ui.separator();
        }
    }
    if ui
        .add_enabled(
            can_select,
            egui::Button::new(translations::text(locale, "Choose another folder…")),
        )
        .clicked()
    {
        selected = Some(ExportProjectChoice::Browse);
    }
    selected
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum TransferMode {
    #[default]
    Export,
    Restore,
    Maintenance,
}

impl TransferMode {
    fn index(self) -> usize {
        match self {
            Self::Export => 0,
            Self::Restore => 1,
            Self::Maintenance => 2,
        }
    }

    fn from_index(index: usize) -> Self {
        match index {
            1 => Self::Restore,
            2 => Self::Maintenance,
            _ => Self::Export,
        }
    }
}

fn transfer_mode_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("transfers_tab_selection", scope_id))
}

fn transfer_path_id(scope_id: u64, mode: TransferMode) -> Option<egui::Id> {
    let key = match mode {
        TransferMode::Export => "transfers_export_path",
        TransferMode::Restore => "transfers_restore_path",
        TransferMode::Maintenance => return None,
    };
    Some(egui::Id::unique((key, scope_id)))
}

fn transfer_picker_cancelled_id(path_id: egui::Id) -> egui::Id {
    egui::Id::unique(("transfer_picker_cancelled", path_id))
}

fn clear_transfer_picker_cancelled(ctx: &egui::Context, scope_id: u64) {
    ctx.data_mut(|data| {
        for mode in [TransferMode::Export, TransferMode::Restore] {
            if let Some(path_id) = transfer_path_id(scope_id, mode) {
                data.remove::<bool>(transfer_picker_cancelled_id(path_id));
            }
        }
    });
}

fn update_transfer_picker_cancelled(
    ctx: &egui::Context,
    status_id: egui::Id,
    picker_opened: bool,
    picker_cancelled: bool,
    path_edited: bool,
) {
    if picker_opened {
        ctx.data_mut(|data| {
            if picker_cancelled {
                data.insert_temp(status_id, true);
            } else {
                data.remove::<bool>(status_id);
            }
        });
    } else if path_edited {
        ctx.data_mut(|data| data.remove::<bool>(status_id));
    }
}

fn transfer_project_picker_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("transfers_project_picker", scope_id))
}

fn transfer_project_picker_refresh_requested_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("transfers_project_picker_refresh_requested", scope_id))
}

fn transfer_pending_export_path_id() -> egui::Id {
    egui::Id::unique("transfers_pending_export_path")
}

fn transfer_pending_restore_tab_id() -> egui::Id {
    egui::Id::unique("transfers_pending_restore_tab")
}

fn apply_archive_picker_selection(
    current: &mut String,
    picker_opened: bool,
    selected: Option<String>,
) -> bool {
    if !picker_opened {
        return false;
    }
    if let Some(selected) = selected {
        *current = selected;
        false
    } else {
        true
    }
}

pub(super) fn focus_diagnostics_export(ctx: &egui::Context, scope_id: u64) {
    ctx.data_mut(|data| {
        data.insert_temp(transfer_mode_id(scope_id), TransferMode::Export.index());
        data.insert_temp(transfer_project_picker_id(scope_id), false);
        data.remove::<bool>(transfer_project_picker_refresh_requested_id(scope_id));
    });
}

impl Desktop {
    pub(crate) fn note_restore_project_switch(
        &self,
        ctx: &egui::Context,
        target_root: &str,
    ) {
        let is_restore = self.current() == "Project and diagnostics archives"
            && ctx
                .data(|data| data.get_temp::<usize>(transfer_mode_id(self.scope_id)))
                .map(TransferMode::from_index)
                == Some(TransferMode::Restore);
        ctx.data_mut(|data| {
            if is_restore && target_root != self.repo.as_str() {
                data.insert_temp(
                    transfer_pending_restore_tab_id(),
                    PendingRestoreTab {
                        origin_scope: self.scope_id,
                        origin_root: self.repo.clone(),
                        target_root: target_root.to_owned(),
                    },
                );
            } else {
                data.remove::<PendingRestoreTab>(transfer_pending_restore_tab_id());
            }
        });
    }

    fn request_export_project_transition(&mut self, ctx: &egui::Context, root: String) {
        if root == self.repo {
            ctx.data_mut(|data| {
                data.insert_temp(transfer_project_picker_id(self.scope_id), false)
            });
            return;
        }
        let origin_scope = self.scope_id;
        let origin_root = self.repo.clone();
        let path = transfer_path_id(origin_scope, TransferMode::Export)
            .and_then(|id| ctx.data(|data| data.get_temp::<String>(id)))
            .unwrap_or_default();
        ctx.data_mut(|data| {
            data.insert_temp(
                transfer_pending_export_path_id(),
                PendingExportPath {
                    origin_scope,
                    origin_root,
                    target_root: root.clone(),
                    path,
                },
            )
        });
        self.request_workspace_transition(
            ctx,
            drafts::Transition::Project {
                root,
                destination: None,
            },
        );
    }

    pub(super) fn transfers(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let project_selected = !self.repo.trim().is_empty();
        let mode_id = transfer_mode_id(self.scope_id);
        let mut mode = ctx
            .data(|data| data.get_temp::<usize>(mode_id))
            .map(TransferMode::from_index)
            .unwrap_or_default();
        if !self.shell.project_open && self.drafts.pending.is_none() {
            let pending_id = transfer_pending_restore_tab_id();
            if let Some(pending) = ctx.data(|data| data.get_temp::<PendingRestoreTab>(pending_id)) {
                let intended_switch = self.scope_id == pending.origin_scope.wrapping_add(1)
                    && self.repo == pending.target_root
                    && self.repo != pending.origin_root;
                if intended_switch {
                    if let Some(old_path_id) =
                        transfer_path_id(pending.origin_scope, TransferMode::Restore)
                    {
                        ctx.data_mut(|data| data.remove::<String>(old_path_id));
                    }
                    if let Some(path_id) = transfer_path_id(self.scope_id, TransferMode::Restore) {
                        ctx.data_mut(|data| data.remove::<String>(path_id));
                    }
                    self.archive_path.clear();
                    mode = TransferMode::Restore;
                    ctx.data_mut(|data| {
                        data.insert_temp(mode_id, mode.index());
                    });
                }
                ctx.data_mut(|data| data.remove::<PendingRestoreTab>(pending_id));
            }
        }
        if mode == TransferMode::Export
            && !self.shell.project_open
            && self.drafts.pending.is_none()
        {
            let pending_id = transfer_pending_export_path_id();
            if let Some(pending) = ctx.data(|data| data.get_temp::<PendingExportPath>(pending_id)) {
                let intended_switch = self.scope_id == pending.origin_scope.wrapping_add(1)
                    && self.repo == pending.target_root
                    && pending.target_root != pending.origin_root;
                if intended_switch {
                    if let Some(path_id) = transfer_path_id(self.scope_id, TransferMode::Export) {
                        ctx.data_mut(|data| data.insert_temp(path_id, pending.path.clone()));
                        self.archive_path.clone_from(&pending.path);
                    }
                }
                ctx.data_mut(|data| data.remove::<PendingExportPath>(pending_id));
            }
        }
        ui.horizontal_wrapped(|ui| {
            for (candidate, label) in [
                (TransferMode::Export, "Export"),
                (TransferMode::Restore, "Restore"),
                (TransferMode::Maintenance, "Maintenance"),
            ] {
                if theme::tab(ui, translations::text(self.locale, label), mode == candidate).clicked() {
                    mode = candidate;
                    clear_transfer_picker_cancelled(ctx, self.scope_id);
                    ctx.data_mut(|data| data.insert_temp(mode_id, mode.index()));
                }
            }
        });

        if mode == TransferMode::Maintenance {
            theme::card(ui).show(ui, |ui| {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Maintenance"),
                    translations::text(self.locale, "Review cleanup and database maintenance in the dedicated Maintenance view."),
                );
                if ui.add_enabled_ui(self.can_navigate(), |ui| {
                    theme::primary_button(ui, translations::text(self.locale, "Open maintenance"))
                }).inner.clicked()
                {
                    if let Some((page, view)) = view_destination("Maintenance") {
                        self.open_destination(ctx, page, view);
                    }
                }
            });
            return;
        }

        // The archive picker reuses the all-project inventory, never one
        // readiness request per project root.
        let project_inventory_available = mode == TransferMode::Export
            && self.home_projects_inventory().is_some_and(|(snapshot, age)| {
                age < inventory_prefetch::FRESH_FOR
                    && inventory_prefetch::valid_inventory("Projects", snapshot)
                    && snapshot["outcome_unknown"] != true
                    && snapshot["hub_online"] != false
                    && snapshot["stale"] != true
                    && snapshot["snapshot_stale"] != true
                    && !records::preprocessing_status_stale(snapshot)
            });
        if mode == TransferMode::Export {
            let picker_id = transfer_project_picker_id(self.scope_id);
            let picker_open = ctx
                .data(|data| data.get_temp::<bool>(picker_id))
                .unwrap_or(false);
            if picker_open {
                let inventory_pending =
                    self.projects_inventory_pending();
                let refresh_requested_id =
                    transfer_project_picker_refresh_requested_id(self.scope_id);
                let refresh_requested = ctx
                    .data(|data| data.get_temp::<bool>(refresh_requested_id))
                    .unwrap_or(false);
                if !refresh_requested {
                    ctx.data_mut(|data| data.insert_temp(refresh_requested_id, true));
                    if !project_inventory_available && !inventory_pending {
                        self.request_projects_inventory(ctx);
                    }
                }
                let project_inventory = self
                    .home_projects_inventory()
                    .filter(|(snapshot, age)| {
                        *age < inventory_prefetch::FRESH_FOR
                            && inventory_prefetch::valid_inventory("Projects", snapshot)
                            && snapshot["outcome_unknown"] != true
                            && snapshot["hub_online"] != false
                            && snapshot["stale"] != true
                            && snapshot["snapshot_stale"] != true
                            && !records::preprocessing_status_stale(snapshot)
                    });
                let choice = match project_inventory {
                    Some((snapshot, _)) => match snapshot["projects"].as_array() {
                        Some(projects) => render_export_project_overview(
                            ui,
                            projects,
                            &self.repo,
                            self.can_edit_context(),
                            self.locale,
                        ),
                        None => render_export_project_picker_unavailable(
                            ui,
                            inventory_pending,
                            self.can_edit_context(),
                            self.locale,
                        ),
                    },
                    None => render_export_project_picker_unavailable(
                        ui,
                        inventory_pending,
                        self.can_edit_context(),
                        self.locale,
                    ),
                };
                match choice {
                    Some(ExportProjectChoice::Cancel) => {
                        ctx.data_mut(|data| data.insert_temp(picker_id, false));
                        ctx.data_mut(|data| data.remove::<bool>(refresh_requested_id));
                        self.cancel_requested_projects_inventory();
                    }
                    Some(ExportProjectChoice::Browse) => {
                        if let Some(root) = rfd::FileDialog::new().pick_folder() {
                            ctx.data_mut(|data| data.remove::<bool>(refresh_requested_id));
                            self.cancel_requested_projects_inventory();
                            self.request_export_project_transition(
                                ctx,
                                root.to_string_lossy().into_owned(),
                            );
                        }
                    }
                    Some(ExportProjectChoice::Refresh) => {
                        self.request_projects_inventory(ctx);
                    }
                    Some(ExportProjectChoice::Registered(root)) => {
                        ctx.data_mut(|data| data.remove::<bool>(refresh_requested_id));
                        self.cancel_requested_projects_inventory();
                        self.request_export_project_transition(ctx, root);
                    }
                    None => {}
                }
                return;
            }

            ui.horizontal_wrapped(|ui| {
                if project_selected {
                    ui.label(format!(
                        "{}: {}",
                        translations::text(self.locale, "Project"),
                        project_context_name(&self.repo)
                    ))
                    .on_hover_text(&self.repo);
                } else {
                    ui.label(translations::text(self.locale, "Project not selected"));
                }
                let button_label = if project_selected {
                    "Change project…"
                } else {
                    "Choose project…"
                };
                if theme::quiet_button(ui, translations::text(self.locale, button_label)).clicked()
                {
                    ctx.data_mut(|data| data.insert_temp(picker_id, true));
                }
            });
        } else {
            ui.horizontal_wrapped(|ui| {
                if project_selected {
                    ui.add(
                        egui::Label::new(format!(
                            "{}: {}",
                            translations::text(self.locale, "Restore target"),
                            self.repo
                        ))
                        .wrap(),
                    );
                    if theme::quiet_button(
                        ui,
                        translations::text(self.locale, "Change project…"),
                    )
                    .clicked()
                    {
                        self.choose_repository();
                    }
                } else if theme::quiet_button(
                    ui,
                    translations::text(self.locale, "Choose project…"),
                )
                .clicked()
                {
                    self.choose_repository();
                }
            });
        }

        let path_id = transfer_path_id(self.scope_id, mode).expect("export or restore has a path");
        let mut archive_path = ctx
            .data(|data| data.get_temp::<String>(path_id))
            .unwrap_or_default();
        self.archive_path.clone_from(&archive_path);
        let is_export = mode == TransferMode::Export;
        let locale = self.locale;

        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            let path_label = if is_export {
                "Export destination"
            } else {
                "Archive to restore"
            };
            let picker_label = if is_export {
                "Choose export destination…"
            } else {
                "Choose ZIP to import…"
            };
            let field_label = ui.label(theme::title(translations::text(self.locale, path_label), 18.0));
            let picker_text = translations::text(self.locale, picker_label);
            let mut selected_path = None;
            let mut picker_opened = false;
            let choose_path = || {
                let selected = if is_export {
                    rfd::FileDialog::new()
                        .add_filter(translations::text(locale, "ZIP archive"), &["zip"])
                        .save_file()
                } else {
                    rfd::FileDialog::new()
                        .add_filter(translations::text(locale, "ZIP archive"), &["zip"])
                        .pick_file()
                };
                selected
            };
            let hint = translations::text(
                self.locale,
                if is_export {
                    "Choose a new ZIP destination…"
                } else {
                    "Choose an existing ZIP file…"
                },
            );
            let mut path_edited = false;
            if ui.available_width() >= 620.0 {
                ui.horizontal(|ui| {
                    let width = (ui.available_width() - 230.0).max(180.0);
                    path_edited = ui.add(
                        egui::TextEdit::singleline(&mut archive_path)
                            .id_salt(path_id)
                            .hint_text(hint)
                            .desired_width(width),
                    )
                    .labelled_by(field_label.id)
                    .changed();
                    if ui.button(picker_text).clicked() {
                        picker_opened = true;
                        selected_path = choose_path();
                    }
                });
            } else {
                path_edited = ui.add(
                    egui::TextEdit::singleline(&mut archive_path)
                        .id_salt(path_id)
                        .hint_text(hint)
                        .desired_width(f32::INFINITY),
                )
                .labelled_by(field_label.id)
                .changed();
                if ui.button(picker_text).clicked() {
                    picker_opened = true;
                    selected_path = choose_path();
                }
            }
            let picker_cancelled_now = apply_archive_picker_selection(
                &mut archive_path,
                picker_opened,
                selected_path.map(|path| path.to_string_lossy().into_owned()),
            );
            let picker_status_id = transfer_picker_cancelled_id(path_id);
            update_transfer_picker_cancelled(
                ctx,
                picker_status_id,
                picker_opened,
                picker_cancelled_now,
                path_edited,
            );
            let picker_cancelled = ctx
                .data(|data| data.get_temp::<bool>(picker_status_id))
                .unwrap_or(false);
            ctx.data_mut(|data| data.insert_temp(path_id, archive_path.clone()));
            self.archive_path.clone_from(&archive_path);
            let file_selected = !archive_path.trim().is_empty();
            if picker_cancelled {
                ui.small(translations::text(
                    self.locale,
                    "Picker cancelled. Previous path kept; no transfer started.",
                ));
            }
            if is_export {
                let columns = if ui.available_width() >= 700.0 { 2 } else { 1 };
                ui.columns(columns, |areas| {
                    let project = &mut areas[0];
                    theme::series_card(project, 0).inner_margin(12).show(project, |ui| {
                        ui.set_width(ui.available_width());
                        let title = translations::text(locale, "Export project");
                        if project_selected {
                            ui.strong(project_context_name(&self.repo)).on_hover_text(&self.repo);
                            ui.small(translations::text(locale, "Create a new archive at the selected ZIP path. Existing files are never overwritten."))
                                .on_hover_text(translations::text(locale, "Save the selected project's indexes and cards. Requires a project and a new ZIP destination; existing files are never overwritten."));
                        } else {
                            ui.label(translations::text(locale, "Choose a project to export its indexes and cards."));
                        }
                        if ui.add_enabled_ui(file_selected && project_selected, |ui| {
                            theme::primary_button(ui, title)
                        }).inner.clicked() {
                            ctx.data_mut(|data| data.remove::<bool>(picker_status_id));
                            self.confirm(
                                title,
                                request("bundle_export", json!({"file": archive_path, "root": self.repo, "confirmed": true})),
                            );
                        }
                    });
                    let diagnostics = &mut areas[columns - 1];
                    theme::series_card(diagnostics, 1).inner_margin(12).show(diagnostics, |ui| {
                        ui.set_width(ui.available_width());
                        ui.spacing_mut().item_spacing.y = 4.0;
                        ui.add(egui::Label::new(egui::RichText::new(translations::text(
                            locale,
                            "Diagnostics export covers the entire Hub installation and all registered projects.",
                        )).strong()).wrap());
                        ui.add(egui::Label::new(egui::RichText::new(translations::text(
                            locale,
                            "This encrypted archive may contain sensitive traces, paths, tasks, and memories. Store it privately and share it only with trusted recipients.",
                        )).color(ui.visuals().warn_fg_color).size(12.0)).wrap());
                        let title = translations::text(locale, "Export encrypted diagnostics");
                        let action = ui.add_enabled(file_selected, egui::Button::new(title))
                            .on_hover_text(translations::text(locale, "Save an encrypted support archive to a new ZIP path. No project is required; the password is shown in the result."));
                        if action.clicked() {
                            ctx.data_mut(|data| data.remove::<bool>(picker_status_id));
                            self.confirm(
                                title,
                                request("diagnostics_export", json!({"file": archive_path, "root": self.repo, "confirmed": true})),
                            );
                        }
                    });
                });
            } else {
                ui.label(translations::text(self.locale, "ZIP restores saved index data (file references, cards, search records), not source files. Keep source files in the target folder."));
                let title = translations::text(self.locale, "Import project");
                if ui
                    .add_enabled_ui(file_selected && project_selected, |ui| {
                        theme::primary_button(ui, title)
                    })
                    .inner
                    .on_hover_text(translations::text(self.locale, "Restore indexed data into the selected project. Requires a project and an existing ZIP file."))
                    .clicked()
                {
                    ctx.data_mut(|data| data.remove::<bool>(picker_status_id));
                    self.confirm(
                        title,
                        request(
                            "bundle_import",
                            json!({"file": archive_path, "root": self.repo, "confirmed": true}),
                        ),
                    );
                }
                ui.small(translations::text(
                    self.locale,
                    "You can cancel on the review screen before sending. Once import starts, it cannot be stopped here.",
                ));
            }
            if is_export {
                ui.small(translations::text(
                    self.locale,
                    "You can cancel on the review screen before sending. Once export starts, it cannot be stopped here. The ZIP is published only after transfer and validation complete.",
                ));
            }
            let status = if picker_cancelled {
                None
            } else if !file_selected {
                Some(if is_export {
                    "Choose a new ZIP destination to continue."
                } else {
                    "Choose an existing ZIP file to continue."
                })
            } else if !project_selected && !is_export {
                Some("Choose a project before restoring.")
            } else {
                None
            };
            if let Some(status) = status {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(translations::text(self.locale, status))
                            .size(12.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                );
            }
        });

        if is_export && project_selected {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                let snapshot = match self.snapshot_view.as_str() {
                    "Project and diagnostics archives" => self.snapshot.as_ref(),
                    "Export project" if self.service != Some(false) => self
                        .archive_index_observation
                        .as_ref()
                        .filter(|(observed_at, _)| {
                            observed_at.elapsed() < inventory_prefetch::FRESH_FOR
                        })
                        .map(|(_, snapshot)| snapshot),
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
}

#[cfg(test)]
#[path = "transfers_readiness_tests.rs"]
mod readiness_tests;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn picker_cancel_keeps_previous_path_and_does_not_claim_transfer_started() {
        let mut path = r"C:\private\selected.zip".to_owned();
        assert!(apply_archive_picker_selection(&mut path, true, None));
        assert_eq!(path, r"C:\private\selected.zip");
        assert!(!apply_archive_picker_selection(
            &mut path,
            true,
            Some(r"C:\private\replacement.zip".to_owned()),
        ));
        assert_eq!(path, r"C:\private\replacement.zip");
        assert!(!apply_archive_picker_selection(&mut path, false, None));
    }

    #[test]
    fn diagnostics_export_opens_export_tab_and_closes_project_picker_without_losing_paths() {
        let ctx = egui::Context::default();
        let scope_id = 17;
        let export_path_id = transfer_path_id(scope_id, TransferMode::Export).unwrap();
        let restore_path_id = transfer_path_id(scope_id, TransferMode::Restore).unwrap();
        ctx.data_mut(|data| {
            data.insert_temp(transfer_mode_id(scope_id), TransferMode::Restore.index());
            data.insert_temp(export_path_id, r"C:\drafts\diagnostics.zip".to_owned());
            data.insert_temp(restore_path_id, r"C:\drafts\restore.zip".to_owned());
            data.insert_temp(transfer_project_picker_id(scope_id), true);
            data.insert_temp(transfer_project_picker_refresh_requested_id(scope_id), true);
        });

        focus_diagnostics_export(&ctx, scope_id);

        ctx.data(|data| {
            assert_eq!(
                data.get_temp::<usize>(transfer_mode_id(scope_id)),
                Some(TransferMode::Export.index())
            );
            assert_eq!(data.get_temp::<bool>(transfer_project_picker_id(scope_id)), Some(false));
            assert_eq!(
                data.get_temp::<bool>(transfer_project_picker_refresh_requested_id(scope_id)),
                None
            );
            assert_eq!(data.get_temp::<String>(export_path_id).as_deref(), Some(r"C:\drafts\diagnostics.zip"));
            assert_eq!(data.get_temp::<String>(restore_path_id).as_deref(), Some(r"C:\drafts\restore.zip"));
        });
    }

    #[test]
    fn diagnostics_export_warns_before_confirmation_in_both_languages() {
        for (locale, warning) in [
            (crate::settings::Locale::English, "This encrypted archive may contain sensitive traces, paths, tasks, and memories. Store it privately and share it only with trusted recipients."),
            (crate::settings::Locale::Czech, "Tento šifrovaný archiv může obsahovat citlivé stopy, cesty, úkoly a vzpomínky. Uchovávejte ho v soukromí a sdílejte jen s důvěryhodnými příjemci."),
        ] {
            let mut app = Desktop::ready_for_test();
            app.locale = locale;
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            ctx.data_mut(|data| {
                data.insert_temp(transfer_mode_id(app.scope_id), TransferMode::Export.index());
            });
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.transfers(ui, &ctx));
            let tree = output.platform_output.accesskit_update.unwrap();
            assert!(tree.nodes.iter().any(|(_, node)| node.label().or_else(|| node.value()) == Some(warning)));
            let scope = translations::text(locale, "Diagnostics export covers the entire Hub installation and all registered projects.");
            assert!(tree.nodes.iter().any(|(_, node)| node.label().or_else(|| node.value()) == Some(scope)));
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn export_actions_require_their_scoped_path_and_project_inputs() {
        for (root, path, expected) in [
            ("", "", [false, false]),
            ("", "archive.zip", [false, true]),
            ("/repo", "archive.zip", [true, true]),
        ] {
            let mut app = Desktop::ready_for_test();
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            app.repo = root.into();
            ctx.data_mut(|data| {
                data.insert_temp(transfer_mode_id(app.scope_id), TransferMode::Export.index());
                data.insert_temp(
                    transfer_path_id(app.scope_id, TransferMode::Export).unwrap(),
                    path.to_owned(),
                );
            });
            let output =
                crate::run_ui_frame(&ctx, Default::default(), |ui| app.transfers(ui, &ctx));
            let tree = output.platform_output.accesskit_update.unwrap();
            for (label, enabled) in [
                "Export project",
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

    #[test]
    fn restore_displays_compact_project_and_exact_target_path_without_hover() {
        let mut app = Desktop::ready_for_test();
        app.repo = r"C:\Users\Example\Projects\beta\Shared".into();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.data_mut(|data| {
            data.insert_temp(transfer_mode_id(app.scope_id), TransferMode::Restore.index());
            data.insert_temp(
                transfer_path_id(app.scope_id, TransferMode::Restore).unwrap(),
                r"C:\backups\shared-index.zip".to_owned(),
            );
        });
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.transfers(ui, &ctx));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(!labels.iter().any(|label| label.contains("Project: beta / Shared")));
        assert!(labels.iter().any(|label| label.contains("C:\\backups\\shared-index.zip")));
        assert!(labels.iter().any(|label| label.contains("C:\\Users\\Example\\Projects\\beta\\Shared")));
        assert!(!labels.iter().any(|label| label.starts_with("Parent folder:")));
    }

    #[test]
    fn project_switch_from_restore_keeps_tab_intent_and_discards_old_archive_path() {
        let mut app = Desktop::ready_for_test();
        app.repo = r"C:\isolated\source".into();
        (app.page, app.view) = view_destination("Project and diagnostics archives").unwrap();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let old_scope = app.scope_id;
        let old_restore_path = transfer_path_id(old_scope, TransferMode::Restore).unwrap();
        ctx.data_mut(|data| {
            data.insert_temp(transfer_mode_id(old_scope), TransferMode::Restore.index());
            data.insert_temp(old_restore_path, r"C:\private\old-restore.zip".to_owned());
        });
        app.archive_path = r"C:\private\old-restore.zip".into();

        app.note_restore_project_switch(&ctx, r"C:\isolated\target");

        // Model the accepted workspace transition after the project dialog's
        // Open folder or Discard and switch action.
        app.scope_id = old_scope.wrapping_add(1);
        app.repo = r"C:\isolated\target".into();
        app.archive_path.clear();
        app.shell.project_open = false;
        app.drafts.pending = None;
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.transfers(ui, &ctx));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert_eq!(
            ctx.data(|data| data.get_temp::<usize>(transfer_mode_id(app.scope_id))),
            Some(TransferMode::Restore.index())
        );
        assert_eq!(app.archive_path, "");
        assert_eq!(
            ctx.data(|data| data.get_temp::<String>(old_restore_path)),
            None
        );
        assert_eq!(
            ctx.data(|data| {
                data.get_temp::<String>(transfer_path_id(app.scope_id, TransferMode::Restore).unwrap())
            }),
            Some(String::new())
        );
        assert!(labels.contains(&"Restore target: C:\\isolated\\target"));
        assert!(!labels.iter().any(|label| label.contains("old-restore.zip")));
    }
}
