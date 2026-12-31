use super::*;

fn hardware() -> Value {
    json!({"success":true,"model":"local-model","streaming":false,"ttft_ms":999.0,"call_latency_ms":850.0,
        "tokens_generated":40,"token_count_estimated":false,"token_count_method":"backend_eval_count",
        "tokens_per_second":50.0,"generation_duration_ms":800.0,"load_duration_ms":40.0,"queue_wait_ms":10.0,
        "hardware_score":61.5,"prompt_eval_count":120,"prompt_eval_count_method":"backend_prompt_eval_count",
        "prompt_eval_duration_ms":10.0,"prefill_tokens_per_second":12000.0,"backend_provider":"ollama",
        "requested_context_tokens":8192,"loaded_model_context_tokens":4096,"context_qualification_status":"below_requested",
        "context_recovery":{"original_num_ctx":8192,"effective_num_ctx":4096,"input_truncated":false,"device_changed":false,"reason":"oom_context_halved"},
        "loaded_model_vram_status":"observed_loaded_model","loaded_model_vram_bytes":1073741824_u64,
        "peak_vram_bytes":2147483648_u64,"peak_vram_scope":"device_wide_sampled_during_inference"})
}

fn suite() -> Value {
    json!({"success":true,"suite":"default","model":"local-model",
    "summary":{"total":2,"passed":1,"failed":1,"quality_passed":0,"pass_rate":0.5,"quality_pass_rate":0.0,"execution_failures":1,"benchmark_valid":true,"role_mismatch":false},
    "cases":[
        {"case_id":"c1","model":"local-model","passed":true,"status":"passed","response_preview":"Here is: return a + b","response_chars":21,"response_tokens_est":7,"duration_ms":45.0,
         "style_quality":{"contains_expected":true,"exact_expected":false,"generic_filler":true,"concise":true,"quality_pass":false}},
        {"case_id":"c2","model":"local-model","passed":false,"status":"error","error":"Execution is still running","outcome_unknown":true,"job_id":"job-12","duration_ms":3000.0,"response_preview":"Partial captured output","response_preview_truncated":true}
    ]})
}

fn prompt() -> Value {
    json!({"success":true,"template":"Hello {name}","rendered_prompt":"Hello Ada","token_estimate":3,"variables_applied":["name","unused"]})
}

fn drift() -> Value {
    json!({"success":true,"suite":"default","status":"regressed","current_pass_rate":0.5,"previous_pass_rate":1.0,"drift_delta":-0.5,
        "summary":{"total":2,"passed":1,"failed":1,"quality_passed":1,"execution_failures":0,"benchmark_valid":true,"role_mismatch":false}})
}

fn app(view: &str, data: Value) -> Desktop {
    let mut app = Desktop::new();
    app.auto_probe = false;
    app.install.root = "/nonexistent-benchmark-results-test".into();
    (app.page, app.view) = view_destination("Benchmark").unwrap();
    app.snapshot_view = view.into();
    app.snapshot = Some(data);
    app
}

