//! Readable evaluation evidence and the independent Laya collection pipeline.
use super::super::*;

fn count(value: &Value) -> String {
    value
        .as_u64()
        .map_or_else(|| "Not reported".into(), |value| value.to_string())
}

fn nonnegative(value: &Value) -> Option<f64> {
    value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
}

fn short_text(value: &str) -> String {
    value.chars().take(2048).collect()
}

fn window_label(snapshot: &Value) -> String {
    let window = &snapshot["window"];
    let scope = window["scope"]
        .as_str()
        .or_else(|| snapshot["scope"].as_str());
    let days = window["days"]
        .as_u64()
        .or_else(|| snapshot["window_days"].as_u64());
    match (scope, days.filter(|days| *days > 0)) {
        (Some("window"), Some(days)) => format!("Server window: last {days} days"),
        (Some("process"), _) => "Server window: current Hub process".into(),
        (Some("window"), None) => "Server window length not reported".into(),
        _ => "Server window not reported".into(),
    }
}

fn mean_duration(cohort: &Value) -> String {
    match cohort["records"].as_u64() {
        Some(0) => "No matched tasks".into(),
        Some(_) => nonnegative(&cohort["avg_duration_ms"]).map_or_else(
            || "Not reported".into(),
            |value| {
                if value < 1000.0 {
                    format!("{value:.1} ms")
                } else {
                    format!("{:.2} s", value / 1000.0)
                }
            },
        ),
        None => "Not reported".into(),
    }
}

struct MeasuredRate {
    label: String,
    detail: String,
    value: Option<f32>,
}

fn measured_rate(cohort: &Value, rate_key: &str, sample_key: &str) -> MeasuredRate {
    let samples = cohort[sample_key].as_u64();
    let total = cohort["records"].as_u64();
    let detail = match (samples, total) {
        (Some(samples), Some(total)) => format!("{samples} of {total} matched tasks evaluated"),
        (Some(samples), None) => format!("{samples} measured tasks · cohort total not reported"),
        (None, _) => "Measured sample count not reported".into(),
    };
    let invalid_count = matches!((samples, total), (Some(samples), Some(total)) if samples > total);
    let value = samples
        .filter(|samples| *samples > 0 && !invalid_count)
        .and_then(|_| nonnegative(&cohort[rate_key]))
        .filter(|rate| *rate <= 1.0)
        .map(|rate| rate as f32);
    let label = if invalid_count {
        "Invalid sample count".into()
    } else if samples == Some(0) {
        "Not evaluated".into()
    } else {
        value.map_or_else(
            || "Not reported".into(),
            |rate| format!("{:.1}%", rate * 100.0),
        )
    };
    MeasuredRate {
        label,
        detail,
        value,
    }
}

fn gate_reason(reason: &str) -> String {
    match reason {
        "insufficient_matched_tasks" => "More tasks need results in both cohorts.".into(),
        "missing_quality_or_test_evidence" => {
            "Some matched tasks still need quality or test results.".into()
        }
        "quality_or_test_regression" => "Quality or test outcomes regressed with Hub on.".into(),
        "quality_test_safe_and_faster" => {
            "Matched tasks were faster with no measured quality or test regression.".into()
        }
        "no_duration_improvement" => {
            "The matched tasks did not show a duration improvement.".into()
        }
        "" => "Gate reason not reported.".into(),
        _ => crate::records::column_label(&short_text(reason)),
    }
}

fn report_available(snapshot: &Value) -> bool {
    snapshot["success"] != false
        && snapshot["enabled"] != false
        && snapshot["status"] != "unavailable"
        && snapshot["evaluation"]
            .as_object()
            .is_some_and(|value| !value.is_empty())
}

