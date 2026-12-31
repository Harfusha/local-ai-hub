use super::*;

fn report() -> Value {
    json!({"success":true,"timestamp":1796069554.25,"checks":[
        {"component":"SQLite Databases","status":"OK","detail":"4 active databases in state"},
        {"component":"Preprocessor","status":"OFF","detail":"2 projects tracked"},
        {"component":"NVIDIA GPU","status":"WARN","detail":"No NVIDIA telemetry available"},
        {"component":"Inference Backend (Ollama)","status":"FAIL","detail":"Configured server is offline"},
        {"component":"Additional probe","status":"UNKNOWN","detail":"Probe did not complete"}
    ]})
}

fn app(snapshot: Value) -> Desktop {
    let mut app = Desktop::new();
    app.auto_probe = false;
    (app.page, app.view) = view_destination("Diagnostics").unwrap();
    app.snapshot_view = "Diagnostics".into();
    app.snapshot = Some(snapshot);
    app
}

fn render(app: &mut Desktop, width: f32) -> (String, egui::FullOutput) {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(width, 2400.0),
            )),
            ..Default::default()
        },
        |ui| {
            assert!(app.render_diagnostic_result(ui, &ctx));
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
fn report_delivery_does_not_hide_failed_disabled_or_unreported_checks() {
    for width in [420.0, 1000.0] {
        let mut app = app(report());
        let (text, output) = render(&mut app, width);
        for expected in [
            "Failed: 1",
            "Warning: 1",
            "Passed: 1",
            "Disabled: 1",
            "Unreported: 1",
            "Configured server is offline",
            "2 projects tracked",
            "Unrecognized reported status: UNKNOWN",
            "Inspect Ollama",
            "Inspect GPU",
            "Inspect projects",
            "Run checks again",
        ] {
            assert!(text.contains(expected), "Missing {expected} at {width}");
        }
        let positions: Vec<_> = [
            "Configured server is offline",
            "No NVIDIA telemetry available",
            "Probe did not complete",
            "2 projects tracked",
            "4 active databases in state",
        ]
        .iter()
        .map(|text_part| text.find(text_part).unwrap())
        .collect();
        assert!(positions.windows(2).all(|pair| pair[0] < pair[1]));
        assert!(!text.contains("All reported checks passed"));
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
        for (_, node) in &output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
        {
            if matches!(
                node.label(),
                Some("Run checks again" | "Inspect Ollama" | "Inspect GPU")
            ) {
                let bounds = node.bounds().unwrap();
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                    "Clipped control: {bounds:?}"
                );
            }
        }
    }
}

#[test]
fn empty_missing_failed_and_unknown_reports_never_certify_health() {
    for (report, expected) in [
        (json!({"success":true}), "Check results unavailable"),
        (json!({"success":true,"checks":[]}), "No checks reported"),
        (
            json!({"success":false,"error":"Read failed","checks":[{"status":"OK"}]}),
            "Diagnostic run failed",
        ),
        (
            json!({"success":true,"outcome_unknown":true,"checks":[{"status":"OK"}]}),
            "Run outcome unknown",
        ),
        (
            json!({"checks":[{"status":"OK"}]}),
            "Run outcome not reported",
        ),
        (
            json!({"success":true,"checks":[null,{}, {"status":true}]}),
            "Unreported: 3",
        ),
    ] {
        let (text, _) = render(&mut app(report), 600.0);
        assert!(text.contains(expected), "Missing {expected}");
        assert!(!text.contains("All reported checks passed"));
        assert!(!text.contains("completed run"));
    }
    let (text, _) = render(
        &mut app(json!({"success":true,"checks":[{"status":"OK","component":"SQLite Databases"}]})),
        600.0,
    );
    assert!(text.contains("All reported checks passed"));
    assert!(text.contains("No detail supplied for this check"));
}

#[test]
fn a_running_diagnostic_operation_cannot_be_submitted_again_from_the_report() {
    let mut app = app(report());
    let (_, receiver) = mpsc::channel();
    let (key, mutating) = request_operation_key(&request("doctor", json!({})));
    app.operations.push(RunningOperation {
        request_id: 17,
        scope_id: app.scope_id,
        key,
        conflict_scope: app.repo.clone(),
        label: "Diagnostics".into(),
        mutating,
        lifecycle_restart: false,
        receiver,
    });
    let report = app.snapshot.take();
    app.snapshot_view.clear();
    let (progress, _) = render(&mut app, 420.0);
    assert!(progress.contains("Running checks…"));
    assert!(!progress.contains("No data loaded"));
    app.snapshot = report;
    app.snapshot_view = "Diagnostics".into();

    let (text, output) = render(&mut app, 420.0);
    assert!(text.contains("Running checks…"));
    assert!(!text.contains("Run checks again"));
    let control = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .find_map(|(_, node)| (node.label() == Some("Running checks…")).then_some(node))
        .expect("Missing diagnostic progress control");
    assert!(control.is_disabled());
    assert_eq!(app.operations.len(), 1);
    assert!(app.pending.is_none());
}