fn render(app: &mut Desktop, width: f32, workspace: bool) -> (String, egui::FullOutput) {
    let context = egui::Context::default();
    theme::install(&context);
    context.enable_accesskit();
    let input = egui::RawInput {
        screen_rect: Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(width, 3000.0),
        )),
        ..Default::default()
    };
    let _ = crate::run_ui_frame(&context, input.clone(), |ui| {
        if workspace {
            app.models(ui, &context);
        } else {
            assert!(app.render_benchmark_result(ui, &context));
        }
    });
    let output = crate::run_ui_frame(&context, input, |ui| {
        if workspace {
            app.models(ui, &context);
        } else {
            assert!(app.render_benchmark_result(ui, &context));
        }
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
    (text, output)
}

#[test]
fn hardware_distinguishes_backend_counts_estimates_and_unreported_measurements() {
    let mut result = hardware();
    assert_eq!(token_basis(&result), TokenBasis::Backend);
    result["token_count_estimated"] = json!(true);
    assert_eq!(token_basis(&result), TokenBasis::Unknown);
    result["token_count_estimated"] = Value::Null;
    assert_eq!(token_basis(&result), TokenBasis::Unknown);
    result["token_count_method"] = json!("whitespace_token_estimate_not_model_tokenization");
    assert_eq!(token_basis(&result), TokenBasis::Unknown);
    result["token_count_estimated"] = json!(true);
    assert_eq!(token_basis(&result), TokenBasis::Estimated);
    result["token_count_estimated"] = json!(false);
    assert_eq!(token_basis(&result), TokenBasis::Unknown);
    for bad in [Value::Null, json!(-1), json!(false), json!("50")] {
        assert_eq!(number(&bad, " ms"), "Not reported");
    }
    assert_eq!(number(&json!(0), " ms"), "0.0 ms");
    let (text, _) = render(
        &mut app("Run hardware benchmark", hardware()),
        1000.0,
        false,
    );
    for label in [
        "Not measured",
        "Generation speed",
        "50.0 tokens/s",
        "Context recovery was reported",
        "Whole device during inference",
        "1024.0 MiB",
    ] {
        assert!(text.contains(label), "Missing {label}");
    }
    assert!(
        !text.contains("999.0"),
        "Non-streaming TTFT must not be presented as measured"
    );
}

#[test]
fn stored_and_fresh_speed_share_strict_token_provenance_copy_in_both_locales() {
    use crate::settings::Locale;

    for (estimated, method, en, cs) in [
        (json!(false), json!("backend_eval_count"), "50.0 tokens/s", "50.0 tokenů/s"),
        (json!(true), json!("whitespace_token_estimate_not_model_tokenization"), "50.0 est. words/s", "50.0 odhad slov/s"),
        (Value::Null, Value::Null, "50.0 units/s", "50.0 jednotek/s"),
        (json!(true), json!("backend_eval_count"), "50.0 units/s", "50.0 jednotek/s"),
        (json!(false), json!("whitespace_token_estimate_not_model_tokenization"), "50.0 units/s", "50.0 jednotek/s"),
        (Value::Null, json!("whitespace_token_estimate_not_model_tokenization"), "50.0 units/s", "50.0 jednotek/s"),
    ] {
        let mut data = hardware();
        data["token_count_estimated"] = estimated;
        data["token_count_method"] = method;
        data["available"] = json!(true);
        for (locale, expected) in [(Locale::English, en), (Locale::Czech, cs)] {
            assert_eq!(output_rate(&data, locale).1, expected);
            let mut stored = app("Benchmark", data.clone());
            stored.locale = locale;
            let (summary, _) = render(&mut stored, 1000.0, true);
            assert!(summary.contains(expected), "Saved summary missing {expected}");
            assert!(!summary.contains("A fresh measurement distinguishes"));
            let mut fresh = app("Run hardware benchmark", data.clone());
            fresh.locale = locale;
            let (result, _) = render(&mut fresh, 1000.0, false);
            assert!(result.contains(expected), "Fresh result missing {expected}");
        }
    }
    let mut data = hardware();
    data["tokens_per_second"] = Value::Null;
    assert_eq!(output_rate(&data, Locale::English).1, "Not reported");
    data["tokens_per_second"] = json!(0);
    assert_eq!(output_rate(&data, Locale::English).1, "0.0 tokens/s");
}

#[test]
fn suite_preserves_quality_denominators_execution_failures_partial_output_and_unknown() {
    let (text, _) = render(&mut app("Run evaluation suite", suite()), 1000.0, false);
    for label in [
        "1 / 2 · 50.0%",
        "0 / 2 · 0.0%",
        "Expected text found",
        "Outcome unknown",
        "Partial captured output",
        "shortened excerpt",
        "Combined quality check",
        "Fail",
    ] {
        assert!(text.contains(label), "Missing case evidence: {label}");
    }
    assert_eq!(
        ratio(
            &json!({"total":0,"passed":0}),
            "passed",
            crate::settings::Locale::English
        ),
        "Not reported"
    );
    assert_eq!(
        ratio(
            &json!({"total":2,"passed":3}),
            "passed",
            crate::settings::Locale::English
        ),
        "Not reported"
    );
    assert_eq!(
        ratio(
            &json!({"total":2,"passed":0,"benchmark_valid":false}),
            "passed",
            crate::settings::Locale::English
        ),
        "Not graded"
    );
    assert_eq!(
        case_state(&json!({"status":"error","request_not_sent":true})),
        "Not started"
    );
    assert_eq!(
        case_state(&json!({"status":"passed","passed":true,"outcome_unknown":true})),
        "Outcome unknown"
    );
}

#[test]
fn failed_suite_keeps_real_case_evidence_without_grading_or_confusing_preview_limits() {
    use crate::settings::Locale;
    let mut result = suite();
    result["success"] = json!(false);
    result["summary"] = json!({
        "total":2, "attempted":2, "not_run":0, "passed":1, "failed":1,
        "execution_failures":1, "benchmark_valid":false, "role_mismatch":false,
        "quality_passed":1
    });
    result["cases"] = json!([
        {"case_id":"complete","model":"small-model","passed":true,"status":"passed",
         "response_preview":"return a + b","response_preview_truncated":false,
         "style_quality":{"quality_pass":true}},
        {"case_id":"limited","model":"small-model","passed":false,"status":"error",
         "error":"Evaluation did not return a confirmed complete response",
         "output_truncated":true,"response_preview":"return n % 2 == 0",
         "response_preview_truncated":false,"style_quality":{"contains_expected":false,
         "exact_expected":true,"concise":true,"quality_pass":false}}
    ]);
    assert!(failed_suite_evidence_returned(&result));
    for locale in [Locale::English, Locale::Czech] {
        let tr = |key| translations::text(locale, key);
        let mut view = app("Run evaluation suite", result.clone());
        view.locale = locale;
        let (text, _) = render(&mut view, 1000.0, false);
        for expected in [tr("Operation failed"), tr("Not graded"),
            tr("This run is not a valid quality comparison. Review the case reasons below."),
            tr("Cases attempted"), tr("Cases not run"), "limited", "return n % 2 == 0",
            tr("The runtime reported truncated model output; completion was not confirmed."),
            tr("These checks describe the captured response, not a confirmed completed answer."),
            tr("Combined quality check")] {
            assert!(text.contains(expected), "Missing failure evidence: {expected}");
        }
        assert!(!text.contains("1 / 2 · 50.0%"));
        assert!(!text.contains(tr("The Hub returned a shortened excerpt. Copy contains that captured excerpt.")));
        assert!(view.operations.is_empty());

        let mut preview_only = result.clone();
        let case = &mut preview_only["cases"][1];
        case["output_truncated"] = json!(false);
        case["response_preview_truncated"] = json!(true);
        case["error"] = json!("Another fixture error");
        let mut preview_view = app("Run evaluation suite", preview_only);
        preview_view.locale = locale;
        let (text, _) = render(&mut preview_view, 1000.0, false);
        assert!(text.contains(tr("The Hub returned a shortened excerpt. Copy contains that captured excerpt.")));
        assert!(!text.contains(tr("The runtime reported truncated model output; completion was not confirmed.")));
    }
    for (field, invalid) in [
        ("attempted", json!(1)), ("not_run", json!(1)), ("total", json!(0)),
        ("benchmark_valid", json!(true)), ("attempted", json!("2")),
    ] {
        let mut malformed = result.clone();
        malformed["summary"][field] = invalid;
        assert!(!failed_suite_evidence_returned(&malformed));
    }
    let mut cancelled = result.clone();
    cancelled["summary"]["attempted"] = json!(0);
    cancelled["summary"]["not_run"] = json!(2);
    cancelled["cases"] = json!([]);
    assert!(failed_suite_evidence_returned(&cancelled));
    assert!(!failed_suite_evidence_returned(&json!({"success":false,"error":"not configured"})));

    assert_eq!(incomplete_case_output_note(&json!({"partial":true})),
        Some("The runtime reported a partial response; completion was not confirmed."));
    assert_eq!(incomplete_case_output_note(&json!({"error":"Evaluation did not return a confirmed complete response"})),
        Some("Response completion was not confirmed."));
    assert_eq!(incomplete_case_output_note(&json!({"response_preview_truncated":true,"output_truncated":"true"})), None);
}

#[test]
fn case_filters_reach_evidence_after_the_visible_limit_and_keep_quality_failures() {
    let mut data = suite();
    let cases: Vec<Value> = (0..35).map(|i| json!({"case_id":format!("case-{i:02}"),"passed":true,"status":"passed","style_quality":{"quality_pass":true}})).collect();
    data["cases"] = json!(cases);
    let filter = CaseFilter {
        query: "case-34".into(),
        attention_only: false,
    };
    let matches: Vec<_> = data["cases"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|case| case_matches(case, &filter))
        .collect();
    assert_eq!(matches.len(), 1);
    assert_eq!(matches[0]["case_id"], "case-34");
    let attention = CaseFilter {
        query: String::new(),
        attention_only: true,
    };
    assert!(case_matches(&suite()["cases"][0], &attention));
    assert!(case_matches(&suite()["cases"][1], &attention));
    assert!(!case_matches(&data["cases"][0], &attention));
}

#[test]
fn suite_case_evidence_distinguishes_empty_results_and_localizes_ui_owned_copy() {
    use crate::settings::Locale;

    for locale in [Locale::English, Locale::Czech] {
        let czech = locale == Locale::Czech;
        for cases in [Value::Null, json!({}), json!([])] {
            let mut data = suite();
            data["cases"] = cases;
            let mut screen = app("Run evaluation suite", data);
            screen.locale = locale;
            let (text, _) = render(&mut screen, 1000.0, false);
            assert!(text.contains(translations::text(locale, "Case evidence unavailable")));
            assert!(text.contains(translations::text(locale, "The Hub did not return per-case results for this run.")));
            assert!(!text.contains(translations::text(locale, "No case matches these filters.")));
            assert!(!text.contains(translations::text(locale, "Search cases")));
            assert!(text.contains("1 / 2 · 50.0%"));
            assert!(screen.operations.is_empty());
            assert!(screen.pending.is_none());
        }

        let mut data = suite();
        // Raw captured text remains literal, even when it resembles a UI label.
        data["cases"][0]["response_preview"] = json!("Raw model sentinel Pass");
        data["cases"][0]["response_chars"] = json!(0);
        data["cases"][0]["response_tokens_est"] = Value::Null;
        let mut screen = app("Run evaluation suite", data);
        screen.locale = locale;
        let (text, _) = render(&mut screen, 1000.0, false);
        for label in [
            translations::text(locale, "Model output"),
            translations::text(locale, "Pass"),
            translations::text(locale, "Fail"),
            "Raw model sentinel Pass",
            if czech { "Počet znaků odpovědi: 0" } else { "Response characters: 0" },
            if czech { "Odhad tokenů odpovědi: Nezadáno" } else { "Estimated response tokens: Not reported" },
            if czech { "Odpovídá: 2 · Vráceno záznamů: 2" } else { "2 matching · 2 case records returned" },
        ] {
            assert!(text.contains(label), "missing case evidence copy: {label}");
        }
        if czech {
            assert!(!text.contains("Model output"));
            assert!(!text.contains("Estimated response tokens: Not reported"));
        }

        let context = egui::Context::default();
        theme::install(&context);
        let mut filter = CaseFilter { query: "no-possible-match".into(), attention_only: false };
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO, egui::vec2(1000.0, 3000.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&context, input(), |ui| {
            assert!(suite_result(ui, &suite(), &mut filter, false, locale).is_none());
        });
        let filtered = crate::run_ui_frame(&context, input(), |ui| {
            assert!(suite_result(ui, &suite(), &mut filter, false, locale).is_none());
        });
        let filtered_text = filtered.shapes.iter().filter_map(|shape| match &shape.shape {
            egui::Shape::Text(text) => Some(text.galley.text()),
            _ => None,
        }).collect::<Vec<_>>().join("\n");
        assert!(filtered_text.contains(translations::text(locale, "No case matches these filters.")));
        assert!(filtered_text.contains(if czech { "Odpovídá: 0 · Vráceno záznamů: 2" } else { "0 matching · 2 case records returned" }));
        assert!(!filtered_text.contains(translations::text(locale, "Case evidence unavailable")));
        assert!(screen.operations.is_empty());
        assert!(screen.pending.is_none());
    }
}

#[test]
fn prompt_preview_is_explicitly_estimated_and_does_not_claim_model_inference() {
    let (text, _) = render(
        &mut app("Evaluate prompt template", prompt()),
        1000.0,
        false,
    );
    for label in [
        "Estimated prompt tokens",
        "Hello Ada",
        "Hello {name}",
        "Supplied variable names",
        "unused",
    ] {
        assert!(text.contains(label), "Missing prompt preview: {label}");
    }
    assert!(!text.contains("Generation speed"));
    let original = "ř".repeat(PREVIEW_CHARS + 10);
    assert_eq!(preview(&original).chars().count(), PREVIEW_CHARS);
    assert_eq!(original.chars().count(), PREVIEW_CHARS + 10);
}

#[test]
fn drift_baseline_does_not_fabricate_previous_evidence_and_deltas_are_percentage_points() {
    let (rendered, _) = render(&mut app("Run evaluation drift", drift()), 1000.0, false);
    assert!(rendered.contains("-50.0 percentage points"));
    let mut partial = drift();
    partial["previous_pass_rate"] = Value::Null;
    assert_eq!(drift_change_locale(&partial, crate::settings::Locale::English), "Not reported");
    let mut baseline = drift();
    baseline["status"] = json!("baseline");
    baseline["previous_pass_rate"] = json!(0.5);
    baseline["drift_delta"] = json!(0);
    let (text, _) = render(&mut app("Run evaluation drift", baseline), 1000.0, false);
    assert!(text.contains("Baseline recorded"));
    assert!(text.contains("No previous run"));
    assert!(!text.contains("+0.0 percentage points"));
    assert_eq!(pass_rate(&json!(1.1)), "Not reported");
    assert_eq!(pass_rate(&Value::Null), "Not reported");
}

#[test]
fn drift_pass_rates_do_not_round_partial_outcomes_to_endpoints() {
    for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
        for (rate, expected) in [
            (0.0, "0.0%"),
            (1e-12, "<0.1%"),
            (0.0004, "<0.1%"),
            (0.0006, "0.1%"),
            (0.5, "50.0%"),
            (0.9994, "99.9%"),
            (0.9996, ">99.9%"),
            (1.0 - 1e-12, ">99.9%"),
            (1.0, "100.0%"),
        ] {
            assert_eq!(pass_rate_locale(&json!(rate), locale), expected, "reported rate {rate}");
        }
        for invalid in [Value::Null, json!(-0.1), json!(1.1), json!(true), json!("0.5")] {
            assert_eq!(pass_rate_locale(&invalid, locale), translations::text(locale, "Not reported"));
        }
    }
}