fn evaluation_card(ui: &mut egui::Ui, title: &str, cohort: &Value, chart_current: bool) {
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        theme::section_heading(ui, title, "Matched task outcomes");
        ui.horizontal_wrapped(|ui| {
            ui.label(format!("Records: {}", count(&cohort["records"])));
            ui.separator();
            ui.label(format!("Mean duration: {}", mean_duration(cohort)));
        });
        ui.add_space(10.0);
        for (title, rate_key, sample_key) in [
            (
                "Quality pass rate",
                "quality_pass_rate",
                "quality_evaluated",
            ),
            ("Test pass rate", "test_pass_rate", "tests_evaluated"),
        ] {
            let rate = measured_rate(cohort, rate_key, sample_key);
            ui.horizontal_wrapped(|ui| {
                ui.strong(title);
                ui.label(theme::title(&rate.label, 20.0));
            });
            ui.small(&rate.detail);
            if chart_current {
                if let Some(value) = rate.value {
                    ui.add(egui::ProgressBar::new(value).desired_height(8.0));
                }
            }
            ui.add_space(12.0);
        }
    });
}

fn collector_stale(snapshot: &Value) -> bool {
    snapshot["snapshot_stale"] == true
        || snapshot["snapshot_warming"] == true
        || snapshot["dependency_status"]["training_capture"]["stale"] == true
        || snapshot["dependency_status"]["training_capture"]["degraded"] == true
}

