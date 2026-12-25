//! Readable evaluation evidence and the independent Laya collection pipeline.
use super::super::*;

#[path = "i18n/model_evaluation.rs"]
mod translations;

#[cfg(test)]
fn count(value: &Value) -> String {
    count_for(crate::settings::Locale::English, value)
}

fn count_for(locale: crate::settings::Locale, value: &Value) -> String {
    value.as_u64().map_or_else(
        || translations::text(locale, "Not reported").into(),
        |value| value.to_string(),
    )
}

fn nonnegative(value: &Value) -> Option<f64> {
    value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
}

fn short_text(value: &str) -> String {
    value.chars().take(2048).collect()
}

#[cfg(test)]
fn window_label(snapshot: &Value) -> String {
    window_label_for(crate::settings::Locale::English, snapshot)
}

fn window_label_for(locale: crate::settings::Locale, snapshot: &Value) -> String {
    let window = &snapshot["window"];
    let scope = window["scope"]
        .as_str()
        .or_else(|| snapshot["scope"].as_str());
    let days = window["days"]
        .as_u64()
        .or_else(|| snapshot["window_days"].as_u64());
    match (scope, days.filter(|days| *days > 0)) {
        (Some("window"), Some(days)) => format!(
            "{} {days} {}",
            translations::text(locale, "Server window: last"),
            translations::text(locale, "days")
        ),
        (Some("process"), _) => {
            translations::text(locale, "Server window: current Hub process").into()
        }
        (Some("window"), None) => {
            translations::text(locale, "Server window length not reported").into()
        }
        _ => translations::text(locale, "Server window not reported").into(),
    }
}

#[cfg(test)]
fn mean_duration(cohort: &Value) -> String {
    mean_duration_for(crate::settings::Locale::English, cohort)
}

fn mean_duration_for(locale: crate::settings::Locale, cohort: &Value) -> String {
    match cohort["records"].as_u64() {
        Some(0) => translations::text(locale, "No matched tasks").into(),
        Some(_) => nonnegative(&cohort["avg_duration_ms"]).map_or_else(
            || translations::text(locale, "Not reported").into(),
            |value| {
                if value < 1000.0 {
                    format!("{value:.1} ms")
                } else {
                    format!("{:.2} s", value / 1000.0)
                }
            },
        ),
        None => translations::text(locale, "Not reported").into(),
    }
}

struct MeasuredRate {
    label: String,
    detail: String,
    value: Option<f32>,
}

#[cfg(test)]
fn measured_rate(cohort: &Value, rate_key: &str, sample_key: &str) -> MeasuredRate {
    measured_rate_for(
        crate::settings::Locale::English,
        cohort,
        rate_key,
        sample_key,
    )
}

fn measured_rate_for(
    locale: crate::settings::Locale,
    cohort: &Value,
    rate_key: &str,
    sample_key: &str,
) -> MeasuredRate {
    let samples = cohort[sample_key].as_u64();
    let total = cohort["records"].as_u64();
    let detail = match (samples, total) {
        (Some(samples), Some(total)) => format!(
            "{samples} {} {total} {}",
            translations::text(locale, "of"),
            translations::text(locale, "matched tasks evaluated")
        ),
        (Some(samples), None) => format!(
            "{samples} {} · {}",
            translations::text(locale, "measured tasks"),
            translations::text(locale, "cohort total not reported")
        ),
        (None, _) => translations::text(locale, "Measured sample count not reported").into(),
    };
    let invalid_count = matches!((samples, total), (Some(samples), Some(total)) if samples > total);
    let value = samples
        .filter(|samples| *samples > 0 && !invalid_count)
        .and_then(|_| nonnegative(&cohort[rate_key]))
        .filter(|rate| *rate <= 1.0)
        .map(|rate| rate as f32);
    let label = if invalid_count {
        translations::text(locale, "Invalid sample count").into()
    } else if samples == Some(0) {
        translations::text(locale, "Not evaluated").into()
    } else {
        value.map_or_else(
            || translations::text(locale, "Not reported").into(),
            |rate| format!("{:.1}%", rate * 100.0),
        )
    };
    MeasuredRate {
        label,
        detail,
        value,
    }
}