#[test]
fn links_use_only_real_request_or_trace_identifiers_and_unknown_stays_visible() {
    assert_eq!(
        trace_destination(&json!({"job_id":"job-1","case_id":"case-1"})),
        None
    );
    assert_eq!(
        trace_destination(&json!({"request_id":"req-1"})),
        Some(Destination::Request("req-1".into()))
    );
    assert_eq!(
        trace_destination(&json!({"trace_id":"trace-1","request_id":"req-1"})),
        Some(Destination::Trace("trace-1".into()))
    );
    let result = json!({"success":false,"outcome_unknown":true,"error_code":"eval_history_write_failed","request_id":"req-1"});
    let (text, _) = render(&mut app("Run evaluation drift", result), 600.0, false);
    assert!(text.contains("Outcome unknown"));
    assert!(text.contains("eval_history_write_failed"));
    assert!(text.contains("Inspect request trace"));
    assert!(!text.contains("0.0%"));
}

#[test]
fn evaluation_case_trace_controls_identify_their_exact_destination() {
    for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
        let title = match locale {
            crate::settings::Locale::English => "Inspect request trace",
            crate::settings::Locale::Czech => "Prohlédnout stopu požadavku",
        };
        let mut result = suite();
        result["trace_id"] = json!("suite-trace");
        result["cases"][0]["trace_id"] = json!("case-trace");
        result["cases"][1]["request_id"] = json!("case-request");
        let mut app = app("Run evaluation suite", result);
        app.locale = locale;
        let (_, output) = render(&mut app, 1000.0, false);
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let names = nodes.iter().filter_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button).then(|| node.label()).flatten()
        }).collect::<Vec<_>>();
        for (field, id) in [("trace_id", "suite-trace"), ("trace_id", "case-trace"), ("request_id", "case-request")] {
            let expected = format!("{title} · {field}: {id}");
            assert!(names.contains(&expected.as_str()), "Missing {expected}: {names:?}");
        }
        assert!(!names.contains(&title));
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
}