impl Desktop {
    pub(crate) fn render_model_evaluation(&self, ui: &mut egui::Ui) -> bool {
        if self.current() != "Benchmark"
            || self.snapshot_view != "Evaluation report"
            || self.raw_view
        {
            return false;
        }
        let Some(snapshot) = self.snapshot.as_ref() else {
            return false;
        };
        theme::section_heading(
            ui,
            "Matched Hub on/off evaluation",
            "The latest recorded outcome for each task present in both cohorts",
        );
        ui.small(window_label(snapshot));
        if let Some(generated) = snapshot["generated_at"].as_str() {
            ui.small(format!("Report generated: {}", short_text(generated)));
        }
        if !report_available(snapshot) {
            let reason = if snapshot["enabled"] == false {
                "Telemetry is disabled. Matched evaluation evidence is unavailable."
            } else if snapshot["reason"] == "telemetry_mode_minimal" {
                "Minimal telemetry does not include matched evaluation evidence."
            } else {
                "The Hub did not return matched evaluation evidence."
            };
            theme::empty_state(ui, "Evaluation unavailable", reason);
            return true;
        }
        let evaluation = &snapshot["evaluation"];
        let stale = snapshot["summary_cache_stale"] == true;
        let offline = self.service == Some(false);
        let incomplete = snapshot["detail"]["incomplete"] == true
            || snapshot["detail"]["status"] == "incomplete";
        if stale || offline {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                if offline { "Hub offline · showing the last loaded report." }
                else { "The report includes a retained summary. Refresh before assessing the current gate." },
            );
        }
        if incomplete {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                "The server marked this report's coverage incomplete.",
            );
            if let Some(omitted) = snapshot["detail"]["omitted_sections"].as_array() {
                for reason in omitted.iter().filter_map(Value::as_str).take(16) {
                    ui.small(crate::records::column_label(&short_text(reason)));
                }
            }
        }
        ui.add_space(10.0);
        let gate = &evaluation["gate"];
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(theme::title(
                    format!("{} matched task pairs", count(&evaluation["matched_tasks"])),
                    22.0,
                ));
                let verdict = gate["verdict"].as_str().unwrap_or("not reported");
                let color = if verdict == "promote" && !stale && !offline && !incomplete {
                    theme::status_color(ui, Some(true))
                } else {
                    theme::muted(ui)
                };
                theme::badge(ui, &format!("Server gate: {}", short_text(verdict)), color);
            });
            ui.add(egui::Label::new(gate_reason(gate["reason"].as_str().unwrap_or(""))).wrap());
            ui.small(format!(
                "Minimum matched tasks required by the server gate: {}",
                count(&gate["minimum_matched_tasks"])
            ));
        });
        if evaluation["matched_tasks"].as_u64() == Some(0) {
            ui.add_space(8.0);
            ui.label("No task has a result in both cohorts within this window.");
        }
        ui.add_space(10.0);
        let columns = if ui.available_width() >= 700.0 { 2 } else { 1 };
        ui.columns(columns, |columns| {
            let count = columns.len();
            for (index, (key, title)) in [("hub_on", "Hub on"), ("hub_off", "Hub off")]
                .into_iter()
                .enumerate()
            {
                let ui = &mut columns[index % count];
                evaluation_card(
                    ui,
                    title,
                    &evaluation["cohorts"][key],
                    !stale && !offline && !incomplete,
                );
                ui.add_space(12.0);
            }
        });
        ui.small("Pass rates use only tasks with a recorded quality or test outcome. Unevaluated tasks are excluded from that rate, and the measured counts are shown for each cohort.");
        true
    }

    pub(crate) fn render_laya_capture_summary(&self, ui: &mut egui::Ui) -> bool {
        if self.current() != "Laya capture" || self.snapshot_view != "Laya capture" || self.raw_view
        {
            return false;
        }
        let Some(snapshot) = self.snapshot.as_ref() else {
            return false;
        };
        theme::section_heading(
            ui,
            "Laya training capture",
            "Collector totals for this Hub process, independent of the telemetry period below",
        );
        let Some(stats) = snapshot
            .get("training_capture")
            .filter(|stats| stats.is_object())
        else {
            theme::empty_state(
                ui,
                "Collector status unavailable",
                "The Hub has not reported its training collector state.",
            );
            return true;
        };
        let retained = collector_stale(snapshot) || self.service == Some(false);
        ui.horizontal_wrapped(|ui| {
            let label = match stats["enabled"].as_bool() {
                Some(true) => "Collector enabled",
                Some(false) => "Collector disabled",
                None => "Collector status unknown",
            };
            let color = if stats["enabled"] == true && !retained {
                theme::status_color(ui, Some(true))
            } else {
                theme::muted(ui)
            };
            theme::badge(ui, label, color);
            if retained {
                theme::badge(ui, "Retained observation", ui.visuals().warn_fg_color);
            }
        });
        if retained {
            ui.small(
                "Refresh when the Hub is available to check current collection and queue state.",
            );
        }
        ui.add_space(10.0);
        let columns = if ui.available_width() >= 950.0 {
            5
        } else if ui.available_width() >= 520.0 {
            3
        } else {
            2
        };
        ui.columns(columns, |columns| {
            let count = columns.len();
            for (index, (label, key, detail)) in [
                ("Total samples", "total_samples", "Collected this session"),
                ("Queued", "queue_pending", "Pending at this observation"),
                (
                    "Laya samples",
                    "laya_samples_collected",
                    "Typed decision examples",
                ),
                (
                    "Preference pairs",
                    "dpo_pairs_collected",
                    "DPO training examples",
                ),
                (
                    "Retrieval triplets",
                    "retrieval_triplets_collected",
                    "Retrieval training examples",
                ),
            ]
            .into_iter()
            .enumerate()
            {
                let ui = &mut columns[index % count];
                theme::metric(
                    ui,
                    label,
                    &self::count(&stats[key]),
                    detail,
                    theme::accent(ui),
                );
                ui.add_space(10.0);
            }
        });
        if ["laya_inbox_path", "dpo_inbox_path", "triplet_inbox_path"]
            .iter()
            .any(|key| stats[*key].as_str().is_some_and(|path| !path.is_empty()))
        {
            ui.collapsing("Capture destinations", |ui| {
                for (title, key) in [
                    ("Laya samples", "laya_inbox_path"),
                    ("Preference pairs", "dpo_inbox_path"),
                    ("Retrieval triplets", "triplet_inbox_path"),
                ] {
                    if let Some(path) = stats[key].as_str().filter(|path| !path.is_empty()) {
                        ui.small(title);
                        ui.add(
                            egui::Label::new(egui::RichText::new(short_text(path)).monospace())
                                .wrap(),
                        );
                    }
                }
            });
        }
        ui.add_space(14.0);
        true
    }
}

#[cfg(test)]
#[path = "model_evaluation_tests.rs"]
mod tests;
