//! Readable receipts for explicit archive transfers. No action replays a transfer.
use super::super::*;

#[path = "i18n/archive_results.rs"]
mod translations;
use std::path::Path;

#[derive(Clone, Copy, PartialEq)]
enum ArchiveKind {
    Export,
    Import,
    Diagnostics,
}

impl ArchiveKind {
    fn from_label(label: &str) -> Option<Self> {
        match label {
            "Export project" => Some(Self::Export),
            "Import project" => Some(Self::Import),
            "Export encrypted diagnostics" => Some(Self::Diagnostics),
            _ => None,
        }
    }

    fn operation(self) -> &'static str {
        match self {
            Self::Export => "bundle_export",
            Self::Import => "bundle_import",
            Self::Diagnostics => "diagnostics_export",
        }
    }

    fn from_operation(operation: &str) -> Option<Self> {
        [Self::Export, Self::Import, Self::Diagnostics]
            .into_iter()
            .find(|kind| kind.operation() == operation)
    }

    fn title(self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::Export => translations::text(locale, "Project export"),
            Self::Import => translations::text(locale, "Project import"),
            Self::Diagnostics => translations::text(locale, "Encrypted support archive"),
        }
    }
}

#[derive(Debug, PartialEq)]
enum ArchiveOutcome {
    Complete,
    Incomplete,
    Cancelled,
    Failed,
    NotStarted,
    Unknown,
}

impl ArchiveOutcome {
    fn label(&self, kind: ArchiveKind) -> &'static str {
        match self {
            Self::Complete if kind == ArchiveKind::Import => "Import completed",
            Self::Complete => "Archive saved",
            Self::Incomplete => "Incomplete",
            Self::Cancelled => "Hub-reported cancellation",
            Self::Failed => "Failed",
            Self::NotStarted => "Not started",
            Self::Unknown => "Outcome unknown",
        }
    }
}

fn receipt_text(value: &Value) -> Option<&str> {
    value.as_str().filter(|value| !value.trim().is_empty())
}

fn receipt_outcome(kind: ArchiveKind, receipt: &Value) -> ArchiveOutcome {
    let transfer = &receipt["desktop_transfer"];
    if receipt["outcome_unknown"] == true
        || receipt["in_progress"] == true
        || receipt_text(&transfer["operation"]).is_some_and(|op| op != kind.operation())
        || (receipt["success"] == true
            && transfer["http_status"]
                .as_u64()
                .is_some_and(|status| status != 200))
        || (receipt["success"] == true
            && ((kind == ArchiveKind::Import && destination_mismatch(receipt))
                || (kind != ArchiveKind::Import && export_receipt_conflict(receipt))
                || (kind != ArchiveKind::Import && receipt_path(kind, receipt).is_none())
                || (kind == ArchiveKind::Diagnostics
                    && !receipt_bytes(kind, receipt).is_some_and(|bytes| bytes > 0))))
    {
        ArchiveOutcome::Unknown
    } else if receipt["status"] == "cancelled"
        || receipt["status"] == "canceled"
        || receipt["cancelled"] == true
    {
        ArchiveOutcome::Cancelled
    } else if receipt["recovery_pending"] == true || receipt["status"] == "incomplete" {
        ArchiveOutcome::Incomplete
    } else if receipt["success"] == false {
        if receipt["status"] == "not_started" {
            ArchiveOutcome::NotStarted
        } else {
            ArchiveOutcome::Failed
        }
    } else if receipt["success"] == true
        && receipt_text(&receipt["status"]).is_none_or(|status| status == "complete")
    {
        ArchiveOutcome::Complete
    } else {
        ArchiveOutcome::Unknown
    }
}