fn gate_reason_for(locale: crate::settings::Locale, reason: &str) -> String {
    match reason {
        "insufficient_matched_tasks" => {
            translations::text(locale, "More tasks need results in both cohorts.").into()
        }
        "missing_quality_or_test_evidence" => translations::text(
            locale,
            "Some matched tasks still need quality or test results.",
        )
        .into(),
        "quality_or_test_regression" => {
            translations::text(locale, "Quality or test outcomes regressed with Hub on.").into()
        }
        "quality_test_safe_and_faster" => translations::text(
            locale,
            "Matched tasks were faster with no measured quality or test regression.",
        )
        .into(),
        "no_duration_improvement" => translations::text(
            locale,
            "The matched tasks did not show a duration improvement.",
        )
        .into(),
        "" => translations::text(locale, "Gate reason not reported.").into(),
        _ => crate::records::localized_column_label(locale, &short_text(reason)),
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

fn evaluation_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &'static str,
    cohort: &Value,
    chart_current: bool,
) {
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        theme::section_heading(
            ui,
            translations::text(locale, title),
            translations::text(locale, "Matched task outcomes"),
        );
        ui.horizontal_wrapped(|ui| {
            ui.label(format!(
                "{}: {}",
                translations::text(locale, "Records"),
                count_for(locale, &cohort["records"])
            ));
            ui.separator();
            ui.label(format!(
                "{}: {}",
                translations::text(locale, "Mean duration"),
                mean_duration_for(locale, cohort)
            ));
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
            let rate = measured_rate_for(locale, cohort, rate_key, sample_key);
            ui.horizontal_wrapped(|ui| {
                ui.strong(translations::text(locale, title));
                ui.label(theme::title(&rate.label, 20.0));
            });
            ui.small(&rate.detail);
            if chart_current {
                if let Some(value) = rate.value {
                    theme::meter(ui, value, None, 280.0, theme::accent(ui));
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
            translations::text(self.locale, "Matched Hub on/off evaluation"),
            translations::text(
                self.locale,
                "The latest recorded outcome for each task present in both cohorts",
            ),
        );
        ui.small(window_label_for(self.locale, snapshot));
        if let Some(generated) = snapshot["generated_at"].as_str() {
            ui.small(format!(
                "{}: {}",
                translations::text(self.locale, "Report generated"),
                short_text(generated)
            ));
        }
        if !report_available(snapshot) {
            let reason = if snapshot["enabled"] == false {
                translations::text(
                    self.locale,
                    "Telemetry is disabled. Matched evaluation evidence is unavailable.",
                )
            } else if snapshot["reason"] == "telemetry_mode_minimal" {
                translations::text(
                    self.locale,
                    "Minimal telemetry does not include matched evaluation evidence.",
                )
            } else {
                translations::text(
                    self.locale,
                    "The Hub did not return matched evaluation evidence.",
                )
            };
            theme::empty_state(
                ui,
                translations::text(self.locale, "Evaluation unavailable"),
                reason,
            );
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
                if offline { translations::text(self.locale, "Hub offline · showing the last loaded report.") }
                else { translations::text(self.locale, "The report includes a retained summary. Refresh before assessing the current gate.") },
            );
        }
        if incomplete {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "The server marked this report's coverage incomplete.",
                ),
            );
            if let Some(omitted) = snapshot["detail"]["omitted_sections"].as_array() {
                for reason in omitted.iter().filter_map(Value::as_str).take(16) {
                    ui.small(crate::records::localized_column_label(
                        self.locale,
                        &short_text(reason),
                    ));
                }
            }
        }
        ui.add_space(10.0);
        let gate = &evaluation["gate"];
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(theme::title(
                    format!(
                        "{} {}",
                        count_for(self.locale, &evaluation["matched_tasks"]),
                        translations::text(self.locale, "matched task pairs")
                    ),
                    22.0,
                ));
                let verdict = gate["verdict"].as_str().unwrap_or("not reported");
                let color = if verdict == "promote" && !stale && !offline && !incomplete {
                    theme::status_color(ui, Some(true))
                } else {
                    theme::muted(ui)
                };
                theme::badge(
                    ui,
                    &format!(
                        "{}: {}",
                        translations::text(self.locale, "Server gate"),
                        short_text(verdict)
                    ),
                    color,
                );
            });
            ui.add(
                egui::Label::new(gate_reason_for(
                    self.locale,
                    gate["reason"].as_str().unwrap_or(""),
                ))
                .wrap(),
            );
            ui.small(format!(
                "{}: {}",
                translations::text(
                    self.locale,
                    "Minimum matched tasks required by the server gate"
                ),
                count_for(self.locale, &gate["minimum_matched_tasks"])
            ));
        });
        if evaluation["matched_tasks"].as_u64() == Some(0) {
            ui.add_space(8.0);
            ui.label(translations::text(
                self.locale,
                "No task has a result in both cohorts within this window.",
            ));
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
                    self.locale,
                    title,
                    &evaluation["cohorts"][key],
                    !stale && !offline && !incomplete,
                );
                ui.add_space(12.0);
            }
        });
        ui.small(translations::text(self.locale, "Pass rates use only tasks with a recorded quality or test outcome. Unevaluated tasks are excluded from that rate, and the measured counts are shown for each cohort."));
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
            translations::text(self.locale, "Data collection"),
            translations::text(
                self.locale,
                "This Hub process · separate from telemetry period",
            ),
        );
        let Some(stats) = snapshot
            .get("training_capture")
            .filter(|stats| stats.is_object())
        else {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Collector status unavailable"),
                translations::text(
                    self.locale,
                    "The Hub has not reported its training collector state.",
                ),
            );
            return true;
        };
        let retained = collector_stale(snapshot) || self.service == Some(false);
        let metadata_only = stats["enabled"] == true
            && (stats["mode"] == "metadata"
                || (stats["mode"] == "personal" && stats["authorized_personal_roots_count"] == 0));
        ui.horizontal_wrapped(|ui| {
            let label = match stats["enabled"].as_bool() {
                Some(true) if metadata_only => translations::text(self.locale, "Metadata only"),
                Some(true) if stats["mode"] == "personal" => {
                    translations::text(self.locale, "Personal code only")
                }
                Some(true) => translations::text(self.locale, "Collector enabled"),
                Some(false) => translations::text(self.locale, "Collector disabled"),
                None => translations::text(self.locale, "Collector status unknown"),
            };
            let color = if stats["enabled"] == true && !retained {
                theme::status_color(ui, Some(true))
            } else {
                theme::muted(ui)
            };
            theme::badge(ui, label, color);
            if retained {
                theme::badge(
                    ui,
                    translations::text(self.locale, "Retained observation"),
                    ui.visuals().warn_fg_color,
                );
            }
        });
        if retained {
            ui.small(translations::text(
                self.locale,
                "Refresh when the Hub is available to check current collection and queue state.",
            ));
        }
        ui.add_space(10.0);
        if metadata_only {
            ui.small(translations::text(
                self.locale,
                "Only counts are kept. No training content is saved.",
            ));
            ui.add_space(8.0);
            let count = if ui.available_width() >= 520.0 { 3 } else { 1 };
            ui.columns(count, |columns| {
                for (index, (label, key)) in [
                    ("Laya observations", "laya"),
                    ("Verification observations", "dpo"),
                    ("Retrieval observations", "retrieval"),
                ]
                .into_iter()
                .enumerate()
                {
                    let ui = &mut columns[index % count];
                    theme::metric(
                        ui,
                        translations::text(self.locale, label),
                        &count_for(self.locale, &stats["metadata_observations"][key]),
                        translations::text(self.locale, "Observed this session"),
                        theme::accent(ui),
                    );
                    ui.add_space(10.0);
                }
            });
            ui.add_space(14.0);
            return true;
        }
        if stats["enabled"] == true && stats["mode"] == "personal" {
            ui.small(translations::text(self.locale,
                "Only selected code retrieval is saved. Laya and verification content are not stored."));
            ui.add_space(8.0);
            let count = if ui.available_width() >= 700.0 { 4 } else { 2 };
            ui.columns(count, |columns| {
                for (index, (label, value)) in [
                    ("Saved candidates", &stats["retrieval_candidates"]["persisted"]),
                    ("Duplicate observations", &stats["retrieval_candidates"]["duplicate"]),
                    ("Dropped observations", &stats["retrieval_candidates"]["dropped"]),
                    ("Waiting to be written", &stats["queue_pending"]),
                ].into_iter().enumerate() {
                    let ui = &mut columns[index % count];
                    theme::metric(ui, translations::text(self.locale, label),
                        &count_for(self.locale, value), translations::text(self.locale, "Observed this session"), theme::accent(ui));
                    ui.add_space(10.0);
                }
            });
            ui.add_space(14.0);
            return true;
        }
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
                ("Laya samples", "laya_samples_collected", "Typed decisions"),
                ("Preference pairs", "dpo_pairs_collected", "DPO examples"),
                (
                    "Retrieval triplets",
                    "retrieval_triplets_collected",
                    "Training examples",
                ),
            ]
            .into_iter()
            .enumerate()
            {
                let ui = &mut columns[index % count];
                theme::metric(
                    ui,
                    translations::text(self.locale, label),
                    &count_for(self.locale, &stats[key]),
                    translations::text(self.locale, detail),
                    theme::accent(ui),
                );
                ui.add_space(10.0);
            }
        });
        if ["laya_inbox_path", "dpo_inbox_path", "triplet_inbox_path"]
            .iter()
            .any(|key| stats[*key].as_str().is_some_and(|path| !path.is_empty()))
        {
            ui.collapsing(
                translations::text(self.locale, "Capture destinations"),
                |ui| {
                    for (title, key) in [
                        ("Laya samples", "laya_inbox_path"),
                        ("Preference pairs", "dpo_inbox_path"),
                        ("Retrieval triplets", "triplet_inbox_path"),
                    ] {
                        if let Some(path) = stats[key].as_str().filter(|path| !path.is_empty()) {
                            ui.small(translations::text(self.locale, title));
                            ui.add(
                                egui::Label::new(egui::RichText::new(short_text(path)).monospace())
                                    .wrap(),
                            );
                        }
                    }
                },
            );
        }
        ui.add_space(14.0);
        true
    }
}

#[cfg(test)]
#[path = "model_evaluation_tests.rs"]
mod tests;