#[test]
fn disabled_trace_control_retains_identity_without_becoming_actionable() {
    let context = egui::Context::default();
    theme::install(&context);
    context.enable_accesskit();
    let input = || egui::RawInput {
        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(600.0, 400.0))),
        ..Default::default()
    };
    let result = json!({"request_id":"blocked-request"});
    let draw = |ui: &mut egui::Ui| {
        assert_eq!(trace_button(ui, &result, false, crate::settings::Locale::English), None);
    };
    let _ = crate::run_ui_frame(&context, input(), draw);
    let output = crate::run_ui_frame(&context, input(), draw);
    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
    let button = nodes.iter().find_map(|(_, node)| {
        (node.role() == egui::accesskit::Role::Button
            && node.label() == Some("Inspect request trace · request_id: blocked-request")).then_some(node)
    }).expect("Disabled trace control keeps exact destination identity");
    assert!(button.is_disabled());
}

#[test]
fn every_result_renders_at_compact_and_full_width_without_new_work() {
    for width in [420.0, 1000.0] {
        for (view, result) in [
            ("Run hardware benchmark", hardware()),
            ("Run evaluation suite", suite()),
            ("Evaluate prompt template", prompt()),
            ("Run evaluation drift", drift()),
        ] {
            let mut app = app(view, result);
            let (_, output) = render(&mut app, width, false);
            for (_, node) in &output.platform_output.accesskit_update.unwrap().nodes {
                if matches!(
                    node.role(),
                    egui::accesskit::Role::Button | egui::accesskit::Role::TextInput
                ) {
                    let bounds = node.bounds().unwrap();
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "Overflow in {view} at {width}: {bounds:?}"
                    );
                }
            }
            assert!(app.operations.is_empty());
            assert!(app.pending.is_none());
        }
    }
}