pub(crate) fn should_auto_open_archive_receipt(
    label: &str,
    current_view: &str,
    same_scope: bool,
    same_view: bool,
    workspace_form_open: bool,
    receipt: &Value,
) -> bool {
    let kind = match ArchiveKind::from_label(label) {
        Some(kind @ (ArchiveKind::Export | ArchiveKind::Diagnostics)) => kind,
        _ => return false,
    };
    current_view == "Project and diagnostics archives"
        && same_scope
        && same_view
        && workspace_form_open
        && receipt_outcome(kind, receipt) == ArchiveOutcome::Complete
}

fn receipt_path(kind: ArchiveKind, receipt: &Value) -> Option<&str> {
    let path = if kind == ArchiveKind::Import {
        receipt_text(&receipt["desktop_transfer"]["file"])
    } else {
        receipt_text(&receipt["file"])
            .or_else(|| receipt_text(&receipt["desktop_transfer"]["file"]))
    };
    path.filter(|path| path.chars().take(4097).count() <= 4096)
}

fn receipt_bytes(kind: ArchiveKind, receipt: &Value) -> Option<u64> {
    if kind == ArchiveKind::Import {
        receipt["desktop_transfer"]["bytes"].as_u64()
    } else {
        receipt["bytes"]
            .as_u64()
            .or_else(|| receipt["desktop_transfer"]["bytes"].as_u64())
    }
}

#[cfg(test)]
fn archive_size(bytes: Option<u64>) -> String {
    archive_size_locale(bytes, crate::settings::Locale::English)
}

fn archive_size_locale(bytes: Option<u64>, locale: crate::settings::Locale) -> String {
    let Some(bytes) = bytes else {
        return translations::text(locale, "Not reported").into();
    };
    let czech = locale == crate::settings::Locale::Czech;
    let unit = if czech {
        match bytes {
            1 => "bajt",
            2..=4 => "bajty",
            _ => "bajtů",
        }
    } else {
        "bytes"
    };
    let size = if bytes >= 1024 * 1024 * 1024 {
        format!(
            "{:.2} GiB · {bytes} {unit}",
            bytes as f64 / (1024.0 * 1024.0 * 1024.0)
        )
    } else if bytes >= 1024 * 1024 {
        format!(
            "{:.2} MiB · {bytes} {unit}",
            bytes as f64 / (1024.0 * 1024.0)
        )
    } else if bytes >= 1024 {
        format!("{:.1} KiB · {bytes} {unit}", bytes as f64 / 1024.0)
    } else {
        format!("{bytes} {unit}")
    };
    if czech { size.replace('.', ",") } else { size }
}

fn safe_message(text: &str, limit: usize, locale: crate::settings::Locale) -> String {
    let clipped = text
        .char_indices()
        .nth(8192)
        .map(|(index, _)| &text[..index]);
    let safe = inspector::sanitized_record(&json!(clipped.unwrap_or(text)));
    let text = safe
        .as_str()
        .unwrap_or(translations::text(locale, "Details unavailable"));
    let mut chars = text.chars();
    let mut bounded: String = chars.by_ref().take(limit).collect();
    if chars.next().is_some() || clipped.is_some() {
        bounded.push('…');
    }
    bounded
}

fn path_fact(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &str,
    path: Option<&str>,
    copy_label: &str,
) {
    ui.horizontal_wrapped(|ui| {
        ui.small(title);
        if let Some(path) = path {
            if ui.small_button(copy_label).clicked() {
                ui.ctx().copy_text(path.to_owned());
            }
        }
    });
    ui.add(
        egui::Label::new(
            egui::RichText::new(path.unwrap_or(translations::text(locale, "Not reported")))
                .monospace(),
        )
        .wrap(),
    );
}

fn destination_mismatch(receipt: &Value) -> bool {
    match (
        receipt_text(&receipt["root"]),
        receipt_text(&receipt["desktop_transfer"]["root"]),
    ) {
        (Some(reported), Some(reviewed)) => Path::new(reported) != Path::new(reviewed),
        _ => false,
    }
}

