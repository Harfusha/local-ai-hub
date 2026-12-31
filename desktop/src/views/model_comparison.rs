//! Side-by-side results for the two explicitly requested comparison routes.
use super::super::*;

#[path = "i18n/model_comparison.rs"]
mod translations;

const PREVIEW_CHARS: usize = 65_536;

fn state(arm: &Value) -> &'static str {
    let result = &arm["result"];
    if result["outcome_unknown"] == true
        || result["in_progress"] == true
        || arm["state"] == "unknown"
    {
        "unknown"
    } else if result["request_not_sent"] == true {
        "not_sent"
    } else if result["success"] == true {
        if result["output_truncated"] == true {
            "incomplete"
        } else {
            "succeeded"
        }
    } else if result["success"] == false {
        "failed"
    } else {
        "unknown"
    }
}

fn state_label(locale: crate::settings::Locale, arm: &Value) -> &'static str {
    match state(arm) {
        "succeeded" => translations::text(locale, "Response returned"),
        "failed" => translations::text(locale, "Failed"),
        "not_sent" => translations::text(locale, "Not sent"),
        "incomplete" => translations::text(locale, "Output incomplete"),
        _ => translations::text(locale, "Outcome unknown"),
    }
}

fn overall_label(locale: crate::settings::Locale, snapshot: &Value) -> &'static str {
    let states = [state(&snapshot["auto"]), state(&snapshot["high"])];
    if states.contains(&"unknown") {
        translations::text(
            locale,
            "An outcome is unknown · retained responses are shown below",
        )
    } else if states.contains(&"incomplete") {
        translations::text(
            locale,
            "Some output is incomplete · retained responses are shown below",
        )
    } else {
        match states.iter().filter(|state| **state == "succeeded").count() {
            2 => translations::text(locale, "Both responses are ready"),
            1 => translations::text(
                locale,
                "One response is ready · the other route did not complete",
            ),
            _ => translations::text(locale, "Neither route completed successfully"),
        }
    }
}

// Error receipts may report the selected model even when no backend request was sent.
fn same_reported_model(snapshot: &Value) -> Option<&str> {
    let auto = &snapshot["auto"];
    let high = &snapshot["high"];
    if state(auto) != "succeeded" || state(high) != "succeeded" {
        return None;
    }
    let model = auto["result"]["model"].as_str().filter(|model| !model.trim().is_empty())?;
    (high["result"]["model"].as_str() == Some(model)).then_some(model)
}

fn nonnegative(value: &Value) -> Option<f64> {
    value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
}

fn seconds(locale: crate::settings::Locale, value: &Value) -> String {
    nonnegative(value).map_or_else(
        || translations::text(locale, "Not reported").into(),
        |value| {
            if value < 1.0 {
                format!("{value:.3} s")
            } else {
                format!("{value:.1} s")
            }
        },
    )
}

fn generation_speed(result: &Value) -> Option<f64> {
    // A cached response retains the original generation metrics. Showing those
    // as a fresh benchmark would misrepresent what the current request did.
    if result["cache_hit"] != false {
        return None;
    }
    // The producer reports token counts and nanosecond durations as exact
    // nonnegative integers. Match the displayed output-token count contract.
    let tokens = result["eval_count"].as_u64()?;
    let nanos = result["eval_duration_ns"].as_u64()?;
    if nanos == 0 {
        return None;
    }
    let rate = tokens as f64 / (nanos as f64 / 1_000_000_000.0);
    rate.is_finite().then_some(rate)
}

fn preview(text: &str) -> &str {
    text.char_indices()
        .nth(PREVIEW_CHARS)
        .map_or(text, |(index, _)| &text[..index])
}

fn error_text(result: &Value) -> Option<String> {
    result
        .get("error")
        .filter(|value| !value.is_null())
        .map(|value| {
            value
                .as_str()
                .map(str::to_owned)
                .unwrap_or_else(|| value.to_string())
        })
}

fn metric(ui: &mut egui::Ui, locale: crate::settings::Locale, title: &'static str, value: String) {
    ui.vertical(|ui| {
        ui.small(translations::text(locale, title));
        ui.add(egui::Label::new(theme::title(value, 20.0)).wrap());
    });
}

enum TraceDestination {
    Trace(String),
    Request(String),
}

fn trace_destination(result: &Value) -> Option<TraceDestination> {
    result["trace_id"]
        .as_str()
        .filter(|id| !id.trim().is_empty())
        .map(|id| TraceDestination::Trace(id.into()))
        .or_else(|| {
            result["request_id"]
                .as_str()
                .filter(|id| !id.trim().is_empty())
                .map(|id| TraceDestination::Request(id.into()))
        })
}

