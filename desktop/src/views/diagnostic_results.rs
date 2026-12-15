//! Dependency checks keep their observed verdict separate from report delivery.
use super::super::*;
#[path = "i18n/diagnostic_results.rs"]
mod translations;

const MAX_CHECKS: usize = 100;
const MAX_DETAIL_CHARS: usize = 4096;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Verdict {
    Failed,
    Warning,
    Unreported,
    Disabled,
    Passed,
}

impl Verdict {
    fn observed(check: &Value) -> Self {
        match check["status"].as_str() {
            Some("FAIL") => Self::Failed,
            Some("WARN") => Self::Warning,
            Some("OFF") => Self::Disabled,
            Some("OK") => Self::Passed,
            _ => Self::Unreported,
        }
    }

    fn label(self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::Failed => translations::text(locale, "Failed"),
            Self::Warning => translations::text(locale, "Warning"),
            Self::Unreported => translations::text(locale, "Unreported"),
            Self::Disabled => translations::text(locale, "Disabled"),
            Self::Passed => translations::text(locale, "Passed"),
        }
    }

    fn color(self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Failed => ui.visuals().error_fg_color,
            Self::Warning | Self::Unreported => ui.visuals().warn_fg_color,
            Self::Disabled => ui.visuals().weak_text_color(),
            Self::Passed => theme::status_color(ui, Some(true)),
        }
    }
}

fn related_workspace(component: &str) -> Option<(&'static str, &'static str)> {
    match component {
        "Inference Backend (Ollama)" => Some(("Inspect Ollama", "Ollama management")),
        "Inference Backend (llama.cpp)" | "Inference Backend" => {
            Some(("Inspect model configuration", "Model configuration"))
        }
        "NVIDIA GPU" => Some(("Inspect GPU", "GPU")),
        "SQLite Databases" => Some(("Inspect agent storage", "Agent storage")),
        "Preprocessor" => Some(("Inspect projects", "Projects")),
        _ => None,
    }
}

fn diagnostic_log_context(locale: crate::settings::Locale, checks: Option<&Vec<Value>>) -> String {
    let Some(checks) = checks else {
        return translations::text(locale, "Diagnostic report").to_owned();
    };
    let failed = checks.iter().filter(|check| Verdict::observed(check) == Verdict::Failed).count();
    let warnings = checks.iter().filter(|check| Verdict::observed(check) == Verdict::Warning).count();
    translations::text(locale, "Diagnostic report · {} failures · {} warnings")
        .replacen("{}", &failed.to_string(), 1)
        .replacen("{}", &warnings.to_string(), 1)
}

fn bounded_text(text: &str, limit: usize) -> (String, bool) {
    let mut chars = text.chars();
    let shown = chars.by_ref().take(limit).collect();
    (shown, chars.next().is_some())
}