fn export_receipt_conflict(receipt: &Value) -> bool {
    let transfer = &receipt["desktop_transfer"];
    let paths_conflict = match (receipt_text(&receipt["file"]), receipt_text(&transfer["file"])) {
        (Some(reported), Some(transfer)) => Path::new(reported) != Path::new(transfer),
        _ => false,
    };
    let reported_bytes = receipt["bytes"].as_u64();
    let transfer_bytes = transfer["bytes"].as_u64();
    let bytes_conflict = reported_bytes == Some(0)
        || transfer_bytes == Some(0)
        || matches!((reported_bytes, transfer_bytes), (Some(left), Some(right)) if left != right);
    paths_conflict || bytes_conflict
}

fn import_counts(ui: &mut egui::Ui, receipt: &Value, locale: crate::settings::Locale) {
    let mut metrics = vec![
        ("File references restored", "files_imported"),
        ("Content cards restored", "cards_imported"),
        ("Search chunks restored", "rag_chunks_imported"),
        ("Agent records restored", "agent_state_records_imported"),
    ];
    if receipt.get("restored_records").is_some() {
        metrics = vec![("Records restored", "restored_records")];
    }
    if !metrics.iter().any(|(_, key)| receipt.get(*key).is_some()) {
        ui.small(translations::text(
            locale,
            "Restored counts were not reported.",
        ));
        return;
    }
    let columns = if ui.available_width() >= 680.0 { 4 } else { 2 };
    for row in metrics.chunks(columns) {
        ui.columns(columns, |uis| {
            for (ui, (label, key)) in uis.iter_mut().zip(row) {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(translations::text(locale, label))
                            .size(12.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                );
                ui.label(theme::title(
                    receipt[*key].as_u64().map_or_else(
                        || translations::text(locale, "Not reported").into(),
                        |count| count.to_string(),
                    ),
                    22.0,
                ));
            }
        });
    }
}

fn receipt_warnings(
    ui: &mut egui::Ui,
    kind: ArchiveKind,
    receipt: &Value,
    outcome: &ArchiveOutcome,
    locale: crate::settings::Locale,
) {
    let warning = ui.visuals().warn_fg_color;
    if *outcome == ArchiveOutcome::Cancelled {
        ui.add(egui::Label::new(egui::RichText::new(translations::text(
            locale,
            "The Hub reported a cancelled transfer. Check the source and destination, including any partial result, before trying again.",
        )).color(warning)).wrap());
    } else if *outcome == ArchiveOutcome::Incomplete {
        ui.add(egui::Label::new(egui::RichText::new(if receipt["recovery_pending"] == true {
            translations::text(locale, "Import incomplete. Hub will attempt recovery from the staged archive on startup; this receipt does not confirm success. Check the project before another import.")
        } else {
            translations::text(locale, "The Hub reported an incomplete transfer. Check the recorded result before starting another transfer.")
        }).color(warning)).wrap());
    } else if *outcome == ArchiveOutcome::Unknown {
        ui.add(egui::Label::new(egui::RichText::new(translations::text(locale, "Completion could not be established from this receipt. Check the destination and current Hub state before trying again.")).color(warning)).wrap());
    }
    if receipt["cleanup_pending"] == true {
        ui.add(egui::Label::new(egui::RichText::new(translations::text(locale, "Temporary import files still await cleanup. The import result and restored counts are shown separately below.")).color(warning)).wrap());
    }
    if receipt["degraded"] == true && receipt["recovery_pending"] != true {
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(
                    locale,
                    "The Hub marked this result as degraded.",
                ))
                .color(warning),
            )
            .wrap(),
        );
    }
    if kind == ArchiveKind::Import && destination_mismatch(receipt) {
        ui.add(egui::Label::new(egui::RichText::new(translations::text(locale, "The reported destination differs from the reviewed project. Inspect both paths before using the restored data.")).color(ui.visuals().error_fg_color)).wrap());
    }
    if let Some(error) = receipt_text(&receipt["error"]) {
        ui.add(
            egui::Label::new(
                egui::RichText::new(safe_message(error, 4000, locale))
                    .color(ui.visuals().error_fg_color),
            )
            .wrap(),
        );
    }
    if let Some(warnings) = receipt["warnings"].as_array() {
        for warning_text in warnings.iter().take(8).filter_map(receipt_text) {
            ui.add(
                egui::Label::new(
                    egui::RichText::new(safe_message(warning_text, 800, locale)).color(warning),
                )
                .wrap(),
            );
        }
        if warnings.len() > 8 {
            ui.small(translations::text(locale, "Showing the first 8 of {} reported warnings. All fields remain in the technical result.").replace("{}", &warnings.len().to_string()));
        }
    }
}