#[test]
fn filter_keeps_report_totals_and_exact_related_destinations() {
    let mut app = app(report());
    app.filter = "SERVER IS OFFLINE".into();
    let (text, _) = render(&mut app, 600.0);
    assert!(text.contains("Showing 1 of 1 matching checks · 5 in the report"));
    assert!(text.contains("Report recorded ·"));
    assert!(text.contains("Passed: 1"));
    assert!(text.contains("Configured server is offline"));
    assert!(!text.contains("4 active databases in state"));
    app.filter = "no-such-component".into();
    assert!(render(&mut app, 600.0).0.contains("No matching checks"));
    for component in [
        "Inference Backend",
        "Inference Backend (Ollama)",
        "Inference Backend (llama.cpp)",
        "NVIDIA GPU",
        "SQLite Databases",
        "Preprocessor",
    ] {
        assert!(view_destination(related_workspace(component).unwrap().1).is_some());
    }
    assert!(related_workspace("Unknown provider (Ollama)").is_none());
    let export = view_destination("Project and diagnostics archives")
        .expect("Canonical diagnostic export destination");
    assert_eq!(
        PAGES[export.0].1[export.1],
        "Project and diagnostics archives"
    );
    assert!(view_destination("Export & restore").is_none());
}

#[test]
fn log_route_context_carries_failure_and_warning_counts() {
    let checks = report()["checks"].as_array().cloned().unwrap();
    assert_eq!(
        diagnostic_log_context(crate::settings::Locale::English, Some(&checks)),
        "Diagnostic report · 1 failures · 1 warnings"
    );
    assert_eq!(
        diagnostic_log_context(crate::settings::Locale::English, None),
        "Diagnostic report"
    );
}

#[test]
fn oversized_check_details_are_unicode_safe_and_explicitly_bounded() {
    let detail = "č🦀".repeat(3000);
    let (shown, truncated) = bounded_text(&detail, MAX_DETAIL_CHARS);
    assert_eq!(shown.chars().count(), MAX_DETAIL_CHARS);
    assert!(truncated);
    let (text, _) = render(
        &mut app(
            json!({"success":true,"checks":[{"component":"Custom","status":"WARN","detail":detail}]}),
        ),
        600.0,
    );
    assert!(text.contains("Showing the first 4,096 characters"));
    assert!(!text.contains(&detail));
    assert_eq!(bounded_text("č🦀", 2), ("č🦀".into(), false));
}

#[test]
fn technical_view_and_other_workspace_results_keep_their_own_renderer() {
    let mut app = app(report());
    let ctx = egui::Context::default();
    app.raw_view = true;
    crate::run_ui_frame(&ctx, Default::default(), |ui| {
        assert!(!app.render_diagnostic_result(ui, &ctx))
    });
    app.raw_view = false;
    app.snapshot_view = "Maintenance".into();
    crate::run_ui_frame(&ctx, Default::default(), |ui| {
        assert!(!app.render_diagnostic_result(ui, &ctx))
    });
}

#[test]
fn status_chip_filter_survives_cached_navigation_and_language_change() {
    use crate::settings::Locale;
    let rows = [
        (Verdict::Failed, "FAIL", "fixture detail A"),
        (Verdict::Warning, "WARN", "fixture detail B"),
        (Verdict::Passed, "OK", "fixture detail C"),
        (Verdict::Disabled, "OFF", "fixture detail D"),
        (Verdict::Unreported, "UNKNOWN", "fixture detail E"),
    ];
    let (settings_page, settings_view) = view_destination("Settings").unwrap();
    let (diagnostics_page, diagnostics_view) = view_destination("Diagnostics").unwrap();
    for (from, to) in [(Locale::English, Locale::Czech), (Locale::Czech, Locale::English)] {
        for (verdict, _, selected_detail) in rows {
            let checks: Vec<_> = rows.iter().map(|(_, raw, detail)| {
                json!({"component":"Fixture check","status":raw,"detail":detail})
            }).collect();
            let mut app = app(json!({"success":true,"checks":checks}));
            app.installation_open = false;
            app.locale = from;
            app.filter = verdict.label(from).to_owned();
            assert!(app.navigate(settings_page, settings_view));
            app.locale = to;
            assert!(app.navigate(diagnostics_page, diagnostics_view));
            assert_eq!(app.filter, verdict.label(from));
            assert!(Verdict::from_filter(&app.filter) == Some(verdict));
            let (text, _) = render(&mut app, 600.0);
            for (_, _, detail) in rows {
                assert_eq!(text.contains(detail), detail == selected_detail, "{detail}");
            }
            assert!(app.operations.is_empty());
            assert!(app.pending.is_none());
        }
    }
}

