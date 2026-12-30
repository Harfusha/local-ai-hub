use super::*;

fn cohort() -> Value {
    json!({"records":12,"avg_duration_ms":875.0,"quality_evaluated":9,"quality_pass_rate":1.0,"tests_evaluated":0,"test_pass_rate":null})
}

fn evaluation() -> Value {
    json!({"success":true,"window":{"days":7,"scope":"window"},"summary_cache_stale":false,"detail":{"incomplete":false},
        "evaluation":{"matched_tasks":12,"gate":{"verdict":"hold","reason":"missing_quality_or_test_evidence","minimum_matched_tasks":10},
        "cohorts":{"hub_on":cohort(),"hub_off":cohort()}}})
}

fn render_text(app: &Desktop, width: f32, capture: bool) -> (String, egui::FullOutput) {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(width, 1800.0),
            )),
            ..Default::default()
        },
        |ui| {
            assert!(if capture {
                app.render_laya_capture_summary(ui)
            } else {
                app.render_model_evaluation(ui)
            });
        },
    );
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
fn pass_rates_require_a_valid_measured_denominator_and_preserve_zero() {
    let mut cohort = cohort();
    assert_eq!(
        measured_rate(&cohort, "quality_pass_rate", "quality_evaluated").label,
        "100.0%"
    );
    assert_eq!(
        measured_rate(&cohort, "quality_pass_rate", "quality_evaluated").detail,
        "9 of 12 matched tasks evaluated"
    );
    assert_eq!(
        measured_rate(&cohort, "test_pass_rate", "tests_evaluated").label,
        "Not evaluated"
    );
    cohort["quality_pass_rate"] = json!(0);
    assert_eq!(
        measured_rate(&cohort, "quality_pass_rate", "quality_evaluated").value,
        Some(0.0)
    );
    for bad in [Value::Null, json!(-1), json!(1.1), json!("0.5")] {
        cohort["quality_pass_rate"] = bad;
        assert_eq!(
            measured_rate(&cohort, "quality_pass_rate", "quality_evaluated").value,
            None
        );
    }
    cohort["quality_pass_rate"] = json!(1.0);
    for bad in [Value::Null, json!(0), json!(13)] {
        cohort["quality_evaluated"] = bad;
        assert_eq!(
            measured_rate(&cohort, "quality_pass_rate", "quality_evaluated").value,
            None
        );
    }
}

#[test]
fn measured_pass_rates_do_not_round_partial_results_to_endpoints() {
    use crate::settings::Locale;
    for locale in [Locale::English, Locale::Czech] {
        let cases = [
            (0.0, "0.0%"),
            (0.0004, "<0.1%"),
            (0.0006, "0.1%"),
            (0.5, "50.0%"),
            (0.9994, "99.9%"),
            (0.9996, ">99.9%"),
            (1.0, "100.0%"),
            (f64::MIN_POSITIVE, "<0.1%"),
            (1.0 - f64::EPSILON, ">99.9%"),
        ];
        for (rate, expected) in cases {
            let cohort = json!({
                "records":2500,
                "quality_evaluated":2500,
                "quality_pass_rate":rate,
            });
            let measured = measured_rate_for(locale, &cohort, "quality_pass_rate", "quality_evaluated");
            assert_eq!(measured.label, expected, "reported rate {rate}");
            assert_eq!(measured.value, Some(rate as f32));
        }
    }
}

#[test]
fn duration_and_window_use_reported_samples_and_server_scope() {
    assert_eq!(mean_duration(&cohort()), "875.0 ms");
    assert_eq!(
        mean_duration(&json!({"records":0,"avg_duration_ms":0})),
        "No matched tasks"
    );
    assert_eq!(
        mean_duration(&json!({"records":1,"avg_duration_ms":0})),
        "0.0 ms"
    );
    assert_eq!(mean_duration(&json!({"avg_duration_ms":0})), "Not reported");
    assert_eq!(window_label(&evaluation()), "Server window: last 7 days");
    assert_eq!(
        window_label(&json!({"requested_days":365})),
        "Server window not reported"
    );
    assert_eq!(
        window_label(&json!({"window_days":7,"scope":"window"})),
        "Server window: last 7 days"
    );
}