impl Desktop {
    fn archive_transfer_history(&self, ui: &mut egui::Ui) {
        let rows: Vec<_> = self
            .background_results
            .values()
            .rev()
            .filter(|result| result.scope_id == self.scope_id)
            .filter_map(|result| Some((ArchiveKind::from_label(&result.label)?, &result.result)))
            .take(8)
            .collect();
        if rows.is_empty() {
            return;
        }
        ui.label(theme::title(
            translations::text(self.locale, "Recent background transfers"),
            14.0,
        ));
        let width = ui.available_width();
        let name_width = width * 0.58;
        let status_width = (width - name_width - 12.0).max(0.0);
        egui::Grid::new("archive_transfer_history")
            .num_columns(2)
            .striped(true)
            .spacing([12.0, 4.0])
            .show(ui, |ui| {
                ui.strong(translations::text(self.locale, "Transfer"));
                ui.strong(translations::text(self.locale, "Result"));
                ui.end_row();
                for (kind, result) in rows {
                    let outcome = if result_outcome_unknown(result) {
                        ArchiveOutcome::Unknown
                    } else {
                        result.as_ref().map_or(ArchiveOutcome::Failed, |receipt| {
                            receipt_outcome(kind, receipt)
                        })
                    };
                    ui.add_sized(
                        [name_width, 0.0],
                        egui::Label::new(kind.title(self.locale)).wrap(),
                    );
                    ui.add_sized(
                        [status_width, 0.0],
                        egui::Label::new(translations::text(self.locale, outcome.label(kind)))
                            .wrap(),
                    );
                    ui.end_row();
                }
            });
    }

    pub(crate) fn dismiss_revealed_archive_password(&mut self) {
        if self.reveal_trace
            && ArchiveKind::from_label(&self.snapshot_view) == Some(ArchiveKind::Diagnostics)
        {
            self.reveal_trace = false;
            if let Some(fields) = self.snapshot.as_mut().and_then(Value::as_object_mut) {
                fields.remove("archive_password");
            }
        }
    }

