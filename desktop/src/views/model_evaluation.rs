//! Readable evaluation evidence and the independent Laya collection pipeline.
use super::super::*;

#[path = "i18n/model_evaluation.rs"]
mod translations;

#[cfg(test)]
fn count(value: &Value) -> String {
    count_for(crate::settings::Locale::English, value)
}

fn laya_annotation_sources(candidate: &Value) -> Vec<(&'static str, String)> {
    let state = &candidate["state"];
    let fields = if state.is_string() {
        vec![("state", state)]
    } else {
        vec![("task_input", &state["raw_task_input"]), ("context_excerpt", &state["raw_context_excerpt"])]
    };
    fields.into_iter().filter_map(|(name, value)| {
        let text = value.as_str().filter(|text| !text.trim().is_empty())?;
        // Only captured inputs are eligible. Model responses, options and labels stay blinded.
        let lower = text.to_ascii_lowercase();
        if ["bearer ", "password=", "password:", "api_key=", "api-key=", "access_token=",
            "token=", "secret=", "-----begin ", "github_pat_", "ghp_"].iter().any(|marker| lower.contains(marker))
        {
            return None;
        }
        // Structured text may carry blinded answer fields. Omit it entirely.
        // Structured fragments can appear inside prose as well as at its start.
        // Fail closed rather than exposing embedded labels or model responses.
        if text.chars().any(|character| matches!(character, '{' | '}' | '[' | ']')) {
            return None;
        }
        let safe = inspector::sanitized_record(&json!(text));
        let text = safe.as_str()?.to_owned();
        if text.trim().is_empty() || text.starts_with("[redacted") {
            return None;
        }
        let mut chars = text.chars();
        let mut excerpt: String = chars.by_ref().take(2048).collect();
        if chars.next().is_some() { excerpt.push('…'); }
        Some((name, excerpt))
    }).collect()
}

fn valid_laya_language(language: &str) -> bool {
    let mut parts = language.split('-');
    let Some(primary) = parts.next() else { return false; };
    (2..=3).contains(&primary.len())
        && primary.bytes().all(|byte| byte.is_ascii_lowercase())
        && !matches!(primary, "und" | "mul" | "zxx")
        && parts.all(|part| (2..=8).contains(&part.len())
            && part.bytes().all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit()))
}

fn laya_annotation_request(root: &str, candidate: &str, language: &str, evidence: &Value) -> Option<Value> {
    let ids = evidence.as_array()?;
    if root.trim().is_empty() || candidate.is_empty() || !valid_laya_language(language)
        || ids.is_empty() || ids.iter().any(|id| id.as_str().is_none_or(|id| id.is_empty()))
    {
        return None;
    }
    Some(request("laya_curation", json!({
        "root": root, "action": "annotate_language", "candidate_id": candidate,
        "language": language, "evidence_ids": evidence, "confirmed": true,
    })))
}

#[cfg(test)]
mod laya_annotation_tests {
    use super::*;

    #[test]
    fn language_field_has_an_accessible_label_and_rendering_never_confirms() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.installation_open = false;
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Laya capture").unwrap();
        app.snapshot_view = "Laya capture".into();
        app.snapshot = Some(json!({
            "desktop_laya_curation": true, "desktop_laya_action": "get", "success": true,
            "candidate_id": "candidate-1",
            "candidate": {"state": {"raw_task_input": "Přečti soubor."}, "evidence_ids": ["ev-1"]}
        }));
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            assert!(app.render_laya_annotation_panel(ui));
        });
        let tree = output.platform_output.accesskit_update.expect("accessibility tree");
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::TextInput
                && node.labelled_by().iter().any(|label_id| {
                    tree.nodes.iter().any(|(id, label)| id == label_id
                        && label.label() == Some("Language identifier (lowercase)"))
                })
        }));
        assert!(app.pending.is_none());
    }

    #[test]
    fn annotation_sources_expose_only_bounded_captured_inputs() {
        let candidate = json!({
            "state": {
                "raw_task_input": "Přečti soubor.",
                "raw_context_excerpt": "Kontext.",
                "raw_model_response": "hidden answer",
                "target": "hidden target",
                "category_code": "typed signal"
            },
            "options": ["hidden option"],
            "targets": {"answer": "hidden label"}
        });
        let sources = laya_annotation_sources(&candidate);
        assert_eq!(sources, vec![
            ("task_input", "Přečti soubor.".to_owned()),
            ("context_excerpt", "Kontext.".to_owned()),
        ]);
        assert!(laya_annotation_sources(&json!({"state":{"category_code":"only_code"}})).is_empty());
        let structured = r#"{"target":"smart","model_response":"smart"}"#;
        assert!(laya_annotation_sources(&json!({"state":{"raw_task_input":structured}})).is_empty());
        assert!(laya_annotation_sources(&json!({"state":structured})).is_empty());
        let embedded = r#"Task: {"target":"smart","model_response":"smart"}"#;
        assert!(laya_annotation_sources(&json!({"state":{"raw_task_input":embedded}})).is_empty());
        assert!(laya_annotation_sources(&json!({"state":embedded})).is_empty());
        assert_eq!(laya_annotation_sources(&json!({"state":"Přečti soubor."})),
            vec![("state", "Přečti soubor.".to_owned())]);
        let long = laya_annotation_sources(&json!({"state":{"raw_task_input":"č".repeat(3000)}}));
        assert_eq!(long[0].1.chars().count(), 2049);
        let secret = laya_annotation_sources(&json!({"state":{"raw_task_input":"password=private_value"}}));
        assert!(secret.iter().all(|(_, text)| !text.contains("private_value")));
    }

    #[test]
    fn annotation_requires_explicit_language_and_exact_captured_evidence() {
        let evidence = json!(["ev-2", "ev-1"]);
        let payload = laya_annotation_request("/repo", "candidate", "cs", &evidence).unwrap();
        assert_eq!(payload["op"], "laya_curation");
        assert_eq!(payload["args"]["root"], "/repo");
        assert_eq!(payload["args"]["candidate_id"], "candidate");
        assert_eq!(payload["args"]["confirmed"], true);
        assert_eq!(payload["args"]["evidence_ids"], evidence);
        assert_eq!(payload["args"]["language"], "cs");
        for language in ["", "und", "und-us", "mul", "zxx", "CS", "c", "cs_XX"] {
            assert!(laya_annotation_request("/repo", "candidate", language, &evidence).is_none());
        }
        assert!(laya_annotation_request("/repo", "candidate", "cs", &json!([])).is_none());
        assert!(laya_annotation_request("/repo", "candidate", "cs", &json!(["ev-1", null])).is_none());
        assert!(laya_annotation_request("", "candidate", "cs", &evidence).is_none());
    }
}

