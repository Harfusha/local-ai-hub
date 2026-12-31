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

    // Cached view filters outlive the selected UI language. A status chip's
    // exact label remains a status selection in either supported locale.
    fn from_filter(filter: &str) -> Option<Self> {
        [Self::Failed, Self::Warning, Self::Passed, Self::Disabled, Self::Unreported]
            .into_iter()
            .find(|verdict| {
                [crate::settings::Locale::English, crate::settings::Locale::Czech]
                    .into_iter()
                    .any(|locale| verdict.label(locale) == filter)
            })
    }

    fn color(self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Failed => ui.visuals().error_fg_color,
            Self::Warning => ui.visuals().warn_fg_color,
            Self::Unreported => theme::series_color(ui, 2),
            Self::Disabled => ui.visuals().weak_text_color(),
            Self::Passed => theme::status_color(ui, Some(true)),
        }
    }
}

fn related_workspace(component: &str) -> Option<(&'static str, &'static str)> {
    match component {
        "Inference Backend (Ollama)" => Some(("Inspect Ollama", "Ollama management")),
        "Inference Backend (llama.cpp)" | "Inference Backend (Basalt)" | "Inference Backend" => {
            Some(("Inspect model configuration", "Model configuration"))
        }
        "NVIDIA GPU" => Some(("Inspect GPU", "GPU")),
        "SQLite Databases" => Some(("Inspect agent storage", "Agent storage")),
        "Preprocessor" => Some(("Inspect projects", "Projects")),
        _ => None,
    }
}

fn component_title(component: &str, locale: crate::settings::Locale) -> &str {
    let czech = locale == crate::settings::Locale::Czech;
    match component {
        "Inference Backend (Ollama)" => "Ollama",
        "Inference Backend (llama.cpp)" => "llama.cpp",
        "Inference Backend (Basalt)" => "Basalt",
        "NVIDIA GPU" => translations::text(locale, "GPU"),
        "Inference Backend" if czech => "Modely",
        "SQLite Databases" if czech => "Databáze SQLite",
        "Preprocessor" if czech => "Indexování projektů",
        _ => component,
    }
}

fn gpu_summary(detail: &str, locale: crate::settings::Locale) -> Option<String> {
    // run_doctor serializes vendor-neutral telemetry into this exact legacy
    // string, with integer zero defaults when fields are absent. An actual
    // NVIDIA temperature is a float (even measured zero is "0.0"), or None.
    // Keep incompatible/older noncanonical details untouched and keep all
    // original evidence in the check details menu and copy action.
    let (name, usage) = detail.rsplit_once(" · ")?;
    let (pair, temperature) = usage.split_once(" MB VRAM (")?;
    let temperature = temperature.strip_suffix("°C)")?;
    let (used, total) = pair.split_once(" / ")?;
    let used_mb = used.parse::<u64>().ok()?;
    let total_mb = total.parse::<u64>().ok()?;
    if name.trim().is_empty()
        || used != used_mb.to_string()
        || total != total_mb.to_string()
        || used_mb > total_mb
    {
        return None;
    }
    let missing_temperature = matches!(temperature, "0" | "None");
    if !missing_temperature && !temperature.parse::<f64>().ok().is_some_and(f64::is_finite) {
        return None;
    }
    if name == "N/A" && used_mb == 0 && total_mb == 0 && temperature == "0" {
        return Some(translations::text(locale, "GPU telemetry not reported").to_owned());
    }
    let memory = if total_mb == 0 {
        translations::text(locale, "VRAM usage and capacity not reported").to_owned()
    } else if used_mb == 0 && missing_temperature {
        format!(
            "{} · {}",
            translations::text(locale, "Reported VRAM capacity: {} MB").replacen("{}", total, 1),
            translations::text(locale, "VRAM usage not verified"),
        )
    } else {
        format!("{pair} MB VRAM")
    };
    let temperature = if missing_temperature {
        translations::text(locale, "Temperature not reported").to_owned()
    } else {
        format!("{temperature}°C")
    };
    Some(format!("{name} · {memory} · {temperature}"))
}