#[test]
fn evaluation_renders_both_cohorts_and_sample_counts_without_changing_the_gate() {
    for width in [420.0, 1000.0] {
        let mut app = Desktop::new();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Benchmark").unwrap();
        app.snapshot_view = "Evaluation report".into();
        app.evaluation_days = 365;
        app.snapshot = Some(evaluation());
        let (text, output) = render_text(&app, width, false);
        for label in [
            "Hub on",
            "Hub off",
            "Server gate: hold",
            "12 matched task pairs",
            "9 of 12 matched tasks evaluated",
            "Not evaluated",
            "last 7 days",
        ] {
            assert!(text.contains(label), "Missing {label} at {width}");
        }
        assert!(!text.contains("365"));
        for (_, node) in &output.platform_output.accesskit_update.unwrap().nodes {
            if node.role() == egui::accesskit::Role::Button {
                assert!(node.bounds().unwrap().x1 <= f64::from(width));
            }
        }
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
}

#[test]
fn disabled_and_minimal_reports_do_not_fabricate_zero_evidence() {
    for report in [
        json!({"success":true,"enabled":false,"evaluation":{}}),
        json!({"success":true,"status":"unavailable","reason":"telemetry_mode_minimal","evaluation":{}}),
    ] {
        let mut app = Desktop::new();
        (app.page, app.view) = view_destination("Benchmark").unwrap();
        app.snapshot_view = "Evaluation report".into();
        app.snapshot = Some(report);
        let (text, _) = render_text(&app, 600.0, false);
        assert!(text.contains("Evaluation unavailable"));
        assert!(!text.contains("0 matched task pairs"));
        assert!(!text.contains("0.0%"));
    }
}

#[test]
fn collector_keeps_session_scope_and_retained_or_missing_counts_explicit() {
    for (
        width,
        locale,
        enabled,
        expected_status,
        expected_scope,
        expected_retained,
        expected_total_detail,
        expected_queued,
        expected_queue_detail,
        expected_missing,
    ) in [
        (
            420.0,
            crate::settings::Locale::English,
            json!(true),
            "Collector enabled",
            "This Hub process · separate from telemetry period",
            "Retained observation",
            "Collected this session",
            "Queued",
            "Pending at this observation",
            "Not reported",
        ),
        (
            1000.0,
            crate::settings::Locale::Czech,
            json!(false),
            "Sběrač vypnutý",
            "Tento proces Hubu · odděleně od období telemetrie",
            "Zachované pozorování",
            "Nasbíráno v této relaci",
            "Ve frontě",
            "Čekající při tomto pozorování",
            "Neuvedeno",
        ),
        (
            600.0,
            crate::settings::Locale::English,
            Value::Null,
            "Collector status unknown",
            "This Hub process · separate from telemetry period",
            "Retained observation",
            "Collected this session",
            "Queued",
            "Pending at this observation",
            "Not reported",
        ),
    ] {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = locale;
        (app.page, app.view) = view_destination("Laya capture").unwrap();
        app.snapshot_view = "Laya capture".into();
        app.metrics_period = "window".into();
        app.service = Some(false);
        app.snapshot = Some(
            json!({"training_capture":{"enabled":enabled,"total_samples":18,"queue_pending":0,"laya_samples_collected":11,"dpo_pairs_collected":7}}),
        );
        let (text, output) = render_text(&app, width, true);
        for label in [
            expected_scope,
            expected_status,
            expected_retained,
            "18",
            expected_queued,
            "0",
            expected_total_detail,
            expected_queue_detail,
            expected_missing,
        ] {
            assert!(text.contains(label), "Missing {label} at {width}");
        }
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        for label in [expected_scope, expected_status, expected_total_detail] {
            assert!(
                nodes.iter().any(|(_, node)| {
                    node.label() == Some(label) || node.value() == Some(label)
                }),
                "Missing AccessKit label {label:?} at {width}"
            );
        }
        assert_eq!(
            nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() != egui::accesskit::Role::TextRun
                        && (node.label() == Some(expected_status)
                            || node.value() == Some(expected_status))
                })
                .count(),
            1,
            "collector state should appear once at {width}"
        );
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
    assert_eq!(count(&Value::Null), "Not reported");
    assert_eq!(count(&json!(0)), "0");
    assert!(collector_stale(&json!({"snapshot_warming":true})));
    assert!(!collector_stale(&json!({"observability":{"stale":true}})));
}

#[test]
fn laya_metadata_only_reports_observations_not_training_samples_or_paths() {
    for (locale, title, observed, note) in [
        (
            crate::settings::Locale::English,
            "Metadata only",
            "Laya observations",
            "No training content is saved.",
        ),
        (
            crate::settings::Locale::Czech,
            "Pouze metadata",
            "Pozorování Laya",
            "Trénovací obsah se neukládá.",
        ),
    ] {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = locale;
        (app.page, app.view) = view_destination("Laya capture").unwrap();
        app.snapshot_view = "Laya capture".into();
        app.service = Some(true);
        app.snapshot = Some(
            json!({"training_capture":{"enabled":true,"mode":"metadata","total_samples":0,
            "metadata_observations":{"laya":5,"dpo":2,"retrieval":7},"laya_inbox_path":"do-not-show.jsonl"}}),
        );
        let (text, _) = render_text(&app, 600.0, true);
        assert!(text.contains(title) && text.contains(observed) && text.contains(note));
        assert!(text.contains("5") && text.contains("2") && text.contains("7"));
        assert!(!text.contains("do-not-show.jsonl"));
        assert!(!text.contains("Total samples") && !text.contains("Celkem vzorků"));
    }
}

#[test]
fn personal_capture_reports_saved_candidates_not_durable_pending_or_legacy_inboxes() {
    for (locale, title, saved, dropped) in [
        (crate::settings::Locale::English, "Data collection", "Saved candidates", "Dropped observations"),
        (crate::settings::Locale::Czech, "Sběr dat", "Uložené příklady", "Neuložená pozorování"),
    ] {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = locale;
        (app.page, app.view) = view_destination("Laya capture").unwrap();
        app.snapshot_view = "Laya capture".into();
        app.service = Some(true);
        app.snapshot = Some(json!({"training_capture":{"enabled":true,"mode":"personal",
            "authorized_personal_roots_count":1,"queue_pending":2,
            "retrieval_candidates":{"persisted":11,"duplicate":3,"dropped":4},"triplet_inbox_path":"obsolete-placeholder-file"}}));
        let (text, _) = render_text(&app, 600.0, true);
        assert!(text.contains(title) && text.contains(saved) && text.contains(dropped));
        for count in ["11", "3", "4", "2"] { assert!(text.contains(count)); }
        assert!(!text.contains("obsolete-placeholder-file") && !text.contains("Retrieval triplets") && !text.contains("Celkem vzorků"));
    }
}