#[test]
fn prompt_form_rejects_non_scalar_variables_before_user_can_submit() {
    let mut app = app("Benchmark", json!({"available":false}));
    app.benchmark_operation = "Prompt evaluation".into();
    app.prompt_eval_variables = r#"{"name":{"nested":true}}"#.into();
    let (text, output) = render(&mut app, 420.0, true);
    assert!(text.contains("Preview a prompt"));
    assert!(text.contains("Local preview"));
    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
    let button = nodes
        .iter()
        .find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Preview prompt template"))
            .then_some(node)
        })
        .unwrap();
    assert!(button.is_disabled());
    assert!(app.operations.is_empty());
    assert_eq!(
        prompt_variables_error(r#"{"name":"Ada","enabled":true,"count":1}"#),
        None
    );
    assert!(prompt_variables_error(r#"{"value":null}"#).is_some());
    assert!(prompt_variables_error("[]").is_some());
}

#[test]
fn result_renderer_ignores_raw_mode_and_unrelated_snapshots() {
    let context = egui::Context::default();
    let mut app = app("Benchmark", hardware());
    let _ = crate::run_ui_frame(&context, Default::default(), |ui| {
        assert!(!app.render_benchmark_result(ui, &context))
    });
    app.snapshot_view = "Run hardware benchmark".into();
    app.raw_view = true;
    let _ = crate::run_ui_frame(&context, Default::default(), |ui| {
        assert!(!app.render_benchmark_result(ui, &context))
    });
}

#[test]
fn compact_full_window_keeps_suite_controls_and_all_primary_hardware_measurements_visible() {
    for (view, data, labels) in [
        (
            "Run evaluation suite",
            suite(),
            vec![
                "Expected-text checks",
                "1 / 2 · 50.0%",
                "Quality checks",
                "0 / 2 · 0.0%",
                "Execution failures",
                "Total cases",
                "Search cases",
                "Needs attention",
            ],
        ),
        (
            "Run hardware benchmark",
            hardware(),
            vec![
                "First visible token",
                "Not measured",
                "Full call latency",
                "850.0 ms",
                "Generation speed",
                "50.0 tokens/s",
                "Output count",
                "40",
            ],
        ),
    ] {
        let mut app = app(view, data);
        app.service = Some(true);
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let workspace = egui::Id::unique(("workspace_panel", app.scope_id, app.current()));
        context.data_mut(|data| data.insert_temp(workspace, false));
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 600.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&context, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&context, input(), |ui| app.render_ui(ui));
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        for label in labels {
            let node = nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label() == Some(label) || node.value() == Some(label)).then_some(node)
                })
                .unwrap_or_else(|| panic!("Missing compact benchmark content in {view}: {label}"));
            let bounds = node.bounds().unwrap();
            assert!(bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y0 >= 120.0 && bounds.y1 <= 540.0,
                "Benchmark content is outside the first usable viewport in {view}: {label}: {bounds:?}");
        }
        if view == "Run evaluation suite" {
            let input = nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::TextInput
                        && node.labelled_by().iter().any(|label_id| {
                            nodes.iter().any(|(id, label)| {
                                id == label_id && (label.label() == Some("Search cases")
                                    || label.value() == Some("Search cases"))
                            })
                        }))
                    .then_some(node)
                })
                .expect("Case search input is accessible");
            assert!(
                input.bounds().unwrap().y1 <= 540.0,
                "Case search requires scrolling before it can be used: {:?}",
                input.bounds()
            );
        }
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
}