fn check_summary(component: &str, detail: &str, locale: crate::settings::Locale) -> String {
    if component == "NVIDIA GPU" {
        if let Some(summary) = gpu_summary(detail, locale) {
            return summary;
        }
    }
    if locale != crate::settings::Locale::Czech {
        return detail.to_owned();
    }
    match component {
        "Inference Backend (Ollama)" => detail
            .replace("Combined installed inventory: unavailable", "Společný seznam modelů není dostupný")
            .replace("Combined installed inventory: ", "Instalované modely celkem · ")
            .replace("Installed models: ", "Instalované modely · "),
        "Inference Backend (llama.cpp)" if detail.starts_with("Selected provider: ") => detail
            .replacen("Selected provider: ", "", 1)
            .replacen("(managed)", "(spravováno)", 1)
            .replacen("; server online", " · Server je online", 1)
            .replacen("; server unavailable", " · Server není dostupný", 1)
            .replacen("; execution device: device unreported", " · Zařízení neuvedeno", 1)
            .replacen("; execution device: ", " · ", 1),
        "Inference Backend (Basalt)" => detail
            .replace("Installed identity verified: ", "Ověřené modely · ")
            .replace("Installed inventory unavailable or incomplete (", "Neúplný nebo nedostupný seznam (")
            .replace(" configured)", " nastaveno)")
            .replace("; residency not checked", " · Načtení do paměti neověřeno"),
        "Inference Backend" if detail == "Ollama and llama.cpp are disabled." => "Ollama a llama.cpp jsou vypnuté.".to_owned(),
        "SQLite Databases" => detail.split_once(" active databases in ")
            .map(|(count, folder)| format!("Aktivní databáze · {count} · {folder}"))
            .unwrap_or_else(|| detail.to_owned()),
        "Preprocessor" => detail.strip_suffix(" projects tracked")
            .map(|count| format!("Sledované projekty · {count}"))
            .unwrap_or_else(|| detail.to_owned()),
        _ => detail.to_owned(),
    }
}

fn diagnostic_vram(detail: &str) -> Option<f32> {
    let (_, usage) = detail.rsplit_once(" · ")?;
    let (pair, _) = usage.split_once(" MB VRAM (")?;
    let (used, total) = pair.split_once(" / ")?;
    let used = used.parse::<u64>().ok()?;
    let total = total.parse::<u64>().ok()?;
    // The producer can use zero as a placeholder for missing telemetry.
    (used > 0 && used <= total).then(|| used as f32 / total as f32)
}

fn check_matches(check: &Value, needle: &str, locale: crate::settings::Locale) -> bool {
    if needle.is_empty() {
        return true;
    }
    let component = check["component"].as_str().unwrap_or_default();
    let raw = check["detail"].as_str().unwrap_or_default();
    let matches = |s: &str| s.to_lowercase().contains(needle);
    matches(component) || matches(component_title(component, locale))
        || matches(raw) || matches(check["status"].as_str().unwrap_or_default())
        || matches(Verdict::observed(check).label(locale))
        || matches(&check_summary(component, raw, locale))
}

