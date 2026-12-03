//! Readable receipts for explicit archive transfers. No action replays a transfer.
use super::super::*;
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

    fn title(self) -> &'static str {
        match self {
            Self::Export => "Project export",
            Self::Import => "Project import",
            Self::Diagnostics => "Encrypted support archive",
        }
    }
}

#[derive(Debug, PartialEq)]
enum ArchiveOutcome {
    Complete,
    Incomplete,
    Failed,
    NotStarted,
    Unknown,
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
                || (kind != ArchiveKind::Import && receipt_path(kind, receipt).is_none())))
    {
        ArchiveOutcome::Unknown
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

fn archive_size(bytes: Option<u64>) -> String {
    let Some(bytes) = bytes else {
        return "Not reported".into();
    };
    if bytes >= 1024 * 1024 * 1024 {
        format!(
            "{:.2} GiB · {bytes} bytes",
            bytes as f64 / (1024.0 * 1024.0 * 1024.0)
        )
    } else if bytes >= 1024 * 1024 {
        format!(
            "{:.2} MiB · {bytes} bytes",
            bytes as f64 / (1024.0 * 1024.0)
        )
    } else if bytes >= 1024 {
        format!("{:.1} KiB · {bytes} bytes", bytes as f64 / 1024.0)
    } else {
        format!("{bytes} bytes")
    }
}

fn safe_message(text: &str, limit: usize) -> String {
    let clipped = text
        .char_indices()
        .nth(8192)
        .map(|(index, _)| &text[..index]);
    let safe = inspector::sanitized_record(&json!(clipped.unwrap_or(text)));
    let text = safe.as_str().unwrap_or("Details unavailable");
    let mut chars = text.chars();
    let mut bounded: String = chars.by_ref().take(limit).collect();
    if chars.next().is_some() || clipped.is_some() {
        bounded.push('…');
    }
    bounded
}

fn path_fact(ui: &mut egui::Ui, title: &str, path: Option<&str>, copy_label: &str) {
    ui.horizontal_wrapped(|ui| {
        ui.small(title);
        if let Some(path) = path {
            if ui.small_button(copy_label).clicked() {
                ui.ctx().copy_text(path.to_owned());
            }
        }
    });
    ui.add(
        egui::Label::new(egui::RichText::new(path.unwrap_or("Not reported")).monospace()).wrap(),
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

fn import_counts(ui: &mut egui::Ui, receipt: &Value) {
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
        ui.small("Restored counts were not reported.");
        return;
    }
    let columns = if ui.available_width() >= 680.0 { 4 } else { 2 };
    for row in metrics.chunks(columns) {
        ui.columns(columns, |uis| {
            for (ui, (label, key)) in uis.iter_mut().zip(row) {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(*label)
                            .size(12.0)
                            .color(theme::muted(ui)),
                    )
                    .wrap(),
                );
                ui.label(theme::title(
                    receipt[*key]
                        .as_u64()
                        .map_or_else(|| "Not reported".into(), |count| count.to_string()),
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
) {
    let warning = ui.visuals().warn_fg_color;
    if *outcome == ArchiveOutcome::Incomplete {
        ui.add(egui::Label::new(egui::RichText::new(if receipt["recovery_pending"] == true {
            "Import recovery is pending. Some data may already have been restored. Check the project's state before starting another import."
        } else {
            "The Hub reported an incomplete transfer. Check the recorded result before starting another transfer."
        }).color(warning)).wrap());
    } else if *outcome == ArchiveOutcome::Unknown {
        ui.add(egui::Label::new(egui::RichText::new("Completion could not be established from this receipt. Check the destination and current Hub state before trying again.").color(warning)).wrap());
    }
    if receipt["cleanup_pending"] == true {
        ui.add(egui::Label::new(egui::RichText::new("Temporary import files still await cleanup. The import result and restored counts are shown separately below.").color(warning)).wrap());
    }
    if receipt["degraded"] == true && receipt["recovery_pending"] != true {
        ui.add(
            egui::Label::new(
                egui::RichText::new("The Hub marked this result as degraded.").color(warning),
            )
            .wrap(),
        );
    }
    if kind == ArchiveKind::Import && destination_mismatch(receipt) {
        ui.add(egui::Label::new(egui::RichText::new("The reported destination differs from the reviewed project. Inspect both paths before using the restored data.").color(ui.visuals().error_fg_color)).wrap());
    }
    if let Some(error) = receipt_text(&receipt["error"]) {
        ui.add(
            egui::Label::new(
                egui::RichText::new(safe_message(error, 4000)).color(ui.visuals().error_fg_color),
            )
            .wrap(),
        );
    }
    if let Some(warnings) = receipt["warnings"].as_array() {
        for warning_text in warnings.iter().take(8).filter_map(receipt_text) {
            ui.add(
                egui::Label::new(
                    egui::RichText::new(safe_message(warning_text, 800)).color(warning),
                )
                .wrap(),
            );
        }
        if warnings.len() > 8 {
            ui.small(format!("Showing the first 8 of {} reported warnings. All fields remain in the technical result.", warnings.len()));
        }
    }
}

impl Desktop {
    pub(crate) fn render_archive_result(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        if self.current() != "Project and diagnostics archives" {
            return false;
        }
        let Some(kind) = ArchiveKind::from_label(&self.snapshot_view) else {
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
        let (state, color) = match outcome {
            ArchiveOutcome::Complete => (
                if kind == ArchiveKind::Import {
                    "Import completed"
                } else {
                    "Archive saved"
                },
                theme::status_color(ui, Some(true)),
            ),
            ArchiveOutcome::Incomplete => ("Incomplete", ui.visuals().warn_fg_color),
            ArchiveOutcome::Failed => ("Failed", ui.visuals().error_fg_color),
            ArchiveOutcome::NotStarted => ("Not started", ui.visuals().error_fg_color),
            ArchiveOutcome::Unknown => ("Outcome unknown", ui.visuals().warn_fg_color),
        };
        let back_to_actions = theme::quiet_button(ui, "Back to archive actions").clicked();
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(theme::title(kind.title(), 20.0));
                theme::badge(ui, state, color);
                if receipt["cleanup_pending"] == true {
                    theme::badge(ui, "Cleanup pending", ui.visuals().warn_fg_color);
                }
            });
            receipt_warnings(ui, kind, receipt, &outcome);
            let file_label = if kind == ArchiveKind::Import {
                "Source ZIP"
            } else if outcome == ArchiveOutcome::Complete {
                "Saved ZIP"
            } else {
                "Requested ZIP destination"
            };
            path_fact(ui, file_label, receipt_path(kind, receipt), "Copy ZIP path");
            ui.small(format!("{}: {}", if kind == ArchiveKind::Import { "Uploaded" } else { "Written" }, archive_size(receipt_bytes(kind, receipt))));
            if kind == ArchiveKind::Import {
                path_fact(ui, "Reported destination project", receipt_text(&receipt["root"]), "Copy destination path");
                if receipt["root"].is_null() || destination_mismatch(receipt) {
                    path_fact(ui, "Reviewed project", receipt_text(&receipt["desktop_transfer"]["root"]), "Copy reviewed path");
                }
                ui.add_space(6.0);
                import_counts(ui, receipt);
            } else if kind == ArchiveKind::Export {
                path_fact(ui, "Exported project", receipt_text(&receipt["desktop_transfer"]["root"]), "Copy project path");
            }
            if kind == ArchiveKind::Diagnostics {
                ui.separator();
                ui.small("Keep the password separately from the archive. It is available only while this receipt is retained.");
                if let Some(password) = receipt_text(&receipt["archive_password"]) {
                    ui.checkbox(&mut self.reveal_trace, "Reveal archive password");
                    if self.reveal_trace {
                        ui.add(egui::Label::new(egui::RichText::new(password).monospace()).wrap());
                        if ui.button("Copy archive password").clicked() {
                            ctx.copy_text(password.to_owned());
                        }
                    }
                } else if outcome == ArchiveOutcome::Complete {
                    ui.colored_label(ui.visuals().warn_fg_color, "Archive password not supplied; do not assume the archive is recoverable.");
                }
            }
            ui.collapsing("Receipt details", |ui| {
                for (title, value) in [
                    ("Import ID", &receipt["import_id"]),
                    ("Workspace", &receipt["workspace"]),
                    ("Hub version", &receipt["version"]),
                    ("Reported status", &receipt["status"]),
                    ("Error code", &receipt["error_code"]),
                ] {
                    if let Some(value) = receipt_text(value) {
                        ui.add(egui::Label::new(format!("{title}: {}", safe_message(value, 4000))).wrap());
                    }
                }
                if let Some(status) = receipt["desktop_transfer"]["http_status"].as_u64() {
                    ui.label(format!("HTTP status: {status}"));
                }
            });
        });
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
        true
    }
}

#[cfg(test)]
#[path = "archive_results_tests.rs"]
mod tests;