impl Desktop {
    pub(crate) fn render_diagnostic_result(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
    ) -> bool {
        if self.current() != "Diagnostics" || self.raw_view {
            return false;
        }
        let running = self.operations.iter().any(|operation| {
            operation.scope_id == self.scope_id && operation.label == "Diagnostics"
        });
        let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Diagnostics")
        else {
            if running {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(translations::text(self.locale, "Running checks…"));
                });
            }
            return running;
        };
        let checks = snapshot["checks"].as_array();
        let mut destination = None;
        let mut open_logs = false;
        let mut focus_export_tab = false;
        let mut rerun = false;
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(
                translations::text(self.locale, "Diagnostic report"),
                16.0,
            ));
            if snapshot["outcome_unknown"] == true {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Run outcome unknown"));
            } else if snapshot["success"] == false {
                ui.colored_label(ui.visuals().error_fg_color, translations::text(self.locale, "Diagnostic run failed"));
            } else if snapshot["success"] != true {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Run outcome not reported"));
            }
            if let Some(error) = snapshot["error"].as_str() {
                ui.add(egui::Label::new(bounded_text(error, MAX_DETAIL_CHARS).0).wrap());
            }
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .ok()
                .map(|duration| duration.as_secs_f64());
            let report_time = records::localized_relative_time(
                self.locale,
                "timestamp",
                &snapshot["timestamp"],
                now,
            );
            ui.horizontal_wrapped(|ui| {
                if let Some(checks) = checks.filter(|checks| !checks.is_empty()) {
                    for verdict in [Verdict::Failed, Verdict::Warning, Verdict::Passed, Verdict::Disabled, Verdict::Unreported] {
                        let count = checks.iter().filter(|check| Verdict::observed(check) == verdict).count();
                        if count > 0 {
                            theme::badge(ui, &format!("{}: {count}", verdict.label(self.locale)), verdict.color(ui));
                        }
                    }
                    if snapshot["success"] == true && snapshot["outcome_unknown"] != true
                    && checks.iter().all(|check| Verdict::observed(check) == Verdict::Passed) {
                        ui.label(translations::text(self.locale, "All reported checks passed."));
                    }
                }
                if let Some(when) = report_time.as_deref() {
                    ui.small(format!("{} · {when}", translations::text(self.locale, "Report recorded")))
                        .on_hover_text(format!("{}: {}", translations::text(self.locale, "Server timestamp"), snapshot["timestamp"]));
                } else {
                    ui.small(translations::text(self.locale, "Report time not supplied."));
                }
            });
            ui.horizontal_wrapped(|ui| {
                rerun = ui.add_enabled(self.can_edit_context() && !running && !self.current_read_is_pending(),
                    egui::Button::new(translations::text(self.locale, if running { "Running checks…" } else { "Run checks again" }))).clicked();
                if ui.add_enabled(self.can_navigate(), egui::Button::new(translations::text(self.locale, "Open service logs"))).clicked() {
                    open_logs = true;
                }
                if ui
                    .add_enabled(
                        self.can_navigate(),
                        egui::Button::new(translations::text(
                            self.locale,
                            "Open diagnostics export",
                        )),
                    )
                    .clicked()
                {
                    destination = view_destination("Project and diagnostics archives");
                    focus_export_tab = destination.is_some();
                }
            });
        });
        ui.add_space(12.0);
        match checks {
            None => theme::empty_state(ui, translations::text(self.locale, "Check results unavailable"), translations::text(self.locale, "The response did not contain a check list. Run the checks again to obtain an observed result.")),
            Some(checks) if checks.is_empty() => theme::empty_state(ui, translations::text(self.locale, "No checks reported"), translations::text(self.locale, "An empty report does not establish that the Hub is healthy.")),
            Some(checks) => {
                let needle = self.filter.to_lowercase();
                let mut matching: Vec<_> = checks.iter().filter(|check| {
                    needle.is_empty() || ["component", "status", "detail"].iter()
                        .any(|field| check[*field].as_str().is_some_and(|text| text.to_lowercase().contains(&needle)))
                }).collect();
                matching.sort_by_key(|check| Verdict::observed(check));
                if matching.is_empty() {
                    theme::empty_state(ui, translations::text(self.locale, "No matching checks"), translations::text(self.locale, "Clear or change the filter to see the report."));
                } else if !needle.is_empty() || matching.len() > MAX_CHECKS {
                    ui.small(
                        translations::text(
                            self.locale,
                            "Showing {} of {} matching checks · {} in the report",
                        )
                        .replacen("{}", &matching.len().min(MAX_CHECKS).to_string(), 1)
                        .replacen("{}", &matching.len().to_string(), 1)
                        .replacen("{}", &checks.len().to_string(), 1),
                    );
                }
                for (index, check) in matching.into_iter().take(MAX_CHECKS).enumerate() {
                    ui.push_id(("diagnostic_check", index), |ui| {
                        theme::card(ui).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            let component = check["component"].as_str().filter(|text| !text.trim().is_empty())
                                .unwrap_or(translations::text(self.locale, "Component not reported"));
                            let verdict = Verdict::observed(check);
                            ui.horizontal_wrapped(|ui| {
                                theme::badge(ui, verdict.label(self.locale), verdict.color(ui));
                                ui.add(egui::Label::new(egui::RichText::new(bounded_text(component, 256).0).strong()).wrap());
                            });
                            if verdict == Verdict::Unreported {
                                if let Some(status) = check["status"].as_str().filter(|status| !status.is_empty()) {
                                    ui.small(format!("{}: {}", translations::text(self.locale, "Unrecognized reported status"), bounded_text(status, 128).0));
                                }
                            }
                            if let Some(detail) = check["detail"].as_str().filter(|text| !text.trim().is_empty()) {
                                let (text, truncated) = bounded_text(detail, MAX_DETAIL_CHARS);
                                ui.add(egui::Label::new(text).wrap());
                                if truncated {
                                    ui.small(translations::text(self.locale, "Showing the first 4,096 characters. Copy check details for the complete recorded value."));
                                }
                            } else {
                                ui.weak(translations::text(self.locale, "No detail supplied for this check."));
                            }
                            ui.horizontal_wrapped(|ui| {
                                if let Some((label, target)) = related_workspace(component) {
                                    if ui.add_enabled(self.can_navigate(), egui::Button::new(translations::text(self.locale, label))).clicked() {
                                        destination = view_destination(target);
                                    }
                                }
                                if ui.small_button(translations::text(self.locale, "Copy check details")).clicked() {
                                    ui.ctx().copy_text(serde_json::to_string_pretty(check).unwrap_or_default());
                                }
                            });
                        });
                    });
                    ui.add_space(8.0);
                }
            }
        }
        if rerun {
            self.refresh(ctx);
        } else if open_logs {
            self.open_error_logs(ctx, diagnostic_log_context(self.locale, checks));
        } else if let Some((page, view)) = destination {
            self.open_destination(ctx, page, view);
            if focus_export_tab {
                super::transfers::focus_diagnostics_export(ctx, self.scope_id);
            }
        }
        true
    }
}

#[cfg(test)]
#[path = "diagnostic_results_tests.rs"]
mod tests;