    pub(crate) fn render_archive_result(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        if self.current() != "Project and diagnostics archives" {
            return false;
        }
        if let Some((kind, request_id)) = self.operations.iter().find_map(|operation| {
            if operation.scope_id != self.scope_id {
                return None;
            }
            let kind = operation
                .key
                .strip_prefix("mutation:")
                .and_then(|key| key.split_once(':'))
                .and_then(|(name, _)| ArchiveKind::from_operation(name))
                .or_else(|| ArchiveKind::from_label(&operation.label))?;
            Some((kind, operation.request_id))
        }) {
            self.dismiss_revealed_archive_password();
            let progress = self
                .transfer_progress
                .lock()
                .ok()
                .and_then(|progress| progress.get(&request_id).cloned());
            if let Some(progress) = progress {
                let detail = if progress.total > 0 && progress.completed > progress.total {
                    "Transfer byte counts do not match. Waiting for the result."
                } else if progress.total > 0 && progress.completed == progress.total {
                    "Transfer finished. Waiting for confirmation."
                } else if progress.total == 0 {
                    "Waiting for transfer details."
                } else {
                    "Transfer in progress."
                };
                theme::empty_state(ui, kind.title(self.locale), translations::text(self.locale, detail));
                let direction = translations::text(
                    self.locale,
                    if progress.direction == "upload" {
                        "Uploading archive"
                    } else {
                        "Downloading archive"
                    },
                );
                if progress.total > 0 && progress.completed <= progress.total {
                    theme::meter(ui, progress.fraction(), Some(&format!(
                        "{direction}: {} / {} B",
                        progress.completed, progress.total,
                    )), 280.0, theme::accent(ui));
                } else {
                    ui.label(format!("{direction}: {} B", progress.completed));
                }
            } else {
                theme::empty_state(
                    ui,
                    kind.title(self.locale),
                    translations::text(self.locale, "Waiting for transfer details."),
                );
            }
            ui.small(translations::text(
                self.locale,
                "This transfer cannot be stopped from this window. Wait for its result.",
            ));
            self.archive_transfer_history(ui);
            return true;
        }
        let Some(kind) = ArchiveKind::from_label(&self.snapshot_view) else {
            self.archive_transfer_history(ui);
            return false;
        };
        // Diagnostics keep their explicit password controls even in raw mode.
        if self.raw_view && kind != ArchiveKind::Diagnostics {
            return false;
        }
        let Some(receipt) = self.snapshot.as_ref() else {
            return false;
        };
        let outcome = receipt_outcome(kind, receipt);
        let state = translations::text(self.locale, outcome.label(kind));
        let color = match outcome {
            ArchiveOutcome::Complete => theme::status_color(ui, Some(true)),
            ArchiveOutcome::Incomplete | ArchiveOutcome::Cancelled | ArchiveOutcome::Unknown => {
                ui.visuals().warn_fg_color
            }
            ArchiveOutcome::Failed | ArchiveOutcome::NotStarted => ui.visuals().error_fg_color,
        };
        let back_to_actions = theme::quiet_button(
            ui,
            translations::text(self.locale, "Back to archive actions"),
        )
        .clicked();
        let mut close_password = back_to_actions && self.reveal_trace;
        let mut verify_project_indexing = false;
        let imported_root = if kind == ArchiveKind::Import {
            receipt_text(&receipt["desktop_transfer"]["root"])
                .or_else(|| receipt_text(&receipt["root"]))
                .map(str::to_owned)
        } else {
            None
        };
        let can_verify_project_indexing = self.can_navigate();
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(theme::title(kind.title(self.locale), 20.0));
                theme::badge(ui, state, color);
                if receipt["cleanup_pending"] == true {
                    theme::badge(ui, translations::text(self.locale, "Cleanup pending"), ui.visuals().warn_fg_color);
                }
            });
            receipt_warnings(ui, kind, receipt, &outcome, self.locale);
            let file_label = if kind == ArchiveKind::Import {
                "Source ZIP"
            } else if outcome == ArchiveOutcome::Complete {
                "Saved ZIP"
            } else {
                "Requested ZIP destination"
            };
            path_fact(ui, self.locale, translations::text(self.locale, file_label), receipt_path(kind, receipt), translations::text(self.locale, "Copy ZIP path"));
            ui.small(format!("{}: {}", if kind == ArchiveKind::Import { translations::text(self.locale, "Uploaded") } else { translations::text(self.locale, "Written") }, archive_size_locale(receipt_bytes(kind, receipt), self.locale)));
            if kind == ArchiveKind::Import {
                path_fact(ui, self.locale, translations::text(self.locale, "Reported destination project"), receipt_text(&receipt["root"]), translations::text(self.locale, "Copy destination path"));
                if receipt["root"].is_null() || destination_mismatch(receipt) {
                    path_fact(ui, self.locale, translations::text(self.locale, "Reviewed project"), receipt_text(&receipt["desktop_transfer"]["root"]), translations::text(self.locale, "Copy reviewed path"));
                }
                ui.add_space(6.0);
                import_counts(ui, receipt, self.locale);
                if outcome == ArchiveOutcome::Complete {
                    ui.separator();
                    ui.small(translations::text(self.locale, import_indexing_message(&receipt)));
                    verify_project_indexing = ui
                        .add_enabled(
                            can_verify_project_indexing,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Verify indexing in Projects",
                            )),
                        )
                        .clicked();
                }
            } else if kind == ArchiveKind::Export {
                path_fact(ui, self.locale, translations::text(self.locale, "Exported project"), receipt_text(&receipt["desktop_transfer"]["root"]), translations::text(self.locale, "Copy project path"));
            }
            if kind == ArchiveKind::Diagnostics && outcome == ArchiveOutcome::Complete && !close_password {
                ui.separator();
                ui.group(|ui| {
                    ui.label(egui::RichText::new(translations::text(
                        self.locale,
                        "This encrypted archive may contain sensitive traces, paths, tasks, and memories. Store it privately and share it only with trusted recipients.",
                    )).strong());
                });
                if let Some(password) = receipt_text(&receipt["archive_password"]) {
                    ui.small(translations::text(self.locale, "Save the password separately. Closing its display discards it."));
                    if self.reveal_trace {
                        close_password = ui.button(translations::text(self.locale, "Hide and discard archive password")).clicked();
                    } else if theme::primary_button(ui, translations::text(self.locale, "Reveal archive password")).clicked() {
                        self.reveal_trace = true;
                    }
                    if self.reveal_trace && !close_password {
                        ui.add(egui::Label::new(egui::RichText::new(password).monospace()).wrap());
                        if theme::primary_button(ui, translations::text(self.locale, "Copy archive password")).clicked() {
                            ctx.copy_text(password.to_owned());
                        }
                    }
                } else {
                    ui.small(translations::text(self.locale, "Archive password unavailable. A saved copy is required to recover the archive."));
                }
            }
            ui.collapsing(translations::text(self.locale, "Receipt details"), |ui| {
                for (title, value) in [
                    ("Import ID", &receipt["import_id"]),
                    ("Workspace", &receipt["workspace"]),
                    ("Hub version", &receipt["version"]),
                    ("Reported status", &receipt["status"]),
                    ("Error code", &receipt["error_code"]),
                ] {
                    if let Some(value) = receipt_text(value) {
                        ui.add(egui::Label::new(format!("{}: {}", translations::text(self.locale, title), safe_message(value, 4000, self.locale))).wrap());
                    }
                }
                if let Some(status) = receipt["desktop_transfer"]["http_status"].as_u64() {
                    ui.label(format!("{}: {status}", translations::text(self.locale, "HTTP status")));
                }
            });
        });
        if close_password {
            self.dismiss_revealed_archive_password();
        }
        if verify_project_indexing {
            self.open_project_view(
                ctx,
                imported_root.unwrap_or_else(|| self.repo.clone()),
                "Projects",
            );
        }
        if back_to_actions {
            self.raw_view = false;
            self.shell.expanded_actions = false;
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique(("workspace_panel", self.scope_id, self.current())),
                    true,
                )
            });
        }
        self.archive_transfer_history(ui);
        true
    }
}