#[test]
fn exact_bilingual_status_labels_do_not_capture_ordinary_text_search() {
    use crate::settings::Locale;
    for verdict in [Verdict::Failed, Verdict::Warning, Verdict::Passed, Verdict::Disabled, Verdict::Unreported] {
        for locale in [Locale::English, Locale::Czech] {
            let label = verdict.label(locale);
            assert!(Verdict::from_filter(label) == Some(verdict));
            assert!(Verdict::from_filter(&format!("{label} ")).is_none());
            assert!(Verdict::from_filter(&label.to_lowercase()).is_none());
        }
    }
    let mut app = app(report());
    app.locale = Locale::Czech;
    app.filter = "2 projects tracked".into();
    assert!(Verdict::from_filter(&app.filter).is_none());
    assert!(render(&mut app, 600.0).0.contains("Sledované projekty"));
    app.filter = "SERVER IS OFFLINE".into();
    assert!(render(&mut app, 600.0).0.contains("Configured server is offline"));
}

#[test]
fn status_chip_click_and_clear_update_rows_on_the_release_frame() {
    use crate::settings::Locale;
    let mut app = app(report());
    app.locale = Locale::English;
    // A cached Czech selection is active on the English badge.
    app.filter = Verdict::Failed.label(Locale::Czech).to_owned();
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO, egui::vec2(800.0, 2400.0),
                )),
                events,
                ..Default::default()
            },
            |ui| assert!(app.render_diagnostic_result(ui, &ctx)),
        )
    };
    let click = |app: &mut Desktop| {
        let _ = frame(app, vec![]);
        let output = frame(app, vec![]);
        let bounds = output.platform_output.accesskit_update.unwrap().nodes
            .into_iter().find_map(|(_, node)| {
                (node.label() == Some("Failed: 1")).then(|| node.bounds()).flatten()
            }).expect("diagnostic Failed badge");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let mut output = None;
        for pressed in [true, false] {
            output = Some(frame(app, vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ]));
        }
        output.unwrap()
    };
    let text = |output: &egui::FullOutput| {
        output.shapes.iter().filter_map(|shape| match &shape.shape {
            egui::Shape::Text(text) => Some(text.galley.text()),
            _ => None,
        }).collect::<Vec<_>>().join("\n")
    };
    let cleared = click(&mut app);
    assert!(app.filter.is_empty());
    assert!(text(&cleared).contains("4 active databases in state"));
    assert!(text(&cleared).contains("Configured server is offline"));
    let selected = click(&mut app);
    assert_eq!(app.filter, "Failed");
    assert!(!text(&selected).contains("4 active databases in state"));
    assert!(text(&selected).contains("Configured server is offline"));
    assert!(app.operations.is_empty());
    assert!(app.pending.is_none());
}