fn output(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &'static str,
    text: &str,
    copy_label: &'static str,
    id: &str,
) {
    ui.horizontal_wrapped(|ui| {
        ui.label(theme::title(translations::text(locale, title), 14.0));
        if ui
            .small_button(translations::text(locale, copy_label))
            .clicked()
        {
            ui.ctx().copy_text(text.to_owned());
        }
    });
    let displayed = preview(text);
    if displayed.len() != text.len() {
        ui.small(translations::text(
            locale,
            "The preview is shortened. Copy keeps the complete captured text.",
        ));
    }
    egui::ScrollArea::vertical()
        .id_salt(id)
        .max_height(420.0)
        .show(ui, |ui| {
            ui.add(egui::Label::new(egui::RichText::new(displayed).monospace().size(12.0)).wrap());
        });
}

fn route_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &'static str,
    arm: &Value,
    can_navigate: bool,
) -> Option<TraceDestination> {
    let mut destination = None;
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 10.0;
        let result = &arm["result"];
        let color = match state(arm) {
            "succeeded" => theme::status_color(ui, Some(true)),
            "failed" => ui.visuals().error_fg_color,
            _ => ui.visuals().warn_fg_color,
        };
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(translations::text(locale, title), 18.0));
            theme::badge(ui, state_label(locale, arm), color);
        });
        ui.add(
            egui::Label::new(theme::title(
                result["model"]
                    .as_str()
                    .unwrap_or(translations::text(locale, "Model not reported")),
                15.0,
            ))
            .wrap(),
        );
        if let Some(requested) = result["requested_model"]
            .as_str()
            .filter(|requested| Some(*requested) != result["model"].as_str())
        {
            ui.small(format!(
                "{}: {requested}",
                translations::text(locale, "Requested model")
            ));
        }
        if result["cache_hit"] == true {
            theme::badge(
                ui,
                translations::text(locale, "Cached response"),
                theme::muted(ui),
            );
        }
        if let Some(error) = error_text(result) {
            ui.add(egui::Label::new(egui::RichText::new(preview(&error)).color(color)).wrap());
        }
        if state(arm) == "unknown" {
            ui.small(translations::text(
                locale,
                "Inspect the recorded request before deciding whether another run is needed.",
            ));
        } else if state(arm) == "incomplete" {
            ui.small(translations::text(
                locale,
                "The complete output is unavailable; only the retained text is shown below.",
            ));
        }
        ui.columns(2, |columns| {
            metric(
                &mut columns[0],
                locale,
                "Elapsed request time",
                seconds(locale, &arm["elapsed_seconds"]),
            );
            metric(
                &mut columns[1],
                locale,
                "Reported output tokens",
                result["eval_count"].as_u64().map_or_else(
                    || translations::text(locale, "Not reported").into(),
                    |count| count.to_string(),
                ),
            );
        });
        if let Some(rate) = generation_speed(result) {
            ui.small(format!(
                "{}: {rate:.1} tokens/s",
                translations::text(locale, "Measured generation")
            ));
        } else if result["cache_hit"] == true {
            ui.small(translations::text(
                locale,
                "Cached output; this request does not measure a fresh generation rate.",
            ));
        }
        if let Some(warning) = result["quality_warning"]
            .as_str()
            .filter(|value| !value.is_empty())
        {
            ui.add(
                egui::Label::new(
                    egui::RichText::new(preview(warning)).color(ui.visuals().warn_fg_color),
                )
                .wrap(),
            );
        }
        if let Some(link) = trace_destination(result) {
            if ui
                .add_enabled(
                    can_navigate,
                    egui::Button::new(translations::text(locale, "Inspect request trace")),
                )
                .clicked()
            {
                destination = Some(link);
            }
        }
        ui.separator();
        match result["text"].as_str() {
            Some("") => {
                ui.small(translations::text(locale, "The captured output is empty."));
            }
            Some(text) => output(
                ui,
                locale,
                "Captured output",
                text,
                "Copy output",
                "comparison_output",
            ),
            None => {
                ui.small(translations::text(
                    locale,
                    "No output text was reported for this route.",
                ));
            }
        }
        if let Some(thinking) = result["thinking"].as_str().filter(|text| !text.is_empty()) {
            ui.collapsing(translations::text(locale, "Recorded thinking"), |ui| {
                output(
                    ui,
                    locale,
                    "Thinking",
                    thinking,
                    "Copy thinking",
                    "comparison_thinking",
                )
            });
        }
    });
    destination
}