fn laya_annotation_text(locale: crate::settings::Locale, english: &'static str, czech: &'static str) -> &'static str {
    match locale {
        crate::settings::Locale::English => english,
        crate::settings::Locale::Czech => czech,
    }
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
    let measured = samples
        .filter(|samples| *samples > 0 && !invalid_count)
        .and_then(|_| nonnegative(&cohort[rate_key]))
        .filter(|rate| *rate <= 1.0);
    let value = measured.map(|rate| rate as f32);
    let label = if invalid_count {
        translations::text(locale, "Invalid sample count").into()
    } else if samples == Some(0) {
        translations::text(locale, "Not evaluated").into()
    } else {
        measured.map_or_else(
            || translations::text(locale, "Not reported").into(),
            |rate| {
                // Keep the existing meter and ordinary rounded labels, but do
                // not turn a nonterminal reported rate into a displayed endpoint.
                let rounded = format!("{:.1}%", (rate as f32) * 100.0);
                if rate > 0.0 && rounded == "0.0%" {
                    "<0.1%".into()
                } else if rate < 1.0 && rounded == "100.0%" {
                    ">99.9%".into()
                } else {
                    rounded
                }
            },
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

    pub(crate) fn render_laya_annotation_panel(&mut self, ui: &mut egui::Ui) -> bool {
        if self.current() != "Laya capture" || self.snapshot_view != "Laya capture" || self.raw_view {
            return false;
        }
        let t = |english, czech| laya_annotation_text(self.locale, english, czech);
        let receipt = self.snapshot.as_ref()
            .filter(|value| value["desktop_laya_curation"] == true).cloned();
        let enabled = self.can_edit_context() && !self.current_read_is_pending()
            && !self.operations.iter().any(|operation| operation.mutating && operation.scope_id == self.scope_id)
            && !self.repo.trim().is_empty();
        let mut read = None;
        let mut annotation = None;
        let mut return_to_collector = false;
        ui.separator();
        ui.label(egui::RichText::new(t("Candidate language review", "Kontrola jazyka kandidátů")).strong());
        ui.small(t("Confirm language manually from captured evidence. No language is inferred.",
            "Jazyk potvrďte ručně podle zachycených důkazů. Jazyk se neodhaduje."));
        if let Some(receipt) = receipt.as_ref() {
            if ui.add_enabled(enabled, egui::Button::new(t("Return to collector", "Zpět ke sběru"))).clicked() {
                return_to_collector = true;
            }
            if receipt["success"] != true || receipt["outcome_unknown"] == true {
                ui.colored_label(ui.visuals().warn_fg_color, t(
                    "Review request failed or was unconfirmed. Reload candidates before continuing.",
                    "Požadavek selhal nebo není potvrzen. Před pokračováním znovu načtěte kandidáty."));
                if ui.add_enabled(enabled, egui::Button::new(t("Reload candidates", "Znovu načíst kandidáty"))).clicked() {
                    read = Some(json!({"root":self.repo,"action":"list"}));
                }
            } else {
                match receipt["desktop_laya_action"].as_str() {
                    Some("list") => {
                        if let Some(rows) = receipt["candidates"].as_array() {
                            if rows.is_empty() {
                                ui.label(t("No candidates in this project.", "V projektu nejsou kandidáti."));
                            }
                            for row in rows {
                                if let Some(id) = row["candidate_id"].as_str() {
                                    let label = format!("{} · {} · {}", id,
                                        row["task_id"].as_str().unwrap_or("—"), row["status"].as_str().unwrap_or("—"));
                                    if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                                        read = Some(json!({"root":self.repo,"action":"get","candidate_id":id}));
                                    }
                                }
                            }
                        }
                        if let Some(next) = receipt["next_candidate_id"].as_str() {
                            if ui.add_enabled(enabled, egui::Button::new(t("Next candidates", "Další kandidáti"))).clicked() {
                                read = Some(json!({"root":self.repo,"action":"list","after_candidate_id":next}));
                            }
                        }
                    }
                    Some("get") => {
                        if let Some(id) = receipt["candidate_id"].as_str() {
                            let candidate = &receipt["candidate"];
                            ui.label(format!("ID: {id}"));
                            let sources = laya_annotation_sources(candidate);
                            if sources.is_empty() {
                                ui.colored_label(ui.visuals().warn_fg_color, t(
                                    "No captured input is available for language confirmation.",
                                    "Pro potvrzení jazyka není dostupný zachycený vstup."));
                            }
                            for (name, text) in &sources {
                                let label = match *name {
                                    "task_input" => t("Task input", "Vstup úkolu"),
                                    "context_excerpt" => t("Context excerpt", "Výňatek kontextu"),
                                    _ => t("Captured state", "Zachycený stav"),
                                };
                                ui.label(egui::RichText::new(label).strong());
                                ui.add(egui::Label::new(text).wrap());
                            }
                            let evidence = &candidate["evidence_ids"];
                            if let Some(ids) = evidence.as_array() {
                                for id in ids.iter().filter_map(Value::as_str) {
                                    ui.add(egui::Label::new(format!("Evidence: {id}")).wrap());
                                }
                            }
                            if let Some(language) = candidate["language_annotation"]["language"].as_str() {
                                ui.label(format!("{}: {language}", t("Confirmed language", "Potvrzený jazyk")));
                            }
                            let key = egui::Id::new(("laya_annotation_language", self.scope_id, id));
                            let mut language = ui.data_mut(|data| data.get_temp::<String>(key)).unwrap_or_default();
                            let label = ui.label(t("Language identifier (lowercase)", "Kód jazyka (malá písmena)"));
                            ui.add(egui::TextEdit::singleline(&mut language).id(key.with("edit")))
                                .labelled_by(label.id);
                            ui.data_mut(|data| data.insert_temp(key, language.clone()));
                            if self.response_error.is_some() && ui.add_enabled(enabled,
                                egui::Button::new(t("Reload candidate", "Znovu načíst kandidáta"))).clicked()
                            {
                                read = Some(json!({"root":self.repo,"action":"get","candidate_id":id}));
                            }
                            let payload = if sources.is_empty() { None } else {
                                laya_annotation_request(&self.repo, id, language.trim(), evidence)
                            };
                            if ui.add_enabled(enabled && self.response_error.is_none() && payload.is_some(),
                                egui::Button::new(t("Confirm language annotation", "Potvrdit anotaci jazyka"))).clicked()
                            {
                                annotation = payload;
                            }
                        }
                    }
                    Some("annotate_language") => {
                        ui.label(t("Language annotation recorded.", "Anotace jazyka zaznamenána."));
                        if let Some(id) = receipt["candidate_id"].as_str() {
                            if ui.add_enabled(enabled, egui::Button::new(t("Reload candidate", "Znovu načíst kandidáta"))).clicked() {
                                read = Some(json!({"root":self.repo,"action":"get","candidate_id":id}));
                            }
                        }
                    }
                    _ => {}
                }
                if !matches!(receipt["desktop_laya_action"].as_str(), Some("list")) {
                    if ui.add_enabled(enabled, egui::Button::new(t("Candidate list", "Seznam kandidátů"))).clicked() {
                        read = Some(json!({"root":self.repo,"action":"list"}));
                    }
                }
            }
        } else if ui.add_enabled(enabled, egui::Button::new(t("Load candidates", "Načíst kandidáty"))).clicked() {
            read = Some(json!({"root":self.repo,"action":"list"}));
        }
        if return_to_collector {
            self.refresh(ui.ctx());
        } else if let Some(payload) = annotation {
            let label = format!("{} · {} · {} · {}",
                laya_annotation_text(self.locale, "Annotate Laya language", "Anotovat jazyk Laya"),
                payload["args"]["root"].as_str().unwrap_or_default(),
                payload["args"]["candidate_id"].as_str().unwrap_or_default(),
                payload["args"]["language"].as_str().unwrap_or_default());
            self.confirm(&label, payload);
        } else if let Some(args) = read {
            self.submit(ui.ctx(), "Laya capture".into(), request("laya_curation", args));
        }
        receipt.is_some()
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