#[test]
fn legacy_gpu_report_preserves_real_zero_and_labels_unreported_telemetry() {
    use crate::settings::Locale::{Czech, English};
    let cases = [
        (
            "N/A · 0 / 0 MB VRAM (0°C)",
            "GPU telemetry not reported",
            "Telemetrie GPU nebyla nahlášena",
        ),
        (
            "Intel Arc · 0 / 0 MB VRAM (0°C)",
            "Intel Arc · VRAM usage and capacity not reported · Temperature not reported",
            "Intel Arc · Využití a kapacita VRAM nebyly nahlášeny · Teplota nebyla nahlášena",
        ),
        (
            "AMD Radeon · 0 / 8192 MB VRAM (0°C)",
            "AMD Radeon · Reported VRAM capacity: 8192 MB · VRAM usage not verified · Temperature not reported",
            "AMD Radeon · Nahlášená kapacita VRAM: 8192 MB · Využití VRAM nebylo ověřeno · Teplota nebyla nahlášena",
        ),
        (
            "NVIDIA GPU · 0 / 16384 MB VRAM (0.0°C)",
            "NVIDIA GPU · 0 / 16384 MB VRAM (0.0°C)",
            "NVIDIA GPU · 0 / 16384 MB VRAM (0.0°C)",
        ),
        (
            "AMD Radeon · 0 / 8192 MB VRAM (0.0°C)",
            "AMD Radeon · 0 / 8192 MB VRAM (0.0°C)",
            "AMD Radeon · 0 / 8192 MB VRAM (0.0°C)",
        ),
        (
            "NVIDIA GPU · 0 / 16384 MB VRAM (None°C)",
            "NVIDIA GPU · Reported VRAM capacity: 16384 MB · VRAM usage not verified · Temperature not reported",
            "NVIDIA GPU · Nahlášená kapacita VRAM: 16384 MB · Využití VRAM nebylo ověřeno · Teplota nebyla nahlášena",
        ),
        (
            "AMD Radeon GPU · 512 / 1024 MB VRAM (0°C)",
            "AMD Radeon GPU · 512 / 1024 MB VRAM · Temperature not reported",
            "AMD Radeon GPU · 512 / 1024 MB VRAM · Teplota nebyla nahlášena",
        ),
    ];
    for (raw, english, czech) in cases {
        assert_eq!(check_summary("NVIDIA GPU", raw, English), english);
        assert_eq!(check_summary("NVIDIA GPU", raw, Czech), czech);
        assert_eq!(check_summary("Other component", raw, English), raw);
    }
    for raw in [
        "No NVIDIA telemetry available",
        "GPU · 512 / 1024 MB VRAM (44°C)",
        "GPU · 2048 / 1024 MB VRAM (0°C)",
        "GPU · 00 / 0 MB VRAM (0°C)",
        "GPU · 0 / 0 MB VRAM (not observed°C)",
    ] {
        assert_eq!(check_summary("NVIDIA GPU", raw, English), raw);
        assert_eq!(check_summary("NVIDIA GPU", raw, Czech), raw);
    }
    assert_eq!(component_title("NVIDIA GPU", English), "GPU");
    assert_eq!(component_title("NVIDIA GPU", Czech), "GPU");
    assert_eq!(
        related_workspace("NVIDIA GPU"),
        Some(("Inspect GPU", "GPU"))
    );
    assert_eq!(diagnostic_vram("GPU · 512 / 1024 MB VRAM (0°C)"), Some(0.5));
    assert_eq!(diagnostic_vram("GPU · 0 / 0 MB VRAM (0°C)"), None);
    let unknown = json!({"component":"NVIDIA GPU","status":"WARN","detail":cases[0].0});
    assert!(check_matches(
        &unknown,
        "telemetrie gpu nebyla nahlášena",
        Czech
    ));
    assert!(check_matches(&unknown, "nvidia gpu", English));
}

#[test]
fn diagnostic_gpu_card_is_vendor_neutral_and_keeps_raw_record() {
    for (locale, unavailable, memory_unknown, capacity_reported) in [
        (
            crate::settings::Locale::English,
            "GPU telemetry not reported",
            "VRAM usage and capacity not reported",
            "Reported VRAM capacity: 8192 MB",
        ),
        (
            crate::settings::Locale::Czech,
            "Telemetrie GPU nebyla nahlášena",
            "Využití a kapacita VRAM nebyly nahlášeny",
            "Nahlášená kapacita VRAM: 8192 MB",
        ),
    ] {
        let input = json!({"success":true,"checks":[
            {"component":"NVIDIA GPU","status":"WARN","detail":"N/A · 0 / 0 MB VRAM (0°C)"},
            {"component":"NVIDIA GPU","status":"OK","detail":"Intel Arc · 0 / 0 MB VRAM (0°C)"},
            {"component":"NVIDIA GPU","status":"OK","detail":"AMD Radeon · 0 / 8192 MB VRAM (0°C)"}
        ]});
        let mut desktop = app(input.clone());
        desktop.locale = locale;
        let (text, _) = render(&mut desktop, 1000.0);
        for expected in [
            unavailable,
            memory_unknown,
            capacity_reported,
            "Intel Arc",
            "AMD Radeon",
        ] {
            assert!(text.contains(expected), "Missing {expected}: {text}");
        }
        assert!(!text.contains("NVIDIA GPU"));
        assert!(!text.contains("0 / 0 MB VRAM"));
        assert!(!text.contains("(0°C)"));
        assert_eq!(desktop.snapshot.as_ref(), Some(&input));
    }
}