impl Desktop {
    pub(crate) fn render_model_comparison(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
    ) -> bool {
        if self.current() != "Benchmark"
            || self.snapshot_view != "Compare two model routes"
            || self.raw_view
        {
            return false;
        }
        let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|snapshot| snapshot["kind"] == "model_comparison")
        else {
            return false;
        };
        theme::section_heading(
            ui,
            translations::text(self.locale, "Route comparison"),
            translations::text(
                self.locale,
                "The same prompt, run through two routes in sequence",
            ),
        );
        ui.add(egui::Label::new(theme::title(overall_label(self.locale, snapshot), 17.0)).wrap());
        if let Some(model) = same_reported_model(snapshot) {
            ui.small(format!(
                "{} {model}. {}",
                translations::text(self.locale, "Both responses report model"),
                translations::text(
                    self.locale,
                    "Compare the reported cache and timing details alongside the outputs."
                )
            ));
        }
        if let Some(prompt) = snapshot["prompt"].as_str() {
            ui.collapsing(translations::text(self.locale, "Comparison prompt"), |ui| {
                output(
                    ui,
                    self.locale,
                    "Prompt",
                    prompt,
                    "Copy prompt",
                    "comparison_prompt",
                )
            });
        }
        ui.add_space(10.0);
        let mut destination = None;
        let count = if ui.available_width() >= 760.0 { 2 } else { 1 };
        ui.columns(count, |columns| {
            for (index, (key, title)) in [
                ("auto", "Automatic route"),
                ("high", "High-complexity route"),
            ]
            .into_iter()
            .enumerate()
            {
                let ui = &mut columns[index % count];
                let selected = ui
                    .push_id(key, |ui| {
                        route_card(ui, self.locale, title, &snapshot[key], self.can_navigate())
                    })
                    .inner;
                destination = selected.or(destination.take());
                ui.add_space(12.0);
            }
        });
        match destination {
            Some(TraceDestination::Trace(id)) => {
                self.open_linked_trace(ctx, id);
            }
            Some(TraceDestination::Request(id)) => {
                self.open_request_trace_search(ctx, id);
            }
            None => {}
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture() -> Value {
        json!({"kind":"model_comparison", "prompt":"What does this function do?",
            "auto":{"state":"succeeded", "elapsed_seconds":0.75, "result":{"success":true,"model":"small-model","text":"A useful completed answer.","cache_hit":false,"eval_count":40,"eval_duration_ns":2_000_000_000_u64}},
            "high":{"state":"failed", "elapsed_seconds":2.5, "result":{"success":false,"error":"Model is unavailable","request_id":"req_failed"}}
        })
    }

    #[test]
    fn comparison_state_keeps_unknown_and_unsent_separate_from_failure() {
        assert_eq!(state(&json!({"result":{"success":true}})), "succeeded");
        assert_eq!(state(&json!({"result":{"success":false}})), "failed");
        assert_eq!(
            state(&json!({"result":{"success":false,"outcome_unknown":true}})),
            "unknown"
        );
        assert_eq!(
            state(&json!({"result":{"success":false,"in_progress":true}})),
            "unknown"
        );
        assert_eq!(
            state(&json!({"result":{"success":false,"request_not_sent":true}})),
            "not_sent"
        );
        assert_eq!(state(&json!({"result":{}})), "unknown");
        assert!(overall_label(crate::settings::Locale::English, &fixture())
            .contains("One response is ready"));
    }

    #[test]
    fn successful_inference_with_unavailable_truncated_output_is_not_ready() {
        let mut snapshot = fixture();
        snapshot["auto"]["result"]["output_truncated"] = json!(true);
        snapshot["auto"]["result"]["artifact_unavailable"] = json!(true);
        let english = crate::settings::Locale::English;
        let czech = crate::settings::Locale::Czech;
        assert_eq!(state(&snapshot["auto"]), "incomplete");
        assert_eq!(state_label(english, &snapshot["auto"]), "Output incomplete");
        assert_eq!(state_label(czech, &snapshot["auto"]), "Výstup není úplný");
        assert!(overall_label(english, &snapshot).contains("Some output is incomplete"));
        assert!(overall_label(czech, &snapshot).contains("Některé výstupy nejsou úplné"));
        assert_eq!(generation_speed(&snapshot["auto"]["result"]), Some(20.0));

        snapshot["auto"]["result"]["outcome_unknown"] = json!(true);
        assert_eq!(state(&snapshot["auto"]), "unknown");
        snapshot["auto"]["result"]["outcome_unknown"] = json!(false);
        snapshot["auto"]["result"]["output_truncated"] = json!(false);
        snapshot["auto"]["result"]["artifact"] = json!({"id":"artifact-preview","full_chars":8192});
        assert_eq!(state(&snapshot["auto"]), "succeeded");
        snapshot["high"] = snapshot["auto"].clone();
        assert_eq!(overall_label(english, &snapshot), "Both responses are ready");
    }

    #[test]
    fn same_reported_model_requires_both_completed_responses() {
        let mut snapshot = fixture();
        // An explicitly not-sent response can still name the selected model.
        for result in [
            json!({"success": false, "model": "small-model", "request_not_sent": true}),
            json!({"success": false, "model": "small-model"}),
            json!({"success": false, "model": "small-model", "outcome_unknown": true}),
            json!({"success": true, "model": "small-model", "output_truncated": true}),
            json!({"success": true, "model": "different-model"}),
            json!({"success": true, "model": null}),
        ] {
            snapshot["high"] = json!({"result": result});
            assert_eq!(same_reported_model(&snapshot), None);
        }
        snapshot["high"] = snapshot["auto"].clone();
        assert_eq!(same_reported_model(&snapshot), Some("small-model"));
        snapshot["high"]["result"]["cache_hit"] = json!(true);
        assert_eq!(same_reported_model(&snapshot), Some("small-model"));
        snapshot["auto"]["result"]["model"] = json!(" ");
        snapshot["high"]["result"]["model"] = json!(" ");
        assert_eq!(same_reported_model(&snapshot), None);
    }

    #[test]
    fn generation_rate_uses_nanoseconds_and_never_grades_cached_or_missing_measurements() {
        let mut result = fixture()["auto"]["result"].clone();
        assert_eq!(generation_speed(&result), Some(20.0));
        result["cache_hit"] = json!(true);
        assert_eq!(generation_speed(&result), None);
        result["cache_hit"] = Value::Null;
        assert_eq!(generation_speed(&result), None);
        result["cache_hit"] = json!(false);
        for invalid in [
            json!(-1),
            json!(0),
            Value::Null,
            json!("1000"),
            json!(1000.0),
            json!(1.5),
            json!(true),
        ] {
            result["eval_duration_ns"] = invalid;
            assert_eq!(generation_speed(&result), None);
        }
        result["eval_duration_ns"] = json!(2_000_000_000_u64);
        for invalid in [
            json!(-1),
            Value::Null,
            json!("40"),
            json!(40.0),
            json!(1.5),
            json!(true),
        ] {
            result["eval_count"] = invalid;
            assert_eq!(generation_speed(&result), None);
        }
        result["eval_count"] = json!(0);
        assert_eq!(generation_speed(&result), Some(0.0));
        result["eval_count"] = json!(40);
        assert_eq!(generation_speed(&result), Some(20.0));
    }

    #[test]
    fn output_preview_is_unicode_safe_and_retains_full_original_for_copy() {
        let text = "ř".repeat(PREVIEW_CHARS + 20);
        assert_eq!(preview(&text).chars().count(), PREVIEW_CHARS);
        assert_eq!(text.chars().count(), PREVIEW_CHARS + 20);
    }

    #[test]
    fn partial_comparison_renders_both_outcomes_at_compact_and_full_width_without_replay() {
        for width in [420.0, 1000.0] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::new();
            app.auto_probe = false;
            (app.page, app.view) = view_destination("Benchmark").unwrap();
            app.snapshot_view = "Compare two model routes".into();
            let mut snapshot = fixture();
            snapshot["high"]["result"]["model"] = json!("small-model");
            snapshot["high"]["result"]["request_not_sent"] = json!(true);
            snapshot["high"]["state"] = json!("not_sent");
            app.snapshot = Some(snapshot);
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, 1400.0),
                )),
                ..Default::default()
            };
            let output = crate::run_ui_frame(&ctx, input, |ui| {
                assert!(app.render_model_comparison(ui, &ctx))
            });
            let text = output
                .shapes
                .iter()
                .filter_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) => Some(text.galley.text()),
                    _ => None,
                })
                .collect::<Vec<_>>()
                .join("\n");
            for label in [
                "Automatic route",
                "High-complexity route",
                "A useful completed answer.",
                "Model is unavailable",
                "0.750 s",
                "Measured generation: 20.0 tokens/s",
                "One response is ready",
            ] {
                assert!(
                    text.contains(label),
                    "Missing comparison result {label} at width {width}"
                );
            }
            assert!(text.contains("Not sent"));
            assert!(!text.contains("Both routes used"));
            assert!(!text.contains("Both responses report model"));
            for (_, node) in &output.platform_output.accesskit_update.unwrap().nodes {
                if node.role() == egui::accesskit::Role::Button {
                    let bounds = node.bounds().unwrap();
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "Comparison button overflow: {bounds:?}"
                    );
                }
            }
            assert!(app.operations.is_empty());
            assert!(app.pending.is_none());
        }
    }

    #[test]
    fn comparison_renderer_ignores_unrelated_results_and_raw_mode() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Benchmark").unwrap();
        app.snapshot = Some(fixture());
        for (view, raw) in [("Benchmark", false), ("Compare two model routes", true)] {
            app.snapshot_view = view.into();
            app.raw_view = raw;
            let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                assert!(!app.render_model_comparison(ui, &ctx))
            });
        }
    }
}