fn import_indexing_message(receipt: &Value) -> &'static str {
    match receipt["indexing_status"].as_str() {
        Some("queued") => "Only included index data was restored. Indexing is queued; keep source files in the target and check Projects before symbol search.",
        Some("not_configured") => "Only included index data was restored. Indexing is not configured; check Projects for available data.",
        Some("complete") => "Only included index data was restored. Hub reports indexing complete; check Projects for the data you need.",
        _ if receipt["reindex_required"] == true => "Only included index data was restored. Reindexing is required; check Projects for its status.",
        _ if receipt["reindex_required"] == false => "Only included index data was restored. Reindexing was not reported as required; check Projects for its status.",
        _ => "Only included index data was restored. Indexing status is unknown; check Projects before relying on search.",
    }
}

#[cfg(test)]
mod auto_open_receipt_tests {
    use super::should_auto_open_archive_receipt;
    use serde_json::json;

    #[test]
    fn completed_diagnostics_open_the_password_receipt_only_in_the_original_view() {
        let receipt = json!({
            "success": true, "file": "C:/exports/support.zip", "bytes": 128,
            "archive_password": "fixture-password",
            "desktop_transfer": {"operation": "diagnostics_export", "http_status": 200}
        });
        let should_open = |view, scope, same_view, form, value: &serde_json::Value| {
            should_auto_open_archive_receipt(
                "Export encrypted diagnostics", view, scope, same_view, form, value,
            )
        };
        let view = "Project and diagnostics archives";
        assert!(should_open(view, true, true, true, &receipt));
        assert!(!should_open("Projects", true, true, true, &receipt));
        assert!(!should_open(view, false, true, true, &receipt));
        assert!(!should_open(view, true, false, true, &receipt));
        assert!(!should_open(view, true, true, false, &receipt));
        for invalid in [
            json!({"success": false}),
            json!({"success": true, "file": "C:/exports/support.zip"}),
            json!({"success": true, "file": "C:/exports/support.zip", "bytes": 128,
                "desktop_transfer": {"operation": "bundle_export"}}),
            json!({"success": true, "file": "C:/exports/support.zip", "bytes": 128,
                "desktop_transfer": {"operation": "diagnostics_export", "file": "C:/exports/other.zip", "bytes": 128}}),
            json!({"success": true, "file": "C:/exports/support.zip", "bytes": 128,
                "desktop_transfer": {"operation": "diagnostics_export", "bytes": 64}}),
            json!({"success": true, "file": "C:/exports/support.zip", "bytes": 128,
                "desktop_transfer": {"operation": "diagnostics_export", "bytes": 0}}),
        ] {
            assert!(!should_open(view, true, true, true, &invalid));
        }
    }