#[test]
fn diagnostic_filter_understands_czech_and_preserves_original_evidence() {
    let check = serde_json::json!({"component":"Preprocessor", "status":"OK", "detail":"70 projects tracked"});
    let locale = crate::settings::Locale::Czech;
    for needle in ["preprocessor", "indexování", "v pořádku", "sledované projekty", "70 projects tracked"] {
        assert!(check_matches(&check, needle, locale), "{needle}");
    }
    assert!(!check_matches(&check, "unknown", locale));
    assert_eq!(diagnostic_vram("GPU · 512 / 1024 MB VRAM (44°C)"), Some(0.5));
    assert_eq!(diagnostic_vram("GPU · 0 / 0 MB VRAM (0°C)"), None);
    assert_eq!(diagnostic_vram("GPU · 2048 / 1024 MB VRAM (0°C)"), None);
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
        let mut filter_choice = None;
        let czech = self.locale == crate::settings::Locale::Czech;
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
            let parts = [Verdict::Failed, Verdict::Warning, Verdict::Passed, Verdict::Disabled, Verdict::Unreported]
                .map(|verdict| {
                    let count = checks.map_or(0, |items| {
                        items.iter().filter(|check| Verdict::observed(check) == verdict).count()
                    });
                    (verdict.label(self.locale), count as u64, verdict.color(ui))
                });
            if parts.iter().filter(|(_, count, _)| *count > 0).count() > 1 {
                theme::distribution_track(ui, &parts);
            }
            ui.horizontal_wrapped(|ui| {
                if let Some(checks) = checks.filter(|checks| !checks.is_empty()) {
                    let selected_status = Verdict::from_filter(&self.filter);
                    for (label, count, color) in parts {
                        if count > 0 {
                            let active = selected_status.is_some_and(|status| status.label(self.locale) == label);
                            let text = egui::RichText::new(format!("{label}: {count}")).color(color).strong();
                            let response = ui.add(egui::Button::selectable(active, text)).on_hover_text(
                                match (czech, active) {
                                    (true, true) => "Zobrazit všechny kontroly",
                                    (true, false) => "Zobrazit jen tento stav",
                                    (false, true) => "Show all checks",
                                    (false, false) => "Show only this status",
                                }
                            );
                            if response.clicked() {
                                filter_choice = Some(if active { String::new() } else { label.to_owned() });
                            }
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
        if let Some(filter) = filter_choice {
            self.filter = filter;
        }
        ui.add_space(12.0);
        match checks {
            None => theme::empty_state(ui, translations::text(self.locale, "Check results unavailable"), translations::text(self.locale, "The response did not contain a check list. Run the checks again to obtain an observed result.")),
            Some(checks) if checks.is_empty() => theme::empty_state(ui, translations::text(self.locale, "No checks reported"), translations::text(self.locale, "An empty report does not establish that the Hub is healthy.")),
            Some(checks) => {
                let needle = self.filter.trim().to_lowercase();
                let selected_status = Verdict::from_filter(&self.filter);
                let mut matching: Vec<_> = checks.iter().enumerate().filter(|(_, check)| {
                    if let Some(status) = selected_status {
                        return Verdict::observed(check) == status;
                    }
                    check_matches(check, &needle, self.locale)
                }).collect();
                matching.sort_by_key(|(_, check)| Verdict::observed(check));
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
                matching.truncate(MAX_CHECKS);
                let columns = if ui.available_width() >= 820.0 { 2 } else { 1 };
                for row in matching.chunks(columns) {
                    ui.columns(row.len(), |cells| {
                        for (ui, &(index, check)) in cells.iter_mut().zip(row) {
                            ui.push_id(("diagnostic_check", self.scope_id, index, check["component"].as_str()), |ui| {
                                theme::card(ui).inner_margin(10).show(ui, |ui| {
                                    ui.set_min_width(ui.available_width());
                                    let component = check["component"].as_str().filter(|text| !text.trim().is_empty())
                                        .unwrap_or(translations::text(self.locale, "Component not reported"));
                                    let verdict = Verdict::observed(check);
                                    ui.horizontal_wrapped(|ui| {
                                        theme::badge(ui, verdict.label(self.locale), verdict.color(ui));
                                        let title = component_title(component, self.locale);
                                        ui.add(egui::Label::new(theme::title(bounded_text(title, 256).0, 16.0)).wrap());
                                    });
                                    if verdict == Verdict::Unreported {
                                        if let Some(status) = check["status"].as_str().filter(|status| !status.is_empty()) {
                                            ui.small(format!("{}: {}", translations::text(self.locale, "Unrecognized reported status"), bounded_text(status, 128).0));
                                        }
                                    }
                                    if let Some(detail) = check["detail"].as_str().filter(|text| !text.trim().is_empty()) {
                                        let (text, truncated) = bounded_text(detail, MAX_DETAIL_CHARS);
                                        let summary = check_summary(component, &text, self.locale);
                                        let (brief, more) = bounded_text(&summary, 140);
                                        ui.add(egui::Label::new(if more { format!("{brief}…") } else { brief }).wrap());
                                        if component == "NVIDIA GPU" && verdict == Verdict::Passed {
                                            if let Some(usage) = diagnostic_vram(detail) {
                                                let tint = theme::series_color(ui, 2);
                                                theme::progress_track(ui, usage, ui.available_width(), tint)
                                                    .on_hover_text(format!("VRAM · {:.1}%", usage * 100.0));
                                            }
                                        }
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
                                        if verdict == Verdict::Failed && related_workspace(component).is_none()
                                            && ui.add_enabled(self.can_navigate(), egui::Button::new(translations::text(self.locale, "Open service logs"))).clicked() {
                                            open_logs = true;
                                        }
                                        let label = if czech { "Detail kontroly" } else { "Check details" };
                                        ui.menu_button(label, |ui| {
                                            ui.set_max_width(ui.available_width().min(360.0));
                                            ui.strong(bounded_text(component, 256).0);
                                            if ui.button(translations::text(self.locale, "Copy check details")).clicked() {
                                                ui.ctx().copy_text(serde_json::to_string_pretty(check).unwrap_or_default());
                                                ui.close();
                                            }
                                            if let Some(detail) = check["detail"].as_str() {
                                                egui::ScrollArea::vertical().max_height(190.0).show(ui, |ui| {
                                                    ui.add(egui::Label::new(bounded_text(detail, MAX_DETAIL_CHARS).0).wrap());
                                                });
                                            }
                                        });
                                    });
                                });
                            });
                        }
                    });
                    ui.add_space(6.0);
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