#[test]
fn hardware_evidence_exposes_reported_digest_request_and_execution_identity() {
    use crate::settings::Locale;
    let mut result = hardware();
    let digest = "a".repeat(64);
    let prompt = "b".repeat(64);
    result["model_digest_status"] = json!("backend_reported_installed");
    result["model_digest"] = json!(digest);
    result["request_identity"] = json!({
        "prompt_sha256": prompt, "max_output_tokens": 4096,
        "requested_context_tokens": 8192, "thinking": false
    });
    result["execution_identity"] = json!({
        "provider": "magnitude", "quantization": "IQ2", "device": "CUDA0",
        "runtime_version": "example-runtime"
    });
    for locale in [Locale::English, Locale::Czech] {
        let tr = |key| translations::text(locale, key);
        let rows = hardware_identity_fields(&result, locale);
        assert_eq!(rows.len(), 8);
        assert_eq!(rows[0].1, "a".repeat(64));
        assert_eq!(rows[1].1, "b".repeat(64));
        assert_eq!(rows[2].1, "4096");
        assert_eq!(rows[3].1, tr("No"));
        assert_eq!(rows[4].1, "magnitude");
        assert_eq!(rows[5].1, "IQ2");
        assert_eq!(rows[6].1, "CUDA0");
        assert_eq!(rows[7].1, "example-runtime");
        let mut app = app("Run hardware benchmark", result.clone());
        app.locale = locale;
        let (text, _) = render(&mut app, 1000.0, false);
        for (label, _) in rows {
            assert!(text.contains(tr(label)), "Missing {label}");
        }
        assert!(text.contains(&"a".repeat(64)));
        assert!(text.contains(&"b".repeat(64)));
        assert!(text.contains("IQ2"));
        assert!(app.operations.is_empty());
    }
}

#[test]
fn hardware_identity_does_not_infer_missing_or_invalid_evidence() {
    use crate::settings::Locale;
    assert!(hardware_identity_fields(&hardware(), Locale::English).is_empty());
    let result = json!({
        "model_digest_status": "unavailable",
        "model_digest": "a".repeat(64),
        "request_identity": {
            "prompt_sha256": "g".repeat(64), "max_output_tokens": "512",
            "thinking": "false"
        },
        "execution_identity": {"provider": false, "quantization": 4,
                               "device": "", "runtime_version": ["1"]}
    });
    let rows = hardware_identity_fields(&result, Locale::English);
    assert_eq!(rows.len(), 7);
    assert!(rows.iter().all(|(_, value)| value == "Not reported"));
    let invalid = json!({"model_digest_status":"owned_magnitude_verified","model_digest":"short"});
    assert_eq!(
        hardware_identity_fields(&invalid, Locale::English),
        vec![("Reported installed model SHA-256", "Not reported".to_owned())]
    );
}