    #[test]
    fn only_a_complete_saved_project_export_receipt_is_eligible_for_auto_open() {
        let valid = json!({
            "success": true,
            "file": "C:/exports/project.zip",
            "desktop_transfer": {"operation": "bundle_export"}
        });
        let should_open = |label, current, same_scope, same_view, workspace, receipt: &serde_json::Value| {
            should_auto_open_archive_receipt(
                label, current, same_scope, same_view, workspace, receipt,
            )
        };
        assert!(should_open(
            "Export project", "Project and diagnostics archives", true, true, true, &valid
        ));
        assert!(!should_open(
            "Export project", "Projects", true, true, true, &valid
        ));
        assert!(!should_open(
            "Export project", "Project and diagnostics archives", false, true, true, &valid
        ));
        assert!(!should_open(
            "Export project", "Project and diagnostics archives", true, false, true, &valid
        ));
        assert!(!should_open(
            "Export project", "Project and diagnostics archives", true, true, false, &valid
        ));

        for invalid in [
            json!({"success": true, "desktop_transfer": {"operation": "bundle_export"}}),
            json!({"success": true, "file": "C:/exports/project.zip", "desktop_transfer": {"operation": "diagnostics_export"}}),
            json!({"success": true, "file": "C:/exports/project.zip", "status": "incomplete", "desktop_transfer": {"operation": "bundle_export"}}),
            json!({"success": true, "file": "C:/exports/project.zip", "in_progress": true, "desktop_transfer": {"operation": "bundle_export"}}),
        ] {
            assert!(!should_open(
                "Export project", "Project and diagnostics archives", true, true, true, &invalid
            ), "{invalid}");
        }
    }
}

#[cfg(test)]
#[path = "archive_results_tests.rs"]
mod tests;
