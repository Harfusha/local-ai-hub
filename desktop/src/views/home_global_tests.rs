use super::*;

#[test]
fn endpoint_overview_distinguishes_loading_error_unknown_and_missing_counts() {
    assert_eq!(
        endpoint_counts_status(None),
        "Endpoint counts are loading."
    );
    assert_eq!(
        endpoint_counts_status(Some(&json!({"overview_endpoint_stats":{"success":false}}))),
        "Endpoint counts could not be loaded."
    );
    assert_eq!(
        endpoint_counts_status(Some(&json!({"overview_endpoint_stats":{"available":false}}))),
        "Endpoint counts are unavailable."
    );
    assert_eq!(
        endpoint_counts_status(Some(&json!({"overview_endpoint_stats":{"success":true,"outcome_unknown":true}}))),
        "Endpoint counts are unavailable."
    );
    assert_eq!(
        endpoint_counts_status(Some(&json!({}))),
        "Endpoint summary was not included in this snapshot."
    );
    assert_eq!(
        endpoint_counts_status(Some(&json!({"overview_endpoint_stats":{"success":true}}))),
        "Endpoint counts were not reported."
    );
    for (english, czech) in [
        ("Endpoint counts are loading.", "Počty endpointů se načítají."),
        (
            "Endpoint summary was not included in this snapshot.",
            "Souhrn endpointů není součástí tohoto přehledu.",
        ),
        (
            "Endpoint counts could not be loaded.",
            "Počty endpointů se nepodařilo načíst.",
        ),
        (
            "Endpoint counts were not reported.",
            "Počty endpointů nebyly nahlášeny.",
        ),
        (
            "Traffic history, not a live availability check.",
            "Historie volání, nikoli test aktuální dostupnosti.",
        ),
    ] {
        assert_eq!(translations::text(settings::Locale::Czech, english), czech);
    }
}

#[test]
fn overview_warming_retry_waits_for_the_next_interval() {
    assert!(!overview_warming_retry_due(10.0, None));
    assert!(!overview_warming_retry_due(14.99, Some(15.0)));
    assert!(overview_warming_retry_due(15.0, Some(15.0)));
    assert!(overview_warming_retry_due(16.0, Some(15.0)));
}

#[test]
fn overview_missing_snapshot_exposes_accessible_refresh_action() {
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        let mut desktop = app(observed());
        desktop.locale = locale;
        desktop.snapshot = None;
        let ctx = context();
        let size = egui::vec2(1000.0, 700.0);
        let output = frame(&mut desktop, &ctx, size, vec![], false);
        let label = translations::text(locale, "Refresh overview");
        let empty_state = translations::text(locale, "Overview not loaded. Refresh to try again.");
        assert!(labels(&output).contains(&empty_state));

        let button = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button
                    && node.label().or_else(|| node.value()) == Some(label)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing accessible Home retry button for {locale:?}"));
        let pos = egui::pos2(
            ((button.x0 + button.x1) / 2.0) as f32,
            ((button.y0 + button.y1) / 2.0) as f32,
        );

        for pressed in [true, false] {
            frame(
                &mut desktop,
                &ctx,
                size,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        pressed,
                        button: egui::PointerButton::Primary,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
                false,
            );
        }
        assert_eq!(
            desktop
                .operations
                .iter()
                .filter(|operation| operation.label == "Overview")
                .count(),
            1
        );
    }
}

#[test]
fn overview_warming_refresh_guard_survives_a_missing_snapshot() {
    let (attempted, refresh_due) = overview_warming_refresh_state(Some(true), false);
    assert!(!attempted);
    assert!(refresh_due);

    let attempted = true; // The safe refresh path records this before dispatch.
    let (attempted, refresh_due) = overview_warming_refresh_state(None, attempted);
    assert!(attempted);
    assert!(!refresh_due);

    let (attempted, refresh_due) = overview_warming_refresh_state(Some(true), attempted);
    assert!(attempted);
    assert!(!refresh_due);

    let (attempted, refresh_due) = overview_warming_refresh_state(Some(false), attempted);
    assert!(!attempted);
    assert!(!refresh_due);

    let (attempted, refresh_due) = overview_warming_refresh_state(Some(true), attempted);
    assert!(!attempted);
    assert!(refresh_due);
}

#[test]
fn overview_short_current_work_labels_remain_clear_in_czech() {
    let short = current_work_metric_short_label("Active requests");
    assert_eq!(short, "Requests");
    assert_eq!(translations::text(settings::Locale::Czech, short), "Požadavky");
}

#[test]
fn overview_back_restore_matches_only_original_request_link() {
    let active_target = OverviewRestoreTarget {
        panel: HomePanel::Live,
        row: OverviewRowTarget::CurrentWorkRequest("req-original".into()),
    };
    assert!(current_work_restore_matches(Some(&active_target), Some("req-original")));
    assert!(!current_work_restore_matches(Some(&active_target), Some("req-neighbor")));
    assert!(!current_work_restore_matches(Some(&active_target), None));
    let reordered = [Some("req-neighbor"), Some("req-original")];
    assert_eq!(
        reordered.iter().position(|id| current_work_restore_matches(Some(&active_target), *id)),
        Some(1)
    );
    let missing = [Some("req-neighbor")];
    assert!(missing.iter().all(|id| !current_work_restore_matches(Some(&active_target), *id)));

    let recent_target = OverviewRestoreTarget {
        panel: HomePanel::Requests,
        row: OverviewRowTarget::RecentRequest("request:req-original:created:0".into()),
    };
    assert!(recent_request_restore_matches(
        Some(&recent_target),
        "request:req-original:created:0"
    ));
    assert!(!recent_request_restore_matches(
        Some(&recent_target),
        "request:req-neighbor:created:0"
    ));
    assert!(!recent_request_restore_matches(Some(&recent_target), ""));
    let reordered_keys = [
        "request:req-neighbor:created:0",
        "request:req-original:created:0",
    ];
    assert_eq!(
        reordered_keys
            .iter()
            .position(|key| recent_request_restore_matches(Some(&recent_target), key)),
        Some(1)
    );
    let missing_key = ["request:req-neighbor:created:0"];
    assert!(missing_key
        .iter()
        .all(|key| !recent_request_restore_matches(Some(&recent_target), key)));
}

#[test]
fn overview_endpoint_links_open_exact_groups_and_clear_stale_filters() {
    let stats = json!({
        "window":"stored_since_reset", "total_items":4, "unused_count":1,
        "slow_count":2, "failing_count":1, "unknown_outcomes":7,
        "items":[
            {"type":"endpoint","name":"unused","calls":0,"issues":[]},
            {"type":"endpoint","name":"fast","calls":300,"p95_ms":10,"fail_calls":1,"issues":[]},
            {"type":"mcp","name":"slow","calls":30,"p95_ms":8000,"issues":["slow"]},
            {"type":"endpoint","name":"both","calls":10,"p95_ms":6000,"issues":["slow","failing"]}
        ]
    });
    let home = json!({"overview_endpoint_stats":stats});
    for (label, scope, count) in [
        ("Used · 3", "active", 3),
        ("Unused · 1", "unused", 1),
        ("Slow · 2", "slow", 2),
        ("Failing · 1", "failing", 1),
        ("Open endpoint analytics", "all", 4),
    ] {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut action = None;
        let mut frame = |events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(740.0, 480.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    if let Some(Action::Endpoints(group)) =
                        endpoint_metrics(ui, settings::Locale::English, Some(&home), false)
                    {
                        action = Some(group);
                    }
                },
            )
        };
        let tree = frame(vec![]).platform_output.accesskit_update.unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| node.label().or_else(|| node.value()) == Some("Requests with an unknown outcome: 7")));
        let b = tree.nodes.iter().find(|(_, n)| n.label() == Some(label))
            .and_then(|(_, n)| n.bounds()).unwrap_or_else(|| panic!("Missing {label}"));
        let pos = egui::pos2(((b.x0 + b.x1) / 2.0) as f32, ((b.y0 + b.y1) / 2.0) as f32);
        for pressed in [true, false] {
            let _ = frame(vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, pressed, button: egui::PointerButton::Primary, modifiers: egui::Modifiers::NONE,
            }]);
        }
        let mut app = Desktop::ready_for_test();
        app.filter = "old".into();
        app.endpoint_type = "mcp".into();
        app.select_endpoint_group(action.unwrap());
        assert!(app.filter.is_empty());
        assert_eq!(app.endpoint_type, "all");
        assert_eq!(app.endpoint_scope, scope);
        let rows = stats["items"].as_array().unwrap().iter()
            .filter(|item| records::endpoint_matches(item, &app.endpoint_scope)).count();
        assert_eq!(rows, count);
        if matches!(scope, "slow" | "failing") {
            for rank in [records::endpoint_traffic_rows, records::endpoint_latency_rows] {
                assert_eq!(rank(&stats, "all", scope, "").len(), count);
                let reduced = rank(&stats, "endpoint", scope, "BOTH");
                assert_eq!(reduced.len(), 1);
                assert_eq!(reduced[0]["name"], "both");
                assert!(rank(&stats, "mcp", scope, "both").is_empty());
            }
        }
    }
}

#[test]
fn project_path_preview_preserves_the_path_separator() {
    assert_eq!(
        project_path_preview(r"C:\Users\Example\repo"),
        "…\\Example\\repo"
    );
    assert_eq!(project_path_preview("/home/adam/repo"), "…/adam/repo");
}

fn observed() -> Value {
    json!({
        "success":true, "hub_online":true, "snapshot_cached":false, "degraded":false,
        "dependency_status":{
            "preprocessing.status":{"degraded":false},
            "telemetry.summary":{"degraded":false},
            "scheduler":{"degraded":false}
        },
        "preprocessing":{"success":true, "enabled":true, "paused":false, "projects":[
            {"root":"/projects/atlas-a", "project":"Atlas", "status":"running", "phase":"code_index", "overall_progress_pct":45.0, "is_worktree":false},
            {"root":"/archive/atlas-b", "project":"Atlas", "status":"complete", "phase":"complete", "overall_progress_pct":100.0, "is_worktree":true},
            {"root":"/projects/lumen", "project":"Lumen", "status":"waiting", "waiting":true, "waiting_reason":"GPU busy"}
        ]},
        "scheduler":{"inflight":2, "inflight_jobs":[{"job_id":"running-1","state":"running"},{"job_id":"running-2","state":"running"}], "queued":0, "pending_jobs_total":0, "pending_jobs":[], "pending_jobs_truncated":false},
        "observability":{"enabled":true, "scope":"process", "active_request_count":1,
            "active_requests":[{"request_id":"active-exact-1", "action":"local_ai_repo", "agent":"codex", "age_ms":3200}],
            "recent_http":[
                {"id":103, "created_at":100, "request_id":"request-common-prefix-aaaaaaaa", "root":"/projects/atlas-a", "action":"local_ai_repo", "agent":"codex", "status_code":200, "success":true, "duration_ms":95.0, "error_type":""},
                {"id":102, "created_at":90, "request_id":"request-common-prefix-bbbbbbbb", "root":"/archive/atlas-b", "action":"local_ai_work", "agent":"codex", "status_code":200, "success":false, "duration_ms":350.0, "error_type":"blocked"},
                {"id":101, "created_at":80, "request_id":"request-unknown", "root":"", "action":"local_ai_artifact", "agent":"codex", "status_code":503, "success":false, "duration_ms":1000.0, "error_type":"outcome_unknown"}
            ]}
    })
}

#[test]
fn overview_lists_current_api_and_scheduler_work_with_exact_destinations() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(1);
    snapshot["observability"]["active_requests"] = json!([
        {"request_id":"active-exact-1","action":"local_ai_repo","agent":"codex","age_ms":3200}
    ]);
    snapshot["scheduler"]["inflight"] = json!(1);
    snapshot["scheduler"]["inflight_jobs"] = json!([
        {"job_id":"running-1","state":"running","source":"codex","model":"qwen-local","wait_ms":1250,"service_ms":9800}
    ]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(1);
    snapshot["scheduler"]["pending_jobs"] = json!([
        {"job_id":"queued-1","state":"queued","source":"opencode","model":"llama-local","wait_ms":2400,"wait_reason":"gpu-reservation"}
    ]);
    let mut app = app(snapshot);
    let ctx = context();
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let metric_labels = labels(&output);
    for label in [
        "Current work",
        "State",
        "Agent / source",
        "Model",
        "Wait reason",
        "Duration",
        "API request",
        "Scheduler running",
        "Queued",
        "codex · Repository tools",
        "qwen-local",
        "Waiting for a GPU reservation",
        "Request age: 3.2 s",
        "Service time: 9.8 s",
        "2.4 s",
    ] {
        assert!(
            metric_labels.contains(&label),
            "Missing current-work detail {label}: {metric_labels:?}"
        );
    }
    assert!(metric_labels.contains(&"3 reported records"));
    let left = |label: &str| {
        output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| node.value() == Some(label) || node.label() == Some(label))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing column or value {label}"))
            .x0
    };
    for (heading, value) in [
        ("State", "API request"),
        ("Agent / source", "codex · Repository tools"),
        ("Model", "qwen-local"),
        ("Wait", "2.4 s"),
        ("Duration", "Service time: 9.8 s"),
        ("Wait reason", "Waiting for a GPU reservation"),
    ] {
        assert!(
            (left(heading) - left(value)).abs() <= 1.0,
            "{heading} and {value} misaligned"
        );
    }
    click_in_row(&mut app, &ctx, "API request", "Find trace");
    assert_eq!(app.current(), "Trace index");
    assert_eq!(app.trace_request_id, "active-exact-1");
}

#[test]
fn overview_without_request_identity_offers_the_active_list() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(1);
    snapshot["observability"]["active_requests"] = json!([
        {"action":"local_ai_repo","agent":"codex","age_ms":1200}
    ]);
    let mut app = app(snapshot);
    let ctx = context();
    click_in_row(&mut app, &ctx, "API request", "Show list");
    assert_eq!(app.current(), "Active requests");
    assert!(app.trace_request_id.is_empty());
}

#[test]
fn overview_does_not_open_trace_for_non_exact_active_request_id() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(1);
    snapshot["observability"]["active_requests"] = json!([
        {"request_id":"request-similar-1", "request_id_exact":false, "action":"local_ai_repo", "agent":"codex", "age_ms":1200}
    ]);
    let mut app = app(snapshot);
    let ctx = context();
    click_in_row(&mut app, &ctx, "API request", "Show list");
    assert_eq!(app.current(), "Active requests");
    assert!(app.trace_request_id.is_empty());
}

#[test]
fn wide_current_work_hides_empty_optional_columns_and_preserves_known_zero() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(1);
    snapshot["observability"]["active_requests"] = json!([
        {"action":"local_ai_repo", "agent":"codex", "age_ms":1200}
    ]);
    snapshot["scheduler"]["inflight"] = json!(1);
    snapshot["scheduler"]["inflight_jobs"] = json!([
        {"job_id":"running-without-optional-fields", "state":"running", "source":"worker", "service_ms":2300}
    ]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(0);
    snapshot["scheduler"]["pending_jobs"] = json!([]);
    let ctx = context();
    let render = |snapshot: &Value, locale| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 800.0),
                )),
                ..Default::default()
            },
            |ui| {
                current_work(
                    ui,
                    locale,
                    Some(snapshot),
                    Some(&snapshot["observability"]),
                    Some(&snapshot["scheduler"]),
                    Some(&snapshot["observability"]),
                    true,
                    None,
                    None,
                    None,
                );
            },
        )
    };
    let omitted = render(&snapshot, settings::Locale::English);
    let omitted_labels = labels(&omitted);
    for label in ["State", "Agent / source", "Duration"] {
        assert!(omitted_labels.contains(&label), "Missing mandatory {label}: {omitted_labels:?}");
    }
    for optional in ["Model", "Wait", "Wait reason"] {
        assert!(!omitted_labels.contains(&optional), "Empty optional column remains: {omitted_labels:?}");
    }
    assert_eq!(
        rendered_label_count(&omitted, "Not reported in these rows: Model, Wait, Wait reason."),
        1,
        "Omitted optional details get one compact hint"
    );
    let left = |output: &egui::FullOutput, label: &str| {
        output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing table cell {label:?}"))
            .x0
    };
    assert!((left(&omitted, "State") - left(&omitted, "API request")).abs() <= 1.0);
    assert!((left(&omitted, "Agent / source") - left(&omitted, "codex · Repository tools")).abs() <= 1.0);
    assert!((left(&omitted, "Duration") - left(&omitted, "Request age: 1.2 s")).abs() <= 1.0);

    snapshot["scheduler"]["inflight_jobs"][0]["wait_ms"] = json!(0);
    let zero_wait = render(&snapshot, settings::Locale::English);
    let zero_labels = labels(&zero_wait);
    assert!(zero_labels.contains(&"Wait"), "Known zero must keep Wait column: {zero_labels:?}");
    assert!(zero_labels.contains(&"0.0 s"), "Known zero must remain visible: {zero_labels:?}");
    assert!(!zero_labels.contains(&"Model"));
    assert!(!zero_labels.contains(&"Wait reason"));
    assert!((left(&zero_wait, "Wait") - left(&zero_wait, "0.0 s")).abs() <= 1.0);

    let czech = render(&snapshot, settings::Locale::Czech);
    let omitted_in_czech = format!(
        "{}, {}",
        translations::text(settings::Locale::Czech, "Model"),
        translations::text(settings::Locale::Czech, "Wait reason")
    );
    let czech_hint = translations::text(settings::Locale::Czech, "Not reported in these rows: {}.")
        .replace("{}", &omitted_in_czech);
    assert_eq!(rendered_label_count(&czech, &czech_hint), 1);
}

#[test]
fn overview_current_work_keeps_known_rows_visible_in_narrow_layout() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(1);
    snapshot["observability"]["active_requests"] = json!([
        {"request_id":"active-narrow","request_id_exact":true,"action":"local_ai_repo","agent":"codex","age_ms":3200}
    ]);
    snapshot["scheduler"]["inflight"] = json!(1);
    snapshot["scheduler"]["inflight_jobs"] = json!([
        {"job_id":"running-narrow","state":"running","source":"codex","model":"qwen-local","wait_ms":1250,"service_ms":9800}
    ]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(1);
    snapshot["scheduler"]["pending_jobs"] = json!([
        {"job_id":"queued-narrow","state":"queued","source":"opencode","model":"llama-local","wait_ms":2400,"wait_reason":"gpu-reservation"}
    ]);
    let mut desktop_app = app(snapshot.clone());
    let output = frame(
        &mut desktop_app,
        &context(),
        egui::vec2(800.0, 1800.0),
        vec![],
        false,
    );
    let narrow_labels = labels(&output);
    for expected in [
        "Current work",
        "API request",
        "codex · Repository tools",
        "Scheduler running",
        "Model: qwen-local · Wait: 1.2 s",
        "Request age: 3.2 s",
        "Service time: 9.8 s",
        "opencode",
    ] {
        assert!(
            narrow_labels.contains(&expected),
            "Missing {expected}: {narrow_labels:?}"
        );
    }

    let ctx = context();
    let direct = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 620.0),
            )),
            ..Default::default()
        },
        |ui| {
            current_work(
                ui,
                settings::Locale::English,
                Some(&snapshot),
                Some(&snapshot["observability"]),
                Some(&snapshot["scheduler"]),
                Some(&snapshot["observability"]),
                true,
                None,
                None,
                None,
            );
        },
    );
    let card_labels = labels(&direct);
    assert!(
        card_labels.contains(&"Model: llama-local · Wait: 2.4 s · Wait reason: Waiting for a GPU reservation"),
        "Narrow current-work card omitted the wait reason: {card_labels:?}"
    );
    assert!(!card_labels.iter().any(|label| label.contains(": —")));

    let update = direct.platform_output.accesskit_update.as_ref().unwrap();
    let bounds_for = |label: &str, role: egui::accesskit::Role, row: Option<egui::accesskit::Rect>| {
        update
            .nodes
            .iter()
            .filter(|(_, node)| {
                node.role() == role && node.label().or_else(|| node.value()) == Some(label)
            })
            .filter_map(|(_, node)| node.bounds())
            .filter(|bounds| {
                row.is_none_or(|row| bounds.y0 < row.y1 + 3.0 && bounds.y1 > row.y0 - 3.0)
            })
            .min_by(|left, right| {
                let center_y = |bounds: &egui::accesskit::Rect| (bounds.y0 + bounds.y1) * 0.5;
                let target = row.as_ref().map_or(0.0, center_y);
                (center_y(left) - target)
                    .abs()
                    .total_cmp(&(center_y(right) - target).abs())
            })
            .unwrap_or_else(|| panic!("Missing {label:?} bounds in current-work card"))
    };
    let mut action_lefts = Vec::new();
    for (state, source, action) in [
        ("API request", "codex · Repository tools", "Find trace"),
        ("Scheduler running", "codex", "Show list"),
        ("Queued", "opencode", "Show list"),
    ] {
        let state_bounds = bounds_for(state, egui::accesskit::Role::Label, None);
        let source_bounds = bounds_for(source, egui::accesskit::Role::Label, Some(state_bounds));
        let action_bounds = bounds_for(action, egui::accesskit::Role::Button, Some(state_bounds));
        let center_y = |bounds: &egui::accesskit::Rect| (bounds.y0 + bounds.y1) * 0.5;
        assert!(
            (center_y(&source_bounds) - center_y(&state_bounds)).abs() <= 3.0,
            "{source} should stay on the {state} row: {source_bounds:?} {state_bounds:?}"
        );
        assert!(
            (center_y(&action_bounds) - center_y(&state_bounds)).abs() <= 3.0,
            "{action} should stay on the {state} row: {action_bounds:?} {state_bounds:?}"
        );
        assert!(
            action_bounds.x0 >= source_bounds.x1,
            "{action} should be clearly to the right of {source}: {action_bounds:?} {source_bounds:?}"
        );
        assert!(
            action_bounds.x0 >= 0.0 && action_bounds.x1 <= 800.0,
            "{action} must not be clipped at 800pt: {action_bounds:?}"
        );
        action_lefts.push(action_bounds.x0);
    }
    assert!(
        action_lefts.iter().all(|left| (left - action_lefts[0]).abs() <= 1.0),
        "Find trace and both Show list actions should share a left edge: {action_lefts:?}"
    );
}

#[test]
fn overview_current_work_metrics_use_compact_aligned_rows_at_390px_in_czech() {
    let locale = settings::Locale::Czech;
    let mut snapshot = observed();
    snapshot["overview_resident_models"] = json!({
        "success":true,
        "loaded_models":["resident-qwen"]
    });
    snapshot["observability"]["scope"] = json!("window");
    snapshot["observability"]["window_days"] = json!(7);
    snapshot["observability"]["inference_events"] = json!(7);
    snapshot["observability"]["by_model"] = json!([
        {"model":"used-llama", "calls":7}
    ]);
    snapshot["observability"]["active_request_count"] = json!(11);
    snapshot["observability"]["active_requests"] = json!([]);
    snapshot["scheduler"]["inflight"] = json!(22);
    snapshot["scheduler"]["inflight_jobs"] = json!([]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(33);
    snapshot["scheduler"]["pending_jobs"] = json!([]);
    let ctx = context();
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(390.0, 900.0),
            )),
            ..Default::default()
        },
        |ui| {
            current_work(
                ui,
                locale,
                Some(&snapshot),
                Some(&snapshot["observability"]),
                Some(&snapshot["scheduler"]),
                Some(&snapshot["observability"]),
                true,
                None,
                None,
                None,
            );
        },
    );
    let update = output.platform_output.accesskit_update.as_ref().unwrap();
    let period = translations::text(locale, "Last {} days").replace("{}", "7");
    let model_value = format!("used-llama · 7 · {period}");
    let expected = [
        format!("{} · 11", translations::text(locale, "Active requests")),
        format!("{} · 22", translations::text(locale, "Running jobs")),
        format!("{} · 33", translations::text(locale, "Queued jobs")),
        format!("{} · resident-qwen", translations::text(locale, "Main loaded models")),
        format!("{} · {model_value}", translations::text(locale, "Models used · calls in period")),
    ];
    let mut bounds = Vec::new();
    for label in &expected {
        let rect = update
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label().or_else(|| node.value()) == Some(label.as_str())
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing compact metric link {label:?}"));
        assert!(rect.x0 >= 0.0 && rect.x1 <= 390.0, "Metric outside narrow window: {label:?} {rect:?}");
        assert!(rect.y1 - rect.y0 <= 31.0, "Metric row became tall: {label:?} {rect:?}");
        bounds.push(rect);
    }
    for pair in bounds.windows(2) {
        assert!(pair[0].y1 <= pair[1].y0, "Compact metric rows overlap or reorder: {pair:?}");
        assert!((pair[0].x0 - pair[1].x0).abs() <= 1.0, "Metric rows do not share left edge: {pair:?}");
        assert!((pair[0].x1 - pair[1].x1).abs() <= 1.0, "Metric rows do not share right edge: {pair:?}");
    }
    let value_right = |value: &str| {
        update
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some(value))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing compact metric value {value:?}"))
            .x1
    };
    let value_edges = ["11", "22", "33", "resident-qwen", model_value.as_str()]
        .map(value_right);
    assert!(
        value_edges.iter().all(|edge| (edge - value_edges[0]).abs() <= 2.0),
        "Metric values must share right edge: {value_edges:?}"
    );
    assert!(labels(&output).contains(&"Využití modelů"), "Long metric label should use compact Czech copy");

    let mut unavailable_snapshot = snapshot.clone();
    unavailable_snapshot["overview_resident_models"]["success"] = json!(false);
    let unavailable = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(390.0, 900.0),
            )),
            ..Default::default()
        },
        |ui| {
            current_work(
                ui,
                locale,
                Some(&unavailable_snapshot),
                Some(&unavailable_snapshot["observability"]),
                Some(&unavailable_snapshot["scheduler"]),
                Some(&unavailable_snapshot["observability"]),
                true,
                None,
                None,
                None,
            );
        },
    );
    let unknown_accessible = format!(
        "{} · {}",
        translations::text(locale, "Main loaded models"),
        translations::text(locale, "Not reported")
    );
    assert!(labels(&unavailable).contains(&"—"), "Unknown stays visually distinct from zero");
    assert!(unavailable.platform_output.accesskit_update.as_ref().unwrap().nodes.iter().any(
        |(_, node)| node.role() == egui::accesskit::Role::Button
            && node.label().or_else(|| node.value()) == Some(unknown_accessible.as_str())
    ));
}

#[test]
fn overview_scheduler_source_prefers_the_reported_source_then_agent() {
    assert_eq!(scheduler_source(&json!({"source":"worker","agent":"agent"})), "worker");
    assert_eq!(scheduler_source(&json!({"source":" ","agent":"agent"})), "agent");
    assert_eq!(scheduler_source(&json!({})), "—");
}

#[test]
fn overview_localizes_request_age_and_service_time() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(1);
    snapshot["observability"]["active_requests"] = json!([
        {"request_id":"active-cz","action":"local_ai_repo","agent":"codex","age_ms":3200}
    ]);
    snapshot["scheduler"]["inflight"] = json!(1);
    snapshot["scheduler"]["inflight_jobs"] = json!([
        {"job_id":"running-cz","state":"running","source":"codex","model":"qwen-local","wait_ms":1250,"service_ms":9800}
    ]);
    let mut desktop_app = app(snapshot);
    desktop_app.locale = settings::Locale::Czech;
    let output = frame(
        &mut desktop_app,
        &context(),
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let labels = labels(&output);
    assert!(labels.contains(&"Doba"));
    assert!(labels.contains(&"Stáří požadavku: 3.2 s"));
    assert!(labels.contains(&"Doba zpracování: 9.8 s"));
}

#[test]
fn overview_wait_reason_is_human_readable() {
    assert_eq!(
        wait_reason(settings::Locale::English, Some("gpu-reservation")),
        "Waiting for a GPU reservation"
    );
    assert_eq!(
        wait_reason(settings::Locale::Czech, Some("gpu-reservation")),
        "Čeká na rezervaci GPU"
    );
    assert_eq!(
        overview_wait_reason(settings::Locale::English, "Waiting for scheduler background capacity"),
        "Waiting for scheduler background capacity"
    );
    assert_eq!(
        overview_wait_reason(settings::Locale::Czech, "Waiting for scheduler background capacity"),
        "Čeká na kapacitu plánovače na pozadí"
    );
    assert_eq!(
        overview_wait_reason(settings::Locale::Czech, "Waiting for preprocessing slot (max 6)"),
        "Čeká na volný slot předzpracování (max 6)"
    );
    assert_eq!(
        overview_wait_reason(settings::Locale::English, "GPU busy"),
        "GPU busy"
    );
    assert_eq!(
        overview_wait_reason(settings::Locale::Czech, "GPU busy"),
        "GPU je vytížené"
    );
    assert_eq!(
        overview_wait_reason(settings::Locale::Czech, "custom backend wait"),
        "custom backend wait"
    );
}

#[test]
fn overview_paging_row_summarizes_known_waits_for_selected_page_only() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"][2]["status"] = json!("waiting");
    snapshot["preprocessing"]["projects"][2]["waiting"] = json!(true);
    snapshot["preprocessing"]["projects"][2]["waiting_reason"] =
        json!("Queued for worker execution");
    snapshot["preprocessing"]["projects"]
        .as_array_mut()
        .unwrap()
        .extend((0..7).map(|index| {
            json!({
                "root": format!("/projects/paging-{index}"),
                "project": format!("Paging {index}"),
                "status": "ready",
                "root_available": true
            })
        }));
    let inventory = project_inventory(Some(&snapshot["preprocessing"]));
    assert!(inventory.groups.len() > PROJECT_PAGE_SIZE, "fixture must span two pages");
    let waiting_index = inventory
        .groups
        .iter()
        .position(|group| group.projects.iter().any(|project| project["root"] == "/projects/lumen"))
        .expect("waiting project must have a listed group");
    assert!(waiting_index < PROJECT_PAGE_SIZE, "waiting project must be on page one");
    assert_eq!(inventory.groups[waiting_index].projects.len(), 1, "waiting row must be expanded");
    let mut app = app(snapshot);
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");
    let size = egui::vec2(1200.0, 1800.0);

    let output = frame(&mut app, &ctx, size, vec![], false);
    let first_labels = labels(&output);
    assert!(first_labels.contains(&"Page 1 of 2 · Known waits here: 1"));
    assert!(first_labels.contains(&"Indexing waiting"));

    click(&mut app, &ctx, "Next projects", 0);
    let output = frame(&mut app, &ctx, size, vec![], false);
    let second_labels = labels(&output);
    assert!(second_labels.contains(&"Page 2 of 2"));
    assert!(!second_labels.contains(&"Page 2 of 2 · Known waits here: 1"));
}

#[test]
fn background_worker_summary_distinguishes_last_verified_load_cpu_and_unavailable() {
    use settings::Locale;
    let mut sample = json!({"background_gpu": {
        "enabled": true, "model": "configured-only", "lease": true, "server_online": true, "active": 1,
        "preprocessing_accelerator": {"qualified": true, "reason":"verified_owned_cuda_device", "device":"CUDA0"},
        "models":[{"name":"native-q4", "model":"native-q4", "backend":"llama.cpp-cuda", "status":"loaded"}],
        "cpu_fallback":{"enabled":true,"server_online":false,"capacity_reserved":false,"cleanup_unconfirmed":false}
    }});
    let expected = "native-q4 · CUDA0 · Last verified load · Active jobs: 1";
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)), Some((expected.into(), Some(1))));
    assert_eq!(background_worker_summary(Locale::Czech, Some(&sample)).unwrap().0,
        "native-q4 · CUDA0 · Naposledy ověřené načtení · Aktivní úlohy: 1");
    sample["background_gpu"]["active"] = json!(0);
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)).unwrap().0,
        "native-q4 · CUDA0 · Last verified load · Active jobs: 0");
    sample["snapshot_cached"] = json!(true);
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)),
        Some(("native-q4 · CUDA0 · Last verified load · Active jobs: 0 · Last reported".into(), None)));
    sample["snapshot_cached"] = json!(false);
    sample["dependency_status"]["background_gpu"] = json!({"degraded":true});
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)), Some(("Not reported".into(), None)));
    sample["dependency_status"]["background_gpu"] = json!({"degraded":false});
    sample["background_gpu"]["preprocessing_accelerator"] = json!({"qualified":true,"reason":"verified_owned_sycl_device","device":"SYCL0"});
    let wrong_backend = background_worker_summary(Locale::English, Some(&sample)).unwrap().0;
    assert!(wrong_backend.contains("GPU worker unverified") && !wrong_backend.contains("native-q4"));
    sample["background_gpu"]["models"][0]["backend"] = json!("llama.cpp-sycl");
    assert!(background_worker_summary(Locale::English, Some(&sample)).unwrap().0.contains("native-q4 · SYCL0"));
    for (field, invalid) in [("qualified", json!(false)), ("device", json!(null)), ("reason", json!("unqualified"))] {
        let mut bad = sample.clone();
        bad["background_gpu"]["preprocessing_accelerator"][field] = invalid;
        assert!(!background_worker_summary(Locale::English, Some(&bad)).unwrap().0.contains("native-q4"));
    }
    sample["background_gpu"]["lease"] = json!(false);
    sample["background_gpu"]["server_online"] = json!(false);
    sample["background_gpu"]["cpu_fallback"]["server_online"] = json!(true);
    sample["background_gpu"]["cpu_fallback"]["capacity_reserved"] = json!(true);
    sample["background_gpu"]["active"] = json!(2);
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)),
        Some(("CPU worker online · Active jobs: 2".into(), Some(2))));
    sample["background_gpu"]["cpu_fallback"]["cleanup_unconfirmed"] = json!(true);
    assert!(background_worker_summary(Locale::English, Some(&sample)).unwrap().0.starts_with("CPU worker unverified"));
    sample["background_gpu"]["cpu_fallback"]["cleanup_unconfirmed"] = json!(false);
    sample["background_gpu"]["cpu_fallback"]["server_online"] = json!(false);
    sample["background_gpu"]["cpu_fallback"]["capacity_reserved"] = json!(false);
    sample["background_gpu"]["active"] = json!(0);
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)), Some(("No worker loaded".into(), Some(0))));
    sample["background_gpu"]["enabled"] = json!(false);
    sample["background_gpu"]["cpu_fallback"]["enabled"] = json!(false);
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)), Some(("Workers disabled".into(), Some(0))));
    assert_eq!(background_worker_summary(Locale::English, Some(&json!({"background_gpu":{}}))), Some(("Not reported".into(), None)));
    assert_eq!(background_worker_summary(Locale::English, Some(&json!({}))), None);
}

#[test]
fn background_worker_summary_distinguishes_configured_route_and_startup_blocker() {
    use settings::Locale;
    let mut sample = json!({"background_gpu": {
        "enabled": true, "model": "qwen3.5:4b-q4_K_M", "lease": false, "server_online": false, "active": 0,
        "preprocessing_accelerator": {"preferred": "cuda", "qualified": false,
            "reason":"isolated_cuda_candidate_not_running_or_unqualified", "device":null},
        "cpu_fallback":{"enabled":true,"server_online":false,"capacity_reserved":false,"cleanup_unconfirmed":false},
        "startup_circuit_model":"qwen3.5:4b-q4_K_M", "startup_circuit_open":false,
        "startup_recovery_used":false, "retry_after_seconds":12.1, "last_error":"private path must not display"
    }});
    let expected = "No worker loaded · Configured model: qwen3.5:4b-q4_K_M · CUDA preferred; route not running or unverified · GPU startup deferred: 13 s";
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)), Some((expected.into(), Some(0))));
    let cs = background_worker_summary(Locale::Czech, Some(&sample)).unwrap().0;
    assert!(cs.contains("Nastavený model: qwen3.5:4b-q4_K_M") && cs.contains("Start GPU odložen: 13 s"));
    assert!(!cs.contains("private path"));
    sample["background_gpu"]["startup_circuit_open"] = json!(true);
    sample["background_gpu"]["startup_recovery_used"] = json!(true);
    let blocked = background_worker_summary(Locale::English, Some(&sample)).unwrap().0;
    assert!(blocked.contains("GPU startup blocked after failures") && !blocked.contains("deferred"));
    sample["background_gpu"]["startup_circuit_model"] = json!("different-model");
    assert!(!background_worker_summary(Locale::English, Some(&sample)).unwrap().0.contains("startup"));
    sample["background_gpu"]["startup_circuit_model"] = json!("qwen3.5:4b-q4_K_M");
    sample["snapshot_cached"] = json!(true);
    let stale = background_worker_summary(Locale::English, Some(&sample)).unwrap();
    assert!(stale.0.ends_with("Last reported") && !stale.0.contains("startup"));
    assert_eq!(stale.1, None);
    sample["snapshot_cached"] = json!(false);
    sample["background_gpu"]["startup_circuit_open"] = json!(false);
    sample["background_gpu"]["retry_after_seconds"] = json!(0);
    sample["background_gpu"]["preprocessing_accelerator"] = json!({"preferred":"integrated_gpu","qualified":false,"reason":"isolated_non_vulkan_igpu_provider_unavailable"});
    let igpu = background_worker_summary(Locale::English, Some(&sample)).unwrap().0;
    assert!(igpu.contains("Integrated GPU preferred; route unavailable") && !igpu.contains("CUDA preferred"));
    sample["background_gpu"]["enabled"] = json!(false);
    sample["background_gpu"]["preprocessing_accelerator"] = json!({"preferred":"cpu","qualified":false,"reason":"cpu_preprocessing_policy"});
    let cpu_only = background_worker_summary(Locale::English, Some(&sample)).unwrap().0;
    assert!(cpu_only.contains("Configured model: qwen3.5:4b-q4_K_M · CPU policy") && !cpu_only.contains("startup"));
    sample["background_gpu"]["cpu_fallback"]["enabled"] = json!(false);
    assert_eq!(background_worker_summary(Locale::English, Some(&sample)), Some(("Workers disabled".into(), Some(0))));
}

#[test]
fn background_worker_summary_never_labels_unverified_or_foreign_models_as_loaded() {
    use settings::Locale;
    let mut sample = json!({"background_gpu": {
        "enabled":true,"model":"configured-q4", "lease":true,"server_online":true,"active":1,
        "preprocessing_accelerator":{"preferred":"cuda","qualified":true,"reason":"verified_owned_cuda_device","device":"CUDA0"},
        "models":[{"name":"loaded-draft","model":"loaded-draft","status":"loaded","backend":"llama.cpp-cuda"}],
        "cpu_fallback":{"enabled":true,"server_online":false,"capacity_reserved":false,"cleanup_unconfirmed":false}
    }});
    let separate = background_worker_summary(Locale::English, Some(&sample)).unwrap().0;
    assert!(separate.contains("loaded-draft · CUDA0 · Last verified load"));
    assert!(separate.contains("Configured model: configured-q4 · CUDA preferred"));
    sample["background_gpu"]["models"][0]["name"] = json!("configured-q4");
    sample["background_gpu"]["models"][0]["model"] = json!("configured-q4");
    let same = background_worker_summary(Locale::English, Some(&sample)).unwrap().0;
    assert!(same.contains("configured-q4 · CUDA0 · Last verified load") && !same.contains("Configured model"));
    sample["background_gpu"]["preprocessing_accelerator"]["qualified"] = json!(false);
    sample["background_gpu"]["preprocessing_accelerator"]["reason"] = json!("isolated_cuda_candidate_not_running_or_unqualified");
    let unverified = background_worker_summary(Locale::English, Some(&sample)).unwrap().0;
    assert!(unverified.contains("GPU worker unverified") && !unverified.contains("Last verified load"));
    for raw in ["private path\\model.gguf", "C:/private/model.gguf", "/private/model.gguf"] {
        sample["background_gpu"]["model"] = json!(raw);
        assert!(!background_worker_summary(Locale::English, Some(&sample)).unwrap().0.contains(raw));
    }
}

fn background_cleanup_hold_sample() -> Value {
    // Actual paired-cleanup status: ordinary server is hidden but the separate
    // owned Job has not been proven drained.
    json!({"background_gpu":{
        "enabled":true, "model":"configured-q4", "lease":false,
        "server_online":false, "ready":false, "active":0, "cleanup_unconfirmed":true,
        "preprocessing_accelerator":{"preferred":"cuda","qualified":false,
            "reason":"paired_qualification_cleanup_unconfirmed","device":null},
        "models":[],
        "cpu_fallback":{"enabled":true,"server_online":false,"capacity_reserved":false,"cleanup_unconfirmed":false},
        "startup_circuit_model":"configured-q4","retry_after_seconds":12.1
    }})
}

#[test]
fn background_worker_cleanup_hold_never_reports_idle_or_loaded() {
    let mut snapshot = background_cleanup_hold_sample();
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        let t = |label| translations::text(locale, label);
        let (worker, active) = background_worker_summary(locale, Some(&snapshot)).unwrap();
        assert_eq!(active, None);
        assert!(worker.contains(t("Worker cleanup unconfirmed")));
        assert!(worker.contains(&format!("{}: configured-q4", t("Configured model"))));
        assert!(!worker.contains(t("No worker loaded")));
        assert!(!worker.contains(t("Workers disabled")));
        assert!(!worker.contains(t("Last verified load")));
        assert!(!worker.contains(t("Active jobs")));
        assert!(!worker.contains(&t("GPU startup deferred: {seconds} s").replace("{seconds}", "13")));
    }

    // Independently verified CPU remains visible; stale GPU fields cannot
    // override the explicit cleanup hold.
    snapshot["background_gpu"]["cpu_fallback"]["server_online"] = json!(true);
    snapshot["background_gpu"]["cpu_fallback"]["capacity_reserved"] = json!(true);
    snapshot["background_gpu"]["lease"] = json!(true);
    snapshot["background_gpu"]["server_online"] = json!(true);
    snapshot["background_gpu"]["preprocessing_accelerator"] = json!({
        "preferred":"cuda","qualified":true,"reason":"verified_owned_cuda_device","device":"CUDA0"
    });
    snapshot["background_gpu"]["models"] = json!([{
        "name":"configured-q4","model":"configured-q4","status":"loaded","backend":"llama.cpp-cuda"
    }]);
    let (worker, active) = background_worker_summary(settings::Locale::English, Some(&snapshot)).unwrap();
    assert_eq!(active, None);
    assert!(worker.contains("Worker cleanup unconfirmed") && worker.contains("CPU worker online"));
    assert!(!worker.contains("Last verified load"));

    snapshot["snapshot_cached"] = json!(true);
    let stale = background_worker_summary(settings::Locale::English, Some(&snapshot)).unwrap();
    assert_eq!(stale.1, None);
    assert!(stale.0.ends_with("Last reported"));

    // Explicit confirmed cleanup restores the ordinary verified state.
    snapshot["snapshot_cached"] = json!(false);
    snapshot["background_gpu"]["cleanup_unconfirmed"] = json!(false);
    let verified = background_worker_summary(settings::Locale::English, Some(&snapshot)).unwrap();
    assert_eq!(verified.1, Some(0));
    assert!(verified.0.contains("configured-q4 · CUDA0 · Last verified load"));
}

#[test]
fn overview_background_cleanup_hold_never_reports_false_idle() {
    let mut snapshot = observed();
    snapshot["overview_resident_models"] = json!({"success": true, "loaded_models": []});
    snapshot["observability"]["active_request_count"] = json!(0);
    snapshot["observability"]["active_requests"] = json!([]);
    snapshot["scheduler"]["inflight"] = json!(0);
    snapshot["scheduler"]["inflight_jobs"] = json!([]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(0);
    snapshot["scheduler"]["pending_jobs"] = json!([]);
    snapshot["background_gpu"] = background_cleanup_hold_sample()["background_gpu"].clone();
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        let t = |label| translations::text(locale, label);
        let (worker, _) = background_worker_summary(locale, Some(&snapshot)).unwrap();
        let status = format!("{}: {worker}", t("Background worker"));
        for width in [800.0, 1200.0] {
            let mut desktop = app(snapshot.clone());
            desktop.locale = locale;
            let output = frame(&mut desktop, &context(), egui::vec2(width, 1800.0), vec![], false);
            let visible = labels(&output);
            assert!(visible.contains(&status.as_str()), "missing cleanup status {visible:?}");
            assert!(visible.contains(&t("No API or scheduler work reported")));
            assert!(!visible.contains(&t("No current work reported")));
            assert!(desktop.pending.is_none());
        }
    }
}

#[test]
fn overview_shows_isolated_worker_when_main_inventory_empty_without_false_idle_badge() {
    let mut snapshot = observed();
    snapshot["overview_resident_models"] = json!({"success": true, "loaded_models": []});
    snapshot["observability"]["active_request_count"] = json!(0);
    snapshot["observability"]["active_requests"] = json!([]);
    snapshot["scheduler"]["inflight"] = json!(0);
    snapshot["scheduler"]["inflight_jobs"] = json!([]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(0);
    snapshot["scheduler"]["pending_jobs"] = json!([]);
    snapshot["background_gpu"] = json!({
        "enabled":true,"lease":true,"server_online":true,"active":1,
        "preprocessing_accelerator":{"qualified":true,"reason":"verified_owned_cuda_device","device":"CUDA0"},
        "models":[{"name":"q4","model":"q4","status":"loaded","backend":"llama.cpp-cuda"}],
        "cpu_fallback":{"enabled":true,"server_online":false,"capacity_reserved":false,"cleanup_unconfirmed":false}
    });
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        let t = |label| translations::text(locale, label);
        let status = format!("{}: q4 · CUDA0 · {} · {}: 1", t("Background worker"), t("Last verified load"), t("Active jobs"));
        let main = format!("{} · {}", t("Main loaded models"), t("None loaded"));
        for width in [800.0, 1200.0] {
            let mut desktop = app(snapshot.clone());
            desktop.locale = locale;
            let output = frame(&mut desktop, &context(), egui::vec2(width, 1800.0), vec![], false);
            let visible = labels(&output);
            assert!(visible.contains(&status.as_str()), "missing separate background evidence {visible:?}");
            assert!(visible.contains(&main.as_str()));
            assert!(!visible.contains(&t("No current work reported")));
            assert!(desktop.pending.is_none());
        }
    }
}

#[test]
fn overview_partial_main_inventory_keeps_only_confirmed_resident_rows() {
    use crate::settings::Locale;
    for locale in [Locale::English, Locale::Czech] {
        let t = |label| translations::text(locale,label);
        let mut snapshot = observed();
        snapshot["overview_resident_models"] = json!({
            "success":true,"loaded_models_available":false,"loaded_model_inventory_partial":true,
            "loaded_model_details":[{"name":"native:35b","backend":"basalt-cuda","status":"loaded"}],
            "loaded_models":["not-confirmed"]
        });
        let (loaded,_,_) = model_metric_values(locale,Some(&snapshot),None);
        assert_eq!(loaded,format!("native:35b · {}",t("Partial model inventory")));
        let mut desktop = app(snapshot.clone());
        desktop.locale=locale;
        let output=frame(&mut desktop,&context(),egui::vec2(1200.0,1800.0),vec![],false);
        let visible=labels(&output);
        assert!(visible.contains(&format!("{} · {loaded}",t("Main loaded models")).as_str()));
        assert!(!visible.contains(&t("None loaded")));
        snapshot["overview_resident_models"]["loaded_model_details"] = json!([]);
        let (loaded,_,_) = model_metric_values(locale,Some(&snapshot),None);
        assert_eq!(loaded,format!("{} · {}",t("No confirmed loaded models"),t("Partial model inventory")));
        for field in ["snapshot_stale","snapshot_cached","snapshot_warming","outcome_unknown","degraded"] {
            let mut failed=snapshot.clone();
            failed["overview_resident_models"][field]=json!(true);
            assert_eq!(model_metric_values(locale,Some(&failed),None).0,t("Not reported"));
        }
        snapshot["overview_resident_models"]["loaded_models_available"]=json!(true);
        assert_eq!(model_metric_values(locale,Some(&snapshot),None).0,t("Not reported"));
    }
}

#[test]
fn overview_distinguishes_resident_models_from_recorded_inference() {
    let mut snapshot = observed();
    snapshot["overview_resident_models"] = json!({
        "success":true,
        "loaded_models":["resident-qwen"]
    });
    snapshot["observability"]["enabled"] = json!(true);
    snapshot["observability"]["scope"] = json!("window");
    snapshot["observability"]["window_days"] = json!(7);
    snapshot["observability"]["metrics_period"] = json!("stale process period");
    snapshot["observability"]["by_model"] = json!([
        {"model":"used-llama","calls":7}
    ]);
    snapshot["observability"]["inference_events"] = json!(7);
    snapshot["observability"]["generation_cache_hit_rate"] = json!(0.428);
    assert_eq!(
        measurement_period(settings::Locale::English, Some(&snapshot["observability"])).as_deref(),
        Some("Last 7 days")
    );
    let mut desktop_app = app(snapshot);
    let output = frame(
        &mut desktop_app,
        &context(),
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let cache_labels = labels(&output);
    for label in [
        "Main loaded models · resident-qwen",
        "Models used · calls in period · used-llama · 7 · Last 7 days",
    ] {
        assert!(
            cache_labels.contains(&label),
            "Missing model distinction {label}: {cache_labels:?}"
        );
    }

    for inventory in [
        json!({"success":false,"loaded_models":[]}),
        json!({"success":true,"degraded":true,"loaded_models":[]}),
    ] {
        let mut failed_inventory = observed();
        failed_inventory["overview_resident_models"] = inventory;
        let mut failed_inventory_app = app(failed_inventory);
        let failed_inventory_output = frame(
            &mut failed_inventory_app,
            &context(),
            egui::vec2(1200.0, 1800.0),
            vec![],
            false,
        );
        let failed_inventory_labels = labels(&failed_inventory_output);
        assert!(failed_inventory_labels.contains(&"Main loaded models · Not reported"));
        assert!(failed_inventory_labels.contains(&"—"));
        assert!(!failed_inventory_labels.contains(&"None loaded"));
    }

    let mut stale_inventory = observed();
    stale_inventory["overview_resident_models"] = json!({
        "success":true,
        "snapshot_stale":true,
        "loaded_models":["resident-qwen"],
        "loaded_model_details":[{"name":"resident-qwen"}]
    });
    let mut stale_inventory_app = app(stale_inventory.clone());
    let stale_inventory_output = frame(
        &mut stale_inventory_app,
        &context(),
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let stale_inventory_labels = labels(&stale_inventory_output);
    assert!(stale_inventory_labels.contains(&"resident-qwen · Last reported"));
    assert!(!stale_inventory_labels.contains(&"None loaded"));

    let mut stale_inventory_app = app(stale_inventory);
    stale_inventory_app.locale = settings::Locale::Czech;
    let stale_inventory_output = frame(
        &mut stale_inventory_app,
        &context(),
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let stale_inventory_labels = labels(&stale_inventory_output);
    assert!(stale_inventory_labels.contains(&"resident-qwen · Poslední hlášení"));

    let mut failed_snapshot = observed();
    failed_snapshot["success"] = json!(false);
    failed_snapshot["loaded_models"] = json!([]);
    let mut failed_snapshot_app = app(failed_snapshot);
    let failed_snapshot_output = frame(
        &mut failed_snapshot_app,
        &context(),
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let failed_snapshot_labels = labels(&failed_snapshot_output);
    assert!(failed_snapshot_labels.contains(&"Main loaded models · Not reported"));
    assert!(failed_snapshot_labels.contains(&"—"));
    assert!(!failed_snapshot_labels.contains(&"None loaded"));

    let mut no_events = observed();
    no_events["observability"]["enabled"] = json!(true);
    no_events["observability"]["inference_events"] = json!(0);
    no_events["observability"]["generation_cache_hit_rate"] = json!(0.0);
    let mut no_events_app = app(no_events);
    let no_events_output = frame(
        &mut no_events_app,
        &context(),
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let no_events_labels = labels(&no_events_output);
    assert!(no_events_labels.contains(&"No recorded inference"));
    assert!(!no_events_labels.contains(&"0%"));
    let usage_ctx = context();
    open_panel(&mut no_events_app, &usage_ctx, "Usage & estimates");
    let cache = frame(&mut no_events_app, &usage_ctx, egui::vec2(800.0, 600.0), vec![], false);
    assert!(labels(&cache).contains(&"No recorded inference"));
    assert!(!labels(&cache).contains(&"0%"));

    let mut invalid_rate = observed();
    invalid_rate["observability"]["enabled"] = json!(true);
    invalid_rate["observability"]["inference_events"] = json!(3);
    invalid_rate["observability"]["generation_cache_hit_rate"] = json!(1.2);
    let mut invalid_rate_app = app(invalid_rate);
    let invalid_ctx = context();
    open_panel(&mut invalid_rate_app, &invalid_ctx, "Usage & estimates");
    let invalid_rate_output = frame(
        &mut invalid_rate_app,
        &invalid_ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let invalid_rate_labels = labels(&invalid_rate_output);
    assert!(invalid_rate_labels.contains(&"Not reported"));
    assert!(!invalid_rate_labels.contains(&"120%"));
    let ctx = context();
    open_panel(&mut desktop_app, &ctx, "Usage & estimates");
    let output = frame(&mut desktop_app, &ctx, egui::vec2(800.0, 600.0), vec![], false);
    assert!(labels(&output).contains(&"Generation cache hit rate"));
    assert!(labels(&output).contains(&"43%"));
}

#[test]
fn cached_snapshot_note_reports_age_at_retrieval_not_a_running_clock() {
    let cached = json!({"snapshot_cached":true,"status_age_ms":1250});
    assert_eq!(cached_snapshot_note(settings::Locale::English, Some(&cached)).as_deref(),
               Some("Cached data · Age at load: 1250 ms"));
    assert_eq!(cached_snapshot_note(settings::Locale::Czech, Some(&cached)).as_deref(),
               Some("Data z mezipaměti · Stáří při načtení: 1250 ms"));
    for age in [Value::Null, json!(-1), json!("0")] {
        let cached = json!({"snapshot_cached":true,"status_age_ms":age});
        assert_eq!(cached_snapshot_note(settings::Locale::English, Some(&cached)).as_deref(),
                   Some("Cached data · Age unknown"));
    }
    for snapshot in [json!({"status_age_ms":0}), json!({"snapshot_cached":true,"snapshot_warming":true})] {
        assert_eq!(cached_snapshot_note(settings::Locale::English, Some(&snapshot)), None);
    }
    assert_eq!(cached_snapshot_note(settings::Locale::English, None), None);
    assert_eq!(translations::text(settings::Locale::Czech, "No work in last report"),
               "V posledním hlášení žádná práce");
}

#[test]
fn overview_cached_and_stale_zero_counts_are_last_report_not_current_idle() {
    let mut empty = observed();
    empty["observability"]["active_request_count"] = json!(0);
    empty["observability"]["active_requests"] = json!([]);
    empty["scheduler"]["inflight"] = json!(0);
    empty["scheduler"]["inflight_jobs"] = json!([]);
    empty["scheduler"]["pending_jobs_total"] = json!(0);
    empty["scheduler"]["pending_jobs"] = json!([]);
    let mut cached = empty.clone();
    cached["snapshot_cached"] = json!(true);
    cached["status_age_ms"] = json!(1250);
    let mut stale = empty.clone();
    stale["snapshot_stale"] = json!(true);
    for (snapshot, expected_note) in [(cached, Some("Cached data · Age at load: 1250 ms")), (stale, None)] {
        let mut desktop = app(snapshot);
        let output = frame(&mut desktop, &context(), egui::vec2(1000.0, 1000.0), vec![], false);
        let text = labels(&output);
        assert!(text.contains(&"No API or scheduler work in last report"));
        assert!(!text.contains(&"No current work reported"));
        if let Some(note) = expected_note {
            assert!(text.contains(&note));
        }
    }
}

#[test]
fn overview_global_idle_requires_a_reported_background_count() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(0);
    snapshot["observability"]["active_requests"] = json!([]);
    snapshot["scheduler"]["inflight"] = json!(0);
    snapshot["scheduler"]["inflight_jobs"] = json!([]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(0);
    snapshot["scheduler"]["pending_jobs"] = json!([]);
    snapshot["background_gpu"] = json!({"active":0});
    let mut desktop = app(snapshot.clone());
    let output = frame(&mut desktop, &context(), egui::vec2(1000.0, 1000.0), vec![], false);
    assert!(labels(&output).contains(&"No current work reported"));
    snapshot["background_gpu"]["active"] = Value::Null;
    let mut desktop = app(snapshot);
    let output = frame(&mut desktop, &context(), egui::vec2(1000.0, 1000.0), vec![], false);
    assert!(labels(&output).contains(&"No API or scheduler work reported"));
    assert!(!labels(&output).contains(&"No current work reported"));
}

#[test]
fn overview_distinguishes_an_empty_queue_from_unavailable_work_data() {
    let mut empty = observed();
    empty["observability"]["active_request_count"] = json!(0);
    empty["observability"]["active_requests"] = json!([]);
    empty["scheduler"]["inflight"] = json!(0);
    empty["scheduler"]["inflight_jobs"] = json!([]);
    empty["scheduler"]["pending_jobs_total"] = json!(0);
    empty["scheduler"]["pending_jobs"] = json!([]);
    let mut empty_app = app(empty);
    let output = frame(
        &mut empty_app,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    assert!(labels(&output).contains(&"No API or scheduler work reported"));
    assert!(!labels(&output).contains(&"No current work reported"));

    let mut partial_failure = observed();
    partial_failure["dependency_status"]["scheduler"]["degraded"] = json!(true);
    partial_failure["scheduler"] = Value::Null;
    let mut partial_app = app(partial_failure.clone());
    let output = frame(
        &mut partial_app,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let partial_labels = labels(&output);
    assert!(partial_labels.contains(&"Scheduler state unavailable."));
    assert!(partial_labels.contains(&"API request"));
    assert!(!partial_labels.contains(&"Current work unavailable"));

    let mut failed = partial_failure;
    failed["success"] = json!(false);
    failed["dependency_status"]["telemetry.summary"]["degraded"] = json!(true);
    failed["observability"] = Value::Null;
    failed["telemetry"]["summary"] = Value::Null;
    let mut failed_app = app(failed);
    let output = frame(
        &mut failed_app,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let failed_labels = labels(&output);
    assert!(failed_labels.contains(&"Current work unavailable"));
    assert!(!failed_labels.contains(&"No current work reported"));
}

#[test]
fn overview_requires_both_sources_to_report_zero_before_showing_empty_work() {
    let ctx = context();

    let mut api_zero = observed();
    api_zero["observability"]["active_request_count"] = json!(0);
    api_zero["observability"]["active_requests"] = json!([]);
    api_zero["scheduler"] = Value::Null;
    let mut app_with_api_zero = app(api_zero);
    let output = frame(
        &mut app_with_api_zero,
        &ctx,
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let api_labels = labels(&output);
    assert!(api_labels.contains(&"Current work partially reported"));
    assert!(api_labels.contains(&"Scheduler state not reported."));
    assert!(!api_labels.contains(&"No current work reported"));

    let mut scheduler_zero = observed();
    scheduler_zero["observability"] = Value::Null;
    scheduler_zero["scheduler"]["inflight"] = json!(0);
    scheduler_zero["scheduler"]["inflight_jobs"] = json!([]);
    scheduler_zero["scheduler"]["pending_jobs_total"] = json!(0);
    scheduler_zero["scheduler"]["pending_jobs"] = json!([]);
    let mut app_with_scheduler_zero = app(scheduler_zero);
    let output = frame(
        &mut app_with_scheduler_zero,
        &ctx,
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let scheduler_labels = labels(&output);
    assert!(scheduler_labels.contains(&"Current work partially reported"));
    assert!(scheduler_labels.contains(&"API request state not reported."));
    assert!(!scheduler_labels.contains(&"No current work reported"));

    let mut api_active = observed();
    api_active["observability"]["active_request_count"] = json!(2);
    api_active["observability"]["active_requests"] = json!([
        {"request_id":"active-known","action":"local_ai_repo","route":"/api/reason","agent":"codex","age_ms":3200},
        {"request_id":"active-route","action":"<path>","route":"/api/reason","agent":"codex","age_ms":2100},
        {"request_id":"active-unknown","action":"future_internal_action","route":"<path>","agent":"codex","age_ms":1800}
    ]);
    api_active["scheduler"] = Value::Null;
    let mut app_with_api_active = app(api_active);
    let output = frame(
        &mut app_with_api_active,
        &ctx,
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let active_labels = labels(&output);
    assert!(active_labels.contains(&"API request"));
    assert!(active_labels.contains(&"codex · Repository tools"));
    assert!(active_labels.contains(&"codex · Reasoning request"));
    assert!(active_labels.contains(&"codex · Hub request"));
    assert!(!active_labels.contains(&"local_ai_repo"));
    assert!(!active_labels.contains(&"future_internal_action"));
    assert!(!active_labels.contains(&"/api/reason"));
    assert!(active_labels.contains(&"Scheduler state not reported."));
    assert!(!active_labels.contains(&"No current work reported"));

    let mut scheduler_active = observed();
    scheduler_active["observability"] = Value::Null;
    scheduler_active["scheduler"]["inflight"] = json!(1);
    scheduler_active["scheduler"]["inflight_jobs"] = json!([
        {"source":"Hub","model":"local-model","wait_ms":200,"service_ms":800}
    ]);
    scheduler_active["scheduler"]["pending_jobs_total"] = json!(0);
    scheduler_active["scheduler"]["pending_jobs"] = json!([]);
    let mut app_with_scheduler_active = app(scheduler_active);
    let output = frame(
        &mut app_with_scheduler_active,
        &ctx,
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let scheduler_active_labels = labels(&output);
    assert!(scheduler_active_labels.contains(&"Scheduler running"));
    assert!(scheduler_active_labels.contains(&"API request state not reported."));
    assert!(!scheduler_active_labels.contains(&"No current work reported"));

    let mut czech_api_active = observed();
    czech_api_active["observability"]["active_request_count"] = json!(2);
    czech_api_active["observability"]["active_requests"] = json!([
        {"request_id":"active-czech","action":"local_ai_repo","route":"/api/reason","agent":"codex","age_ms":3200},
        {"request_id":"active-czech-route","action":"<path>","route":"/api/reason","agent":"codex","age_ms":2100}
    ]);
    czech_api_active["scheduler"] = Value::Null;
    let mut czech_app = app(czech_api_active);
    czech_app.locale = settings::Locale::Czech;
    let output = frame(
        &mut czech_app,
        &ctx,
        egui::vec2(800.0, 1000.0),
        vec![],
        false,
    );
    let czech_labels = labels(&output);
    assert!(czech_labels.contains(&"Stav plánovače nebyl nahlášen."));
    assert!(czech_labels.contains(&"Požadavek API"));
    assert!(czech_labels.contains(&"codex · Nástroje repozitáře"));
    assert!(czech_labels.contains(&"codex · Požadavek na uvažování"));
}

#[test]
fn overview_does_not_treat_disabled_sources_as_reported_zero() {
    let mut api_disabled = observed();
    api_disabled["observability"]["enabled"] = json!(false);
    api_disabled["observability"]["active_request_count"] = json!(0);
    api_disabled["observability"]["active_requests"] = json!([]);
    api_disabled["scheduler"]["inflight"] = json!(0);
    api_disabled["scheduler"]["inflight_jobs"] = json!([]);
    api_disabled["scheduler"]["pending_jobs_total"] = json!(0);
    api_disabled["scheduler"]["pending_jobs"] = json!([]);
    let mut api_app = app(api_disabled);
    let output = frame(
        &mut api_app,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let api_labels = labels(&output);
    assert!(api_labels.contains(&"Current work partially reported"));
    assert!(api_labels.contains(&"Active requests · Not reported"), "{api_labels:?}");
    assert!(!api_labels.contains(&"No current work reported"));

    let mut scheduler_disabled = observed();
    scheduler_disabled["observability"]["active_request_count"] = json!(0);
    scheduler_disabled["observability"]["active_requests"] = json!([]);
    scheduler_disabled["scheduler"]["enabled"] = json!(false);
    scheduler_disabled["scheduler"]["inflight"] = json!(0);
    scheduler_disabled["scheduler"]["inflight_jobs"] = json!([]);
    scheduler_disabled["scheduler"]["pending_jobs_total"] = json!(0);
    scheduler_disabled["scheduler"]["pending_jobs"] = json!([]);
    let mut scheduler_app = app(scheduler_disabled);
    let output = frame(
        &mut scheduler_app,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let scheduler_labels = labels(&output);
    assert!(scheduler_labels.contains(&"Current work partially reported"));
    assert!(scheduler_labels.contains(&"Running jobs · Not reported"));
    assert!(scheduler_labels.contains(&"Queued jobs · Not reported"));
    assert!(!scheduler_labels.contains(&"No current work reported"));
}

#[test]
fn overview_keeps_source_counts_visible_when_work_rows_are_missing() {
    let mut api_count = observed();
    api_count["observability"]["active_request_count"] = json!(4);
    api_count["observability"]["active_requests"] = json!([]);
    api_count["scheduler"] = Value::Null;
    let mut app_with_api_count = app(api_count);
    let output = frame(
        &mut app_with_api_count,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let api_labels = labels(&output);
    assert!(api_labels.contains(&"Current work details unavailable"));
    assert!(api_labels
        .iter()
        .any(|label| label.contains("Active API requests: 4")));
    assert!(api_labels
        .iter()
        .any(|label| label.contains("Scheduler running: Not reported")));
    assert!(api_labels
        .iter()
        .any(|label| label.contains("Queued: Not reported")));
    assert!(api_labels
        .iter()
        .any(|label| label.contains("Work rows were not returned.")));
    assert!(!api_labels.contains(&"No current work reported"));

    let mut scheduler_counts = observed();
    scheduler_counts["observability"] = Value::Null;
    scheduler_counts["scheduler"]["inflight"] = json!(2);
    scheduler_counts["scheduler"]["inflight_jobs"] = json!([]);
    scheduler_counts["scheduler"]["pending_jobs_total"] = json!(1);
    scheduler_counts["scheduler"]["pending_jobs"] = json!([]);
    let mut app_with_scheduler_counts = app(scheduler_counts);
    let output = frame(
        &mut app_with_scheduler_counts,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let scheduler_labels = labels(&output);
    assert!(scheduler_labels
        .iter()
        .any(|label| label.contains("Active API requests: Not reported")));
    assert!(scheduler_labels
        .iter()
        .any(|label| label.contains("Scheduler running: 2")));
    assert!(scheduler_labels
        .iter()
        .any(|label| label.contains("Queued: 1")));
    assert!(!scheduler_labels.contains(&"No current work reported"));

    let mut partial_rows = observed();
    partial_rows["observability"]["active_request_count"] = Value::Null;
    partial_rows["observability"]["active_requests"] = json!([null, null]);
    partial_rows["observability"]["active_requests_has_more"] = json!(true);
    partial_rows["scheduler"] = Value::Null;
    let mut app_with_partial_rows = app(partial_rows);
    app_with_partial_rows.locale = settings::Locale::Czech;
    let output = frame(
        &mut app_with_partial_rows,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let partial_labels = labels(&output);
    assert!(partial_labels
        .iter()
        .any(|label| label.contains("Aktivní požadavky API: Alespoň 2")));
    assert!(partial_labels
        .iter()
        .any(|label| label.contains("Plánovač · běží: Bez údajů")));
    assert!(!partial_labels.contains(&"Není hlášena žádná aktuální práce"));
}

#[test]
fn overview_complete_request_list_supplies_missing_count() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = Value::Null;
    snapshot["observability"]["active_requests"] = json!([
        {"request_id":"first"}, {"request_id":"second"}
    ]);
    snapshot["observability"]["active_requests_has_more"] = json!(false);
    let source = snapshot.get("observability");
    assert_eq!(scheduler_count_value(source, "active_request_count", None, "active_requests", "active_requests_has_more"), Some(2));
    snapshot["observability"]["active_requests_has_more"] = json!(true);
    assert_eq!(scheduler_count_value(snapshot.get("observability"), "active_request_count", None, "active_requests", "active_requests_has_more"), None);
}

#[test]
fn overview_ignores_stale_work_rows_from_disabled_sources() {
    let mut snapshot = observed();
    snapshot["observability"]["enabled"] = json!(false);
    snapshot["observability"]["active_requests"] = json!([{"request_id":"stale", "action":"local_ai_repo"}]);
    snapshot["observability"]["active_request_count"] = json!(42);
    snapshot["scheduler"]["enabled"] = json!(false);
    snapshot["scheduler"]["inflight"] = json!(43);
    snapshot["scheduler"]["pending_jobs_total"] = json!(44);
    snapshot["scheduler"]["inflight_jobs"] = json!([{"source":"stale-worker"}]);
    let mut desktop = app(snapshot);
    let output = frame(&mut desktop, &context(), egui::vec2(1000.0, 1000.0), vec![], false);
    let visible = labels(&output);
    assert!(!visible.contains(&"API request"));
    assert!(!visible.contains(&"Scheduler running"));
    assert!(!visible.iter().any(|label| label.contains(": 42") || label.contains(": 43") || label.contains(": 44")));
    assert!(!visible.contains(&"No current work reported"));
}

#[test]
fn overview_does_not_claim_idle_when_zero_counts_conflict_with_rows_or_pagination() {
    for case in 0..4 {
        let mut snapshot = observed();
        snapshot["observability"]["active_request_count"] = json!(0);
        snapshot["observability"]["active_requests"] = json!([]);
        snapshot["scheduler"]["inflight"] = json!(0);
        snapshot["scheduler"]["inflight_jobs"] = json!([]);
        snapshot["scheduler"]["pending_jobs_total"] = json!(0);
        snapshot["scheduler"]["pending_jobs"] = json!([]);
        match case {
            0 => snapshot["observability"]["active_requests"] = json!([{"request_id":"active-1"}]),
            1 => snapshot["observability"]["active_requests_has_more"] = json!(true),
            2 => snapshot["scheduler"]["inflight_jobs"] = json!([{"source":"worker"}]),
            _ => snapshot["scheduler"]["pending_jobs"] = json!([{"source":"worker"}]),
        }
        let mut desktop = app(snapshot);
        let output = frame(&mut desktop, &context(), egui::vec2(1000.0, 1000.0), vec![], false);
        assert!(!labels(&output).contains(&"No current work reported"), "case {case}");
    }
}

#[test]
fn recent_request_fallback_keys_keep_distinct_roots_and_ignore_masked_ids() {
    let first = json!({"request_id":"[redacted]","created_at":1700000000,"action":"local_ai_repo","root":"C:/a/shared"});
    let second = json!({"request_id":"[redacted]","created_at":1700000000,"action":"local_ai_repo","root":"C:/b/shared"});
    let first_safe = crate::views::inspector::sanitized_record(&first);
    let second_safe = crate::views::inspector::sanitized_record(&second);
    assert_ne!(recent_request_key(&first, &first_safe, 0), recent_request_key(&second, &second_safe, 1));
    let mut without_id = first.clone();
    without_id["request_id"] = Value::Null;
    assert_eq!(recent_request_key(&first, &first_safe, 0),
        recent_request_key(&without_id, &crate::views::inspector::sanitized_record(&without_id), 1));
}

#[test]
fn overview_queued_count_uses_queued_fallback_but_preserves_explicit_zero() {
    let mut fallback = observed();
    fallback["observability"]["active_request_count"] = json!(0);
    fallback["observability"]["active_requests"] = json!([]);
    fallback["scheduler"]["inflight"] = json!(0);
    fallback["scheduler"]["inflight_jobs"] = json!([]);
    fallback["scheduler"]["pending_jobs_total"] = Value::Null;
    fallback["scheduler"]["queued"] = json!(4);
    fallback["scheduler"]["pending_jobs"] = json!([]);
    let mut fallback_app = app(fallback);
    let fallback_output = frame(&mut fallback_app, &context(), egui::vec2(1000.0, 1000.0), vec![], false);
    let fallback_labels = labels(&fallback_output);
    assert!(fallback_labels.contains(&"Queued jobs · 4"));
    assert!(fallback_labels.iter().any(|label| label.contains("Queued: 4")));
    assert!(!fallback_labels.contains(&"No current work reported"));

    let mut explicit_zero = observed();
    explicit_zero["observability"]["active_request_count"] = json!(0);
    explicit_zero["observability"]["active_requests"] = json!([]);
    explicit_zero["scheduler"]["inflight"] = json!(0);
    explicit_zero["scheduler"]["inflight_jobs"] = json!([]);
    explicit_zero["scheduler"]["pending_jobs_total"] = json!(0);
    explicit_zero["scheduler"]["queued"] = json!(4);
    explicit_zero["scheduler"]["pending_jobs"] = json!([]);
    let mut zero_app = app(explicit_zero);
    let zero_output = frame(&mut zero_app, &context(), egui::vec2(1000.0, 1000.0), vec![], false);
    let zero_labels = labels(&zero_output);
    assert!(zero_labels.contains(&"Queued jobs · 0"));
    assert!(zero_labels.contains(&"No API or scheduler work reported"));
}

#[test]
fn overview_links_missing_work_rows_to_the_matching_inventory() {
    let cases = [
        (
            {
                let mut snapshot = observed();
                snapshot["observability"]["active_request_count"] = json!(2);
                snapshot["observability"]["active_requests"] = json!([]);
                snapshot["scheduler"] = Value::Null;
                snapshot
            },
            "Open active requests",
            "Active requests",
        ),
        (
            {
                let mut snapshot = observed();
                snapshot["observability"] = Value::Null;
                snapshot["scheduler"]["inflight"] = json!(2);
                snapshot["scheduler"]["inflight_jobs"] = json!([]);
                snapshot["scheduler"]["pending_jobs_total"] = json!(0);
                snapshot["scheduler"]["pending_jobs"] = json!([]);
                snapshot
            },
            "Open running jobs",
            "Scheduler running",
        ),
        (
            {
                let mut snapshot = observed();
                snapshot["observability"] = Value::Null;
                snapshot["scheduler"]["inflight"] = json!(0);
                snapshot["scheduler"]["inflight_jobs"] = json!([]);
                snapshot["scheduler"]["pending_jobs_total"] = json!(3);
                snapshot["scheduler"]["pending_jobs"] = json!([]);
                snapshot
            },
            "Open queued jobs",
            "Scheduler queue",
        ),
    ];

    for (snapshot, button, destination) in cases {
        let mut app = app(snapshot);
        let ctx = context();
        let narrow_output = frame(&mut app, &ctx, egui::vec2(800.0, 1800.0), vec![], false);
        assert!(labels(&narrow_output).contains(&button));
        let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
        assert!(labels(&output).contains(&button));
        click(&mut app, &ctx, button, 0);
        assert_eq!(app.current(), destination);
    }
}

#[test]
fn overview_footer_counts_api_and_scheduler_records_without_claiming_unique_work() {
    let mut snapshot = observed();
    snapshot["observability"]["active_request_count"] = json!(1);
    snapshot["observability"]["active_requests"] = json!([
        {"request_id":"shared-trace","action":"local_ai_repo","agent":"codex","age_ms":3200}
    ]);
    snapshot["scheduler"]["inflight"] = json!(1);
    snapshot["scheduler"]["inflight_jobs"] = json!([
        {"job_id":"scheduler-job","trace_id":"shared-trace","state":"running","source":"codex","model":"qwen-local"}
    ]);
    snapshot["scheduler"]["pending_jobs_total"] = json!(0);
    snapshot["scheduler"]["pending_jobs"] = json!([]);
    let mut app = app(snapshot);
    let output = frame(
        &mut app,
        &context(),
        egui::vec2(1000.0, 1000.0),
        vec![],
        false,
    );
    let visible = labels(&output);
    assert!(visible.contains(&"2 reported records"));
    assert!(!visible.iter().any(|label| label.contains("unique work")));
    assert!(!visible
        .iter()
        .any(|label| label.contains("2 current work items")));
}

#[test]
fn recent_request_roots_use_basename_and_remain_available_in_expanded_details() {
    let mut snapshot = observed();
    snapshot["observability"]["recent_http"] = json!([
        {"id":1,"root":"C:\\Users\\FixtureUser\\repo","action":"local_ai_repo"},
        {"id":2,"root":"/worktrees/repo/","action":"local_ai_repo"},
        {"id":3,"root":"","action":"local_ai_repo"},
        {"id":4,"action":"local_ai_repo"}
    ]);
    let mut app = app(snapshot);
    let ctx = context();
    open_panel(&mut app, &ctx, "Requests");
    let size = egui::vec2(1200.0, 1800.0);
    let output = frame(&mut app, &ctx, size, vec![], false);
    let visible = labels(&output);
    assert!(visible.iter().filter(|label| **label == "repo").count() >= 2);
    assert!(visible.contains(&"Project not recorded"));
    assert!(!visible.contains(&"C:\\Users\\FixtureUser\\repo"));
    assert!(!visible.contains(&"/worktrees/repo/"));

    let output = frame(&mut app, &ctx, size, vec![], false);
    let bounds = output
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .into_iter()
        .filter(|(_, node)| {
            node.label() == Some("Technical details") || node.value() == Some("Technical details")
        })
        .filter_map(|(_, node)| node.bounds())
        .collect::<Vec<_>>();
    let mut bounds = bounds;
    bounds.sort_by(|a, b| a.y0.total_cmp(&b.y0));
    let bounds = bounds[1];
    let pos = egui::pos2(
        bounds.x0 as f32 + 8.0,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = frame(
            &mut app,
            &ctx,
            size,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            false,
        );
    }
    let expanded = frame(&mut app, &ctx, size, vec![], false);
    let expanded_labels = labels(&expanded);
    assert!(
        expanded_labels.contains(&"Project root: /worktrees/repo/"),
        "{expanded_labels:?}"
    );
}

#[test]
fn recent_requests_without_roots_align_the_row_at_535pt_and_keep_missing_root_in_details() {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs();
    let observability = json!({
        "enabled":true,
        "recent_http":[{
            "request_id":"request-535",
            "debug_trace_id":"53535353535353535353535353535353",
            "action":"local_ai_repo",
            "created_at":now,
            "success":true,
            "status_code":200
        }]
    });
    let ctx = context();
    let size = egui::vec2(535.0, 420.0);
    let render = |events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                events,
                ..Default::default()
            },
            |ui| {
                recent_requests(
                    ui,
                    settings::Locale::English,
                    Some(&observability),
                    false,
                    true,
                    None,
                    None,
                    None,
                );
            },
        )
    };
    let _ = render(vec![]);
    let output = render(vec![]);
    let nodes = output.platform_output.accesskit_update.as_ref().unwrap().nodes.iter();
    let bounds = |label: &str| {
        output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing recent request control {label}"))
    };
    let trace = bounds("Find request trace · 53535353535353535353535353535353");
    let nearest = |label: &str| {
        output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
            .filter_map(|(_, node)| node.bounds())
            .min_by(|left, right| {
                let center = |rect: egui::accesskit::Rect| (rect.y0 + rect.y1) / 2.0;
                (center(*left) - (trace.y0 + trace.y1) / 2.0)
                    .abs()
                    .total_cmp(&(center(*right) - (trace.y0 + trace.y1) / 2.0).abs())
            })
            .unwrap_or_else(|| panic!("Missing recent request control {label}"))
    };
    let identity = nearest("Repository tools");
    let status = nearest("Succeeded · HTTP 200");
    let trace_center = (trace.y0 + trace.y1) / 2.0;
    let age = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| {
            let label = node.label().or_else(|| node.value())?;
            (label == "Just now" || label.ends_with(" ago") || label.starts_with("In "))
                .then(|| node.bounds())
                .flatten()
        })
        .min_by(|left, right| {
            let center = |rect: egui::accesskit::Rect| (rect.y0 + rect.y1) / 2.0;
            (center(*left) - trace_center)
                .abs()
                .total_cmp(&(center(*right) - trace_center).abs())
        })
        .unwrap_or_else(|| panic!("Missing recent request age"));
    let details = bounds("Technical details");
    let identity_center_y = (identity.y0 + identity.y1) / 2.0;
    for (name, rect) in [("status", status), ("age", age), ("trace", trace), ("details", details)] {
        assert!(
            ((rect.y0 + rect.y1) / 2.0 - identity_center_y).abs() <= 1.0,
            "{name} drifted from request title at 535pt: title={identity:?}, {name}={rect:?}"
        );
        assert!(rect.x0 >= 0.0 && rect.x1 <= size.x as f64, "{name} exceeds 535pt: {rect:?}");
    }
    assert!(!nodes.into_iter().any(|(_, node)| {
        node.label().or_else(|| node.value()) == Some("Project not recorded")
    }), "the empty project column should be hidden when every recent root is absent");

    let pos = egui::pos2(
        ((details.x0 + details.x1) / 2.0) as f32,
        ((details.y0 + details.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = render(vec![
            egui::Event::PointerMoved(pos),
            egui::Event::PointerButton {
                pos,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            },
        ]);
    }
    let expanded = render(vec![]);
    assert!(labels(&expanded).contains(&"Project root: Project not recorded"));
}

#[test]
fn recent_request_trace_links_require_a_server_trace_id() {
    assert_eq!(recent_debug_trace_id(&json!({"request_id":"0123456789abcdef0123456789abcdef"})), None);
    for id in ["", "../invalid", "0123456789abcdef0123456789abcdeg", "0123456789abcdef"] {
        assert_eq!(recent_debug_trace_id(&json!({"debug_trace_id":id})), None);
    }
    let id = "0123456789abcdef0123456789abcdef";
    assert_eq!(recent_debug_trace_id(&json!({"debug_trace_id":id})), Some(id));
}

#[test]
fn recent_request_trace_controls_require_exact_unmasked_ids() {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs();
    let observability = json!({
        "enabled":true,
        "recent_http":[
            {"request_id":"req-exact-123", "request_id_exact":true, "debug_trace_id":"0123456789abcdef0123456789abcdef", "action":"local_ai_repo", "created_at":now, "success":true, "status_code":200},
            {"request_id":"req-inexact-456", "request_id_exact":false, "debug_trace_id":"../invalid", "action":"local_ai_repo", "created_at":now - 60, "success":true, "status_code":200},
            {"request_id":"<redacted>", "action":"local_ai_repo", "created_at":now - 120, "success":true, "status_code":200}
        ]
    });
    let ctx = context();
    let size = egui::vec2(535.0, 620.0);
    let render = |events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                events,
                ..Default::default()
            },
            |ui| {
                recent_requests(
                    ui,
                    settings::Locale::English,
                    Some(&observability),
                    false,
                    true,
                    None,
                    None,
                    None,
                );
            },
        )
    };
    let _ = render(vec![]);
    let output = render(vec![]);
    let nodes = &output.platform_output.accesskit_update.as_ref().unwrap().nodes;
    let trace_buttons = nodes
        .iter()
        .filter_map(|(_, node)| node.label())
        .filter(|label| label.starts_with("Find request trace · "))
        .collect::<Vec<_>>();
    assert_eq!(trace_buttons, ["Find request trace · 0123456789abcdef0123456789abcdef"]);
    let details_count = nodes
        .iter()
        .filter(|(_, node)| node.label().or_else(|| node.value()) == Some("Technical details"))
        .count();
    assert_eq!(details_count, 3, "Details stay available for every row");

    let without_exact_ids = json!({
        "enabled":true,
        "recent_http":[
            {"request_id":"req-inexact-456", "request_id_exact":false, "action":"local_ai_repo", "created_at":now, "success":true, "status_code":200},
            {"request_id":"<redacted>", "action":"local_ai_repo", "created_at":now - 60, "success":true, "status_code":200}
        ]
    });
    let narrow = egui::vec2(440.0, 420.0);
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, narrow)),
            ..Default::default()
        },
        |ui| {
            recent_requests(
                ui,
                settings::Locale::English,
                Some(&without_exact_ids),
                false,
                true,
                None,
                None,
                None,
            );
        },
    );
    let nodes = &output.platform_output.accesskit_update.as_ref().unwrap().nodes;
    let identity = nodes
        .iter()
        .filter(|(_, node)| node.label().or_else(|| node.value()) == Some("Repository tools"))
        .find_map(|(_, node)| node.bounds())
        .expect("visible known action label");
    let identity_center = (identity.y0 + identity.y1) / 2.0;
    let status = nodes
        .iter()
        .filter(|(_, node)| node.label().or_else(|| node.value()) == Some("Succeeded · HTTP 200"))
        .filter_map(|(_, node)| node.bounds())
        .min_by(|left, right| {
            let center = |rect: egui::accesskit::Rect| (rect.y0 + rect.y1) / 2.0;
            (center(*left) - identity_center)
                .abs()
                .total_cmp(&(center(*right) - identity_center).abs())
        })
        .expect("row status");
    assert!(
        ((status.y0 + status.y1) / 2.0 - identity_center).abs() <= 1.0,
        "rows without exact trace targets reclaim action width for a single-line layout"
    );
    assert!(!nodes.iter().any(|(_, node)| {
        node.label().is_some_and(|label| label.starts_with("Find request trace · "))
    }));
}

#[test]
fn recent_request_label_handles_both_separators_and_roots() {
    assert_eq!(project_request_label("C:\\Users\\FixtureUser\\repo\\"), "repo");
    assert_eq!(project_request_label("/worktrees/repo/"), "repo");
    assert_eq!(project_request_label("/"), "/");
    assert_eq!(project_request_label(""), "");
    assert_eq!(
        translations::text(settings::Locale::English, "Project root"),
        "Project root"
    );
    assert_eq!(
        translations::text(settings::Locale::Czech, "Project root"),
        "Kořenová složka projektu"
    );
}

#[test]
fn recent_request_row_keys_follow_request_identity_and_disambiguate_duplicates() {
    let record = json!({"request_id":"exact-request-1","created_at":1700000000,"action":"local_ai_repo"});
    let safe = crate::views::inspector::sanitized_record(&record);
    assert_eq!(recent_request_key(&record, &safe, 0), recent_request_key(&record, &safe, 8));
    let mut seen = std::collections::HashMap::new();
    let first = unique_recent_request_key(&recent_request_key(&record, &safe, 0), &mut seen);
    let duplicate = unique_recent_request_key(&recent_request_key(&record, &safe, 1), &mut seen);
    assert_ne!(first, duplicate);

    let missing = json!({"created_at":1700000001,"action":"local_ai_repo","root":"C:/repo"});
    let safe_missing = crate::views::inspector::sanitized_record(&missing);
    assert_eq!(recent_request_key(&missing, &safe_missing, 1), recent_request_key(&missing, &safe_missing, 9));
}

fn app(snapshot: Value) -> Desktop {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.install.root = "/nonexistent-home-ui-test-installation".into();
    app.install.python = "/nonexistent-home-ui-test-python".into();
    app.repo.clear();
    app.service = Some(true);
    (app.page, app.view) = view_destination("Overview").unwrap();
    app.snapshot_view = "Overview".into();
    app.snapshot = Some(snapshot);
    app
}

fn context() -> egui::Context {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    ctx
}

fn frame(
    app: &mut Desktop,
    ctx: &egui::Context,
    size: egui::Vec2,
    events: Vec<egui::Event>,
    window: bool,
) -> egui::FullOutput {
    crate::run_ui_frame(
        ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
            events,
            ..Default::default()
        },
        |ui| {
            if window {
                app.render_ui(ui);
            } else {
                app.home(ui, ctx);
            }
        },
    )
}

fn labels(output: &egui::FullOutput) -> Vec<&str> {
    output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect()
}

fn rendered_label_count(output: &egui::FullOutput, text: &str) -> usize {
    output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter(|(_, node)| {
            node.role() == egui::accesskit::Role::Label
                && node.label().or_else(|| node.value()) == Some(text)
        })
        .count()
}

fn request_row_has_accessible_label(
    output: &egui::FullOutput,
    request_id: &str,
    expected_label: &str,
) -> bool {
    let Some(update) = output.platform_output.accesskit_update.as_ref() else {
        return false;
    };
    let trace_bounds = update
        .nodes
        .iter()
        .find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node
                    .label()
                    .or_else(|| node.value())
                    .is_some_and(|label| label.contains(request_id))
        })
        .and_then(|(_, node)| node.bounds());
    let Some(trace_bounds) = trace_bounds else {
        return false;
    };
    update.nodes.iter().any(|(_, node)| {
        node.role() == egui::accesskit::Role::Label
            && node.label().or_else(|| node.value()) == Some(expected_label)
            && node.bounds().is_some_and(|bounds| {
                bounds.y0 < trace_bounds.y1 && bounds.y1 > trace_bounds.y0
            })
    })
}

fn click(app: &mut Desktop, ctx: &egui::Context, label: &str, index: usize) {
    click_role(app, ctx, label, index, egui::accesskit::Role::Button);
}

fn open_panel(app: &mut Desktop, ctx: &egui::Context, label: &'static str) {
    let localized = translations::text(app.locale, label);
    let before = app.operations.len();
    click(app, ctx, localized, 0);
    assert_eq!(app.operations.len(), before, "Changing overview panels must not schedule reads");
}

fn click_in_row(app: &mut Desktop, ctx: &egui::Context, row_label: &str, action: &str) {
    let size = egui::vec2(1200.0, 1800.0);
    let _ = frame(app, ctx, size, vec![], false);
    let output = frame(app, ctx, size, vec![], false);
    let update = output.platform_output.accesskit_update.unwrap();
    let row_center_y = update
        .nodes
        .iter()
        .find(|(_, node)| node.label().or_else(|| node.value()) == Some(row_label))
        .and_then(|(_, node)| node.bounds())
        .map(|bounds| (bounds.y0 + bounds.y1) * 0.5)
        .unwrap_or_else(|| panic!("Missing current-work row {row_label}"));
    let bounds = update
        .nodes
        .iter()
        .find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some(action)
                && node
                    .bounds()
                    .is_some_and(|bounds| bounds.y0 <= row_center_y && row_center_y <= bounds.y1)
        })
        .and_then(|(_, node)| node.bounds())
        .unwrap_or_else(|| panic!("Missing {action} action for current-work row {row_label}"));
    let pos = egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32, row_center_y as f32);
    for pressed in [true, false] {
        let _ = frame(
            app,
            ctx,
            size,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            false,
        );
    }
}

fn click_role(
    app: &mut Desktop,
    ctx: &egui::Context,
    label: &str,
    index: usize,
    role: egui::accesskit::Role,
) {
    click_role_at_size(app, ctx, label, index, role, egui::vec2(1200.0, 1800.0));
}

fn click_role_at_size(
    app: &mut Desktop,
    ctx: &egui::Context,
    label: &str,
    index: usize,
    role: egui::accesskit::Role,
    size: egui::Vec2,
) {
    let _ = frame(app, ctx, size, vec![], false);
    let output = frame(app, ctx, size, vec![], false);
    let bounds = output
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .into_iter()
        .filter(|(_, node)| node.role() == role && node.label() == Some(label))
        .nth(index)
        .and_then(|(_, node)| node.bounds())
        .unwrap_or_else(|| panic!("Missing {label} #{index}"));
    let pos = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = frame(
            app,
            ctx,
            size,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            false,
        );
    }
}

#[test]
fn global_counts_require_observed_sources_and_unique_registered_roots() {
    let snapshot = observed();
    let prep = component(Some(&snapshot), "preprocessing", "preprocessing.status");
    assert_eq!(project_inventory(prep).total, Some(3));
    assert_eq!(
        super::super::metric(
            Some(&snapshot),
            "scheduler",
            "scheduler",
            "pending_jobs_total"
        ),
        "0"
    );
    assert_eq!(
        super::super::metric(None, "scheduler", "scheduler", "pending_jobs_total"),
        "—"
    );
    for patch in [
        json!({"success":false, "projects":[]}),
        json!({"success":true}),
        json!({"success":true, "projects":[{"project":"No root"}]}),
        json!({"success":true, "projects":[{"root":"/same"},{"root":"/same"}]}),
    ] {
        let mut value = observed();
        value["preprocessing"] = patch;
        assert_eq!(
            project_inventory(component(
                Some(&value),
                "preprocessing",
                "preprocessing.status"
            ))
            .total,
            None
        );
    }
    let mut empty = observed();
    empty["preprocessing"] = json!({"success":true,"enabled":false,"projects":[]});
    assert_eq!(
        project_inventory(component(
            Some(&empty),
            "preprocessing",
            "preprocessing.status"
        ))
        .total,
        Some(0),
        "A successful registration inventory remains known when indexing is disabled"
    );
    let mut degraded = observed();
    degraded["success"] = json!(false);
    degraded["degraded"] = json!(true);
    degraded["dependency_status"]["preprocessing.status"]["degraded"] = json!(true);
    degraded["preprocessing"]["projects"] = json!([]);
    assert_eq!(
        project_inventory(component(
            Some(&degraded),
            "preprocessing",
            "preprocessing.status"
        ))
        .total,
        None
    );
    assert_eq!(
        super::super::metric(Some(&degraded), "scheduler", "scheduler", "inflight"),
        "2",
        "An unrelated failed dependency must not discard separately verified scheduler observations"
    );
}

#[test]
fn global_home_distinguishes_project_groups_roots_and_worktrees_with_partial_metadata() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"C:/repo", "project":"Atlas", "git_common_dir":"C:/repo/.git", "is_worktree":false},
        {"root":"C:/repo/.worktrees/feature-a", "project":"Atlas", "canonical_root":"C:/repo/.git", "is_worktree":true},
        {"root":"C:/repo/.worktrees/feature-b", "project":"Atlas", "canonical_root":"C:/repo/.git", "is_worktree":true}
    ]);
    let inventory = project_inventory(Some(&snapshot["preprocessing"]));
    assert_eq!(inventory.project_groups, Some(1));
    assert_eq!(inventory.total, Some(3));
    assert_eq!(inventory.worktrees, Some(2));
    let mut desktop = app(snapshot.clone());
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Projects");
    let output = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let visible = labels(&output);
    assert!(visible.contains(&"Project groups"), "{visible:?}");
    assert!(visible.contains(&"1"), "{visible:?}");
    assert!(
        visible.contains(&"Registered roots: 3 · Worktrees: 2"),
        "{visible:?}"
    );

    snapshot["preprocessing"]["projects"][2]
        .as_object_mut()
        .unwrap()
        .remove("canonical_root");
    snapshot["preprocessing"]["projects"][1]
        .as_object_mut()
        .unwrap()
        .remove("is_worktree");
    let inventory = project_inventory(Some(&snapshot["preprocessing"]));
    assert_eq!(inventory.project_groups, None);
    assert_eq!(inventory.total, Some(3));
    assert_eq!(inventory.worktrees, None);
    let mut desktop = app(snapshot);
    let output = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let visible = labels(&output);
    assert!(
        visible.contains(&"—"),
        "unknown project identity must not produce an exact group count: {visible:?}"
    );
    assert!(
        visible.contains(&"Registered roots: 3 · Worktrees: —"),
        "unknown worktree metadata must remain unknown: {visible:?}"
    );
    assert!(visible.contains(&"Partial inventory · Some records are incomplete or duplicated; affected totals are shown as —."), "{visible:?}");
}

#[test]
fn aggregate_home_project_totals_use_number_neutral_czech_labels() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"C:/repo", "git_common_dir":"C:/repo/.git", "is_worktree":false},
        {"root":"C:/repo/.worktrees/feature", "canonical_root":"C:/repo/.git", "is_worktree":true}
    ]);
    let mut desktop = app(snapshot);
    desktop.locale = crate::settings::Locale::Czech;
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Projects");
    let output = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let visible = labels(&output);
    assert!(visible.contains(&"Registrované kořenové složky: 2 · Pracovní stromy: 1"));
    assert!(visible.contains(&"Projekty"));
    assert!(!visible.contains(&"Current work"));
}

#[test]
fn aggregate_home_shows_one_project_summary_when_the_registry_is_loaded() {
    let snapshot = observed();
    let mut desktop = app(snapshot.clone());
    let projects = view_destination("Projects").unwrap();
    let overview = view_destination("Overview").unwrap();
    assert!(desktop.navigate(projects.0, projects.1));
    desktop.snapshot_view = "Projects".into();
    desktop.snapshot = Some(json!({
        "success": true,
        "projects": snapshot["preprocessing"]["projects"],
    }));
    desktop.inventory_loaded_at = Some(Instant::now());
    assert!(desktop.navigate(overview.0, overview.1));
    desktop.snapshot_view = "Overview".into();
    desktop.snapshot = Some(snapshot);

    let ctx = context();

    open_panel(&mut desktop, &ctx, "Projects");
    let output = frame(&mut desktop, &ctx, egui::vec2(800.0, 620.0), vec![], false);
    let visible = labels(&output);
    assert_eq!(
        rendered_label_count(&output, "Project groups"),
        1,
        "project heading should appear exactly once: {visible:?}"
    );
    assert!(visible.contains(&"—"), "unknown group identities stay unknown: {visible:?}");
    assert!(visible.contains(&"Registered roots: 3 · Worktrees: —"), "counts retain their scope: {visible:?}");
    assert_eq!(
        visible
            .iter()
            .filter(|label| **label == "Browse projects")
            .count(),
        1,
        "{visible:?}"
    );
    assert!(visible.iter().any(|label| label.starts_with("Registered roots:")));
    assert!(!visible.iter().any(|label| label.starts_with("Active requests ·")), "{visible:?}");
    open_panel(&mut desktop, &ctx, "Right now");
    let live = frame(&mut desktop, &ctx, egui::vec2(800.0, 620.0), vec![], false);
    assert!(labels(&live).iter().any(|label| label.starts_with("Active requests ·")));
}

#[test]
fn aggregate_home_browse_projects_opens_the_project_inventory() {
    let mut desktop = app(observed());
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Projects");
    click(&mut desktop, &ctx, "Browse projects", 0);
    assert_eq!(desktop.current(), "Projects");
}

#[test]
fn aggregate_home_groups_only_matching_explicit_canonical_roots() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"C:/repo", "project":"Atlas", "git_common_dir":"C:/repo/.git", "status":"ready"},
        {"root":"C:/repo/.worktrees/feature", "project":"Atlas", "canonical_root":"C:/repo/.git", "is_worktree":true, "status":"running"},
        {"root":"C:/other-a", "project":"Atlas", "status":"ready"},
        {"root":"C:/other-b", "project":"Atlas", "status":"ready"}
    ]);
    let inventory = project_inventory(Some(&snapshot["preprocessing"]));

    assert_eq!(inventory.total, Some(4), "count each registered root");
    assert_eq!(inventory.groups.len(), 3);
    let grouped_roots = inventory
        .groups
        .iter()
        .find(|group| group.projects.len() == 2)
        .unwrap()
        .projects
        .iter()
        .map(|project| project["root"].as_str().unwrap())
        .collect::<std::collections::HashSet<_>>();
    assert!(grouped_roots.contains("C:/repo"));
    assert!(grouped_roots.contains("C:/repo/.worktrees/feature"));
}

#[test]
fn overview_project_totals_exclude_an_unregistered_rag_only_index() {
    let mut projects: Vec<Value> = (0..24)
        .map(|index| {
            json!({
                "root": format!("/projects/{index}"),
                "git_common_dir": format!("/projects/{index}/.git"),
                "is_worktree": false
            })
        })
        .collect();
    projects.push(json!({
        "registration_status":"unregistered",
        "files":869,
        "blocks":3236
    }));
    let snapshot = json!({"projects": projects});

    let inventory = project_inventory(Some(&snapshot));

    assert_eq!(inventory.total, Some(24));
    assert_eq!(inventory.project_groups, Some(24));
    assert_eq!(inventory.groups.len(), 24);
}

#[test]
fn aggregate_home_keeps_same_named_roots_without_identity_separate() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"C:/one", "project":"Atlas"},
        {"root":"C:/two", "project":"Atlas"}
    ]);
    let inventory = project_inventory(Some(&snapshot["preprocessing"]));

    assert_eq!(inventory.groups.len(), 2);
    assert!(inventory
        .groups
        .iter()
        .all(|group| group.projects.len() == 1));
}

#[test]
fn aggregate_home_grouped_roots_keep_accessible_exact_open_actions() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"/projects/atlas", "project":"Atlas", "git_common_dir":"/projects/atlas/.git", "status":"paused"},
        {"root":"/worktrees/atlas-feature", "project":"Atlas", "git_common_dir":"/projects/atlas/.git", "is_worktree":true, "status":"paused"}
    ]);
    let mut app = app(snapshot);
    app.locale = crate::settings::Locale::Czech;
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");

    click_role(
        &mut app,
        &ctx,
        "Atlas · Registrované kořenové složky: 2",
        0,
        egui::accesskit::Role::DisclosureTriangle,
    );
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let tree = output.platform_output.accesskit_update.as_ref().unwrap();
    for width in [535.0, 800.0, 1063.0, 1200.0] {
        let output = frame(&mut app, &ctx, egui::vec2(width, 1800.0), vec![], false);
        let nodes = &output.platform_output.accesskit_update.as_ref().unwrap().nodes;
        let status = "Indexování pozastaveno";
        let worktree = "Pracovní strom";
        let worktree_bounds = nodes.iter()
            .find(|(_, n)| n.value().or_else(|| n.label()) == Some(worktree))
            .and_then(|(_, n)| n.bounds()).expect("accessible worktree label");
        let action = nodes.iter()
            .find(|(_, n)| n.role() == egui::accesskit::Role::Button && n.label() == Some("Otevřít projekt · /worktrees/atlas-feature"))
            .and_then(|(_, n)| n.bounds()).expect("full project path remains accessible");
        let status_bounds = nodes.iter()
            .filter(|(_, n)| n.value().or_else(|| n.label()) == Some(status))
            .filter_map(|(_, n)| n.bounds())
            .min_by(|left, right| {
                (left.y0 - action.y0).abs().total_cmp(&(right.y0 - action.y0).abs())
            })
            .expect("expanded project status");
        assert!(status_bounds.height() < 55.0, "{width}: {status} {status_bounds:?}");
        assert!(worktree_bounds.height() < 55.0, "truncated worktree stays on one row at {width}: {worktree_bounds:?}");
        let center_y = |bounds: egui::accesskit::Rect| (bounds.y0 + bounds.y1) / 2.0;
        assert!((center_y(status_bounds) - center_y(worktree_bounds)).abs() < 5.0, "worktree status stays on one row at {width}: {status_bounds:?} {worktree_bounds:?}");
        let viewport_right = f64::from(width) * output.pixels_per_point as f64;
        assert!(action.x0 >= 0.0 && action.x1 <= viewport_right, "project action stays inside {width}: {action:?}");
        assert!(!labels(&output).iter().any(|text| text.contains("Indexování pozastaveno: 1")));
    }
    for root in ["/projects/atlas", "/worktrees/atlas-feature"] {
        let label = format!("{} · {root}", translations::text(app.locale, "Open project"));
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label.as_str())
            }),
            "Missing accessible action for {root}"
        );
    }

    click(&mut app, &ctx, "Otevřít projekt · /worktrees/atlas-feature", 0);
    assert_eq!(app.repo, "/worktrees/atlas-feature");
}

#[test]
fn aggregate_home_shows_loading_only_during_initial_or_warming_load() {
    let warming = json!({
        "success":true,
        "degraded":true,
        "snapshot_warming":true,
        "error":"status snapshot is warming",
        "dependency_status":{"snapshot":{"status":"warming"}}
    });
    let unreported = json!({"success":true});
    let degraded = json!({"success":false,"degraded":true});
    let failed_warming = json!({"success":false,"degraded":true,"snapshot_warming":true});
    assert!(project_inventory_loading(None, true));
    assert!(!project_inventory_loading(None, false));
    assert!(project_inventory_loading(Some(&warming), true));
    assert!(!project_inventory_loading(Some(&warming), false));
    assert!(project_inventory_loading(Some(&unreported), true));
    assert!(!project_inventory_loading(Some(&degraded), true));
    assert!(!project_inventory_loading(Some(&failed_warming), true));
    assert!(!project_inventory_retains_last_good(Some(&failed_warming), true, true));

    let render_card = |loading| {
        let ctx = context();
        let inventory = ProjectInventory {
            total: None,
            project_groups: None,
            worktrees: None,
            groups: vec![],
        };
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 500.0),
                )),
                ..Default::default()
            },
            |ui| {
                project_cards(
                    ui,
                    settings::Locale::English,
                    &inventory,
                    egui::Id::unique("inventory-loading-test"),
                    false,
                    loading,
                    true,
                    false,
                    false,
                );
            },
        )
    };
    let loading_output = render_card(true);
    let loading_labels = labels(&loading_output);
    assert!(loading_labels.contains(&"Loading registered project roots…"));
    assert!(!loading_labels.contains(&"Project inventory not reported"));
    let unknown_output = render_card(false);
    let unknown_labels = labels(&unknown_output);
    assert!(unknown_labels.contains(&"Project inventory not reported"));
    assert!(!unknown_labels.contains(&"Loading registered project roots…"));
}

#[test]
fn overview_keeps_last_complete_project_inventory_visible_without_false_loading() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"/projects/alpha", "project":"Alpha", "status":"ready", "is_worktree":false},
        {"root":"/projects/beta", "project":"Beta", "status":"ready", "is_worktree":false}
    ]);
    let mut desktop = app(snapshot);
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Projects");

    let complete = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let complete_labels = labels(&complete);
    assert!(complete_labels.contains(&"Registered roots: 2 · Worktrees: 0"));
    assert!(complete_labels.iter().any(|label| label.contains("/projects/alpha")));
    assert!(complete_labels.iter().any(|label| label.contains("/projects/beta")));

    // A warming snapshot can temporarily omit the inventory while the Hub
    // refreshes its project index. Keep the last complete rows visible.
    desktop.snapshot = Some(json!({
        "success":true,
        "degraded":true,
        "hub_online":true,
        "snapshot_warming":true,
        "error":"status snapshot is warming",
        "dependency_status":{"snapshot":{"status":"warming"}}
    }));
    let warming = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let warming_labels = labels(&warming);
    assert!(warming_labels.contains(&"Registered roots: 2 · Worktrees: 0"));
    assert!(!warming_labels.contains(&"Refreshing project inventory…"));
    assert!(warming_labels.iter().any(|label| label.contains("/projects/alpha")));
    assert!(warming_labels.iter().any(|label| label.contains("/projects/beta")));
    assert!(!warming_labels.contains(&"Loading registered project roots…"));

    // A healthy but partial response may reuse cached rows only while the
    // exact Overview read remains pending.
    let request_id = 90_001;
    let (pending_sender, receiver) = std::sync::mpsc::channel();
    desktop.latest_view_read = Some((desktop.scope_id, desktop.view_id, request_id));
    desktop.operations.push(crate::RunningOperation {
        request_id,
        scope_id: desktop.scope_id,
        key: "read:overview".into(),
        conflict_scope: "read:overview".into(),
        label: "Refresh overview".into(),
        mutating: false,
        lifecycle_restart: false,
        receiver,
    });
    desktop.snapshot = Some(json!({
        "success":true,
        "hub_online":true,
        "preprocessing":{"success":true}
    }));
    let pending = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let pending_labels = labels(&pending);
    assert!(pending_labels.contains(&"Registered roots: 2 · Worktrees: 0"));
    assert!(!pending_labels.contains(&"Refreshing project inventory…"));
    assert!(pending_labels.iter().any(|label| label.contains("/projects/alpha")));
    assert!(pending_labels.iter().any(|label| label.contains("/projects/beta")));
    drop(pending_sender);

    // Once the read completes with an error, the old inventory is no longer
    // presented as current or silently retained as a successful response.
    desktop.operations.clear();
    desktop.snapshot = Some(json!({
        "success":false,
        "degraded":true,
        "hub_online":true,
        "preprocessing":{"success":false}
    }));
    let failed = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let failed_labels = labels(&failed);
    assert!(failed_labels.contains(&"Project inventory not reported"));
    assert!(!failed_labels.contains(&"Registered roots: 2 · Worktrees: 0"));
    assert!(!failed_labels.iter().any(|label| label.contains("/projects/alpha")));
    assert!(!failed_labels.iter().any(|label| label.contains("/projects/beta")));
}

#[test]
fn warming_snapshot_without_cached_inventory_waits_without_reporting_empty_or_failure() {
    let mut desktop = app(json!({
        "success":true,
        "degraded":true,
        "hub_online":true,
        "snapshot_warming":true,
        "error":"status snapshot is warming",
        "dependency_status":{"snapshot":{"status":"warming"}}
    }));
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Projects");
    let output = frame(&mut desktop, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let visible = labels(&output);
    assert!(!visible.contains(&"Loading registered project roots…"), "no active inventory read: {visible:?}");
    assert!(visible.contains(&"Overview still loading. Refresh to retry."), "{visible:?}");
    assert!(!visible.contains(&"No registered projects yet"), "{visible:?}");
    assert!(!visible.contains(&"Project inventory not reported"), "{visible:?}");
}

#[test]
fn overview_refresh_and_warming_keep_project_content_geometry_stable_at_compact_width() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"/projects/alpha", "project":"Alpha", "status":"ready", "is_worktree":false},
        {"root":"/projects/beta", "project":"Beta", "status":"ready", "is_worktree":false}
    ]);
    let ready_snapshot = snapshot.clone();
    let mut desktop = app(snapshot);
    desktop.locale = settings::Locale::Czech;
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Projects");
    let size = egui::vec2(535.0, 900.0);
    let alpha_row_y = |output: &egui::FullOutput| {
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        let label = format!(
            "{} · /projects/alpha",
            translations::text(settings::Locale::Czech, "Open project")
        );
        update
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label.as_str()))
            .and_then(|(_, node)| node.bounds())
            .map(|bounds| bounds.y0)
            .unwrap_or_else(|| panic!("Missing first project row {label:?}"))
    };
    let ready = frame(&mut desktop, &ctx, size, vec![], false);
    let ready_y = alpha_row_y(&ready);
    let visible = labels(&ready);
    let root_summary = format!(
        "{} · {}",
        translations::text(settings::Locale::Czech, "Registered roots: {}")
            .replace("{}", "2"),
        translations::text(settings::Locale::Czech, "Worktrees: {}").replace("{}", "0")
    );
    assert!(visible.contains(&root_summary.as_str()));

    let request_id = 90_002;
    let (_pending_sender, receiver) = std::sync::mpsc::channel();
    desktop.latest_view_read = Some((desktop.scope_id, desktop.view_id, request_id));
    desktop.operations.push(crate::RunningOperation {
        request_id,
        scope_id: desktop.scope_id,
        key: "read:overview".into(),
        conflict_scope: "read:overview".into(),
        label: "Refresh overview".into(),
        mutating: false,
        lifecycle_restart: false,
        receiver,
    });
    let refreshing = frame(&mut desktop, &ctx, size, vec![], false);
    assert_eq!(alpha_row_y(&refreshing), ready_y);
    let refreshing_label = translations::text(settings::Locale::Czech, "Refreshing…");
    assert!(labels(&refreshing).contains(&refreshing_label));

    desktop.snapshot = Some(json!({
        "success":true,
        "degraded":true,
        "hub_online":true,
        "snapshot_warming":true,
        "error":"status snapshot is warming",
        "dependency_status":{"snapshot":{"status":"warming"}}
    }));
    let warming = frame(&mut desktop, &ctx, size, vec![], false);
    let warming_labels = labels(&warming);
    assert_eq!(alpha_row_y(&warming), ready_y);
    assert!(warming_labels.contains(&root_summary.as_str()));
    assert!(warming_labels.contains(&refreshing_label));
    let first_load_waiting = translations::text(
        settings::Locale::Czech,
        "Preparing overview…",
    );
    assert!(!warming_labels.contains(&first_load_waiting));

    desktop.operations.clear();
    desktop.latest_view_read = None;
    desktop.snapshot = Some(ready_snapshot);
    let refreshed = frame(&mut desktop, &ctx, size, vec![], false);
    assert_eq!(alpha_row_y(&refreshed), ready_y);
}

#[test]
fn recent_request_history_shows_loading_only_for_an_active_overview_read() {
    let observability = json!({"enabled":true});
    let render = |loading| {
        let ctx = context();
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 400.0),
                )),
                ..Default::default()
            },
            |ui| {
                recent_requests(
                    ui,
                    settings::Locale::English,
                    Some(&observability),
                    loading,
                    true,
                    None,
                    None,
                    None,
                );
            },
        )
    };

    let loading_output = render(true);
    let loading_labels = labels(&loading_output);
    assert!(loading_labels.contains(&"Loading request history…"));
    assert!(!loading_labels.contains(&"Request history not reported"));

    let unavailable_output = render(false);
    let unavailable_labels = labels(&unavailable_output);
    assert!(unavailable_labels.contains(&"Request history not reported"));
    assert!(!unavailable_labels.contains(&"Loading request history…"));
}

#[test]
fn both_home_branches_display_scheduler_producer_totals_without_counting_job_rows() {
    // AffinityScheduler.status() emits the numeric `inflight` counter. Its
    // pending_jobs list can be truncated; pending_jobs_total is the full count.
    // These keys are shared by the light Overview projection without renaming.
    let inflight_jobs: Vec<_> = (0..7)
        .map(|id| json!({"job_id":format!("running-{id}"), "state":"running"}))
        .collect();
    let scheduler = json!({
        "inflight":7,
        "inflight_jobs":inflight_jobs,
        "queued":11,
        "pending_jobs_total":11,
        "pending_jobs":[{"state":"queued"}],
        "pending_jobs_truncated":true
    });
    for root in ["", "/projects/atlas-a"] {
        let mut value = observed();
        value["scheduler"] = scheduler.clone();
        let mut app = app(value);
        app.repo = root.into();
        let ctx = context();
        let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
        let text = labels(&output);
        assert!(
            text.contains(&"7"),
            "{root:?} Home must show the producer's inflight counter: {text:?}"
        );
        assert!(
            text.contains(&"11"),
            "{root:?} Home must show the total queue, not its bounded rows: {text:?}"
        );
        assert!(app.operations.is_empty());
    }
}

#[test]
fn global_home_labels_missing_status_without_root_availability() {
    let mut snapshot = observed();
    let projects = snapshot["preprocessing"]["projects"]
        .as_array_mut()
        .unwrap();
    projects[0] = json!({
        "root":"/projects/gone", "project":"Gone", "status":"running", "root_available":false
    });
    projects[1] = json!({"root":"/projects/unknown", "project":"Unknown", "status":"future"});
    let mut app = app(snapshot);
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");

    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);

    let text = labels(&output);
    assert!(text.contains(&"Folder unavailable"));
    assert!(text.contains(&"Indexing state unreported"));
}

#[test]
fn global_home_localizes_degraded_and_unavailable_project_states() {
    assert_eq!(
        project_status(&json!({"status":"degraded"}), false),
        ("Indexing degraded", "warning")
    );
    assert_eq!(
        project_status(&json!({"status":"unavailable"}), false),
        ("Indexing unavailable", "warning")
    );
    assert_eq!(
        project_status(&json!({"status":"running", "root_available":false}), false),
        ("Folder unavailable", "warning")
    );
    assert_eq!(
        translations::text(crate::settings::Locale::Czech, "Indexing degraded"),
        "Indexování je omezené"
    );
    assert_eq!(
        translations::text(crate::settings::Locale::Czech, "Indexing unavailable"),
        "Indexování není dostupné"
    );
}

#[test]
fn unavailable_project_is_not_prioritized_as_active() {
    let unavailable = json!({"status":"running", "root_available":false, "is_worktree":true});
    let available = json!({"status":"running", "root_available":true, "is_worktree":true});
    assert!(project_priority(&unavailable).0);
    assert!(!project_priority(&available).0);
}

#[test]
fn global_home_shows_distinguishing_project_path_tails() {
    let mut snapshot = observed();
    let projects = snapshot["preprocessing"]["projects"]
        .as_array_mut()
        .unwrap();
    projects[0] = json!({
        "root":"C:\\very-long-common-prefix\\another-long-common-directory\\lab-alpha\\shared",
        "project":"Shared"
    });
    projects[1] = json!({
        "root":"C:\\very-long-common-prefix\\another-long-common-directory\\lab-beta\\shared",
        "project":"Shared"
    });
    let mut app = app(snapshot);
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);

    for (tail, root) in [
        (
            "…\\lab-alpha\\shared",
            "C:\\very-long-common-prefix\\another-long-common-directory\\lab-alpha\\shared",
        ),
        (
            "…\\lab-beta\\shared",
            "C:\\very-long-common-prefix\\another-long-common-directory\\lab-beta\\shared",
        ),
    ] {
        assert!(output.shapes.iter().any(|clipped| matches!(
            &clipped.shape,
            egui::Shape::Text(text) if text.galley.job.text == tail
        )));
        assert!(labels(&output).contains(&format!("Open project · {root}").as_str()));
    }
}

#[test]
fn aggregate_home_prioritizes_active_then_explicit_main_projects() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([
        {"root":"/worktrees/idle", "status":"ready", "is_worktree":true},
        {"root":"/worktrees/active", "status":"running", "is_worktree":true},
        {"root":"/projects/main", "status":"ready", "is_worktree":false},
    ]);
    let mut app = app(snapshot);
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
    let positions: Vec<_> = [
        "Open project · /worktrees/active",
        "Open project · /projects/main",
        "Open project · /worktrees/idle",
    ]
    .map(|name| {
        nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label() == Some(name))
                    .then(|| node.bounds().map(|bounds| bounds.y0))
                    .flatten()
            })
            .unwrap_or_else(|| panic!("Missing {name}"))
    })
    .into_iter()
    .collect();
    assert!(
        positions[0] < positions[1] && positions[1] < positions[2],
        "{positions:?}"
    );
}

#[test]
fn home_navigation_shortcuts_have_accessible_button_names() {
    let mut app = app(observed());
    let ctx = context();
    open_panel(&mut app, &ctx, "Diagnostic tools");
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let nodes = output.platform_output.accesskit_update.unwrap().nodes;

    for label in [
        "Live requests",
        "Request traces",
        "Service logs",
        "Changes & commits",
    ] {
        assert!(
            nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            }),
            "Missing accessible Home shortcut {label}"
        );
    }
}

#[test]
fn unavailable_home_history_opens_unfiltered_requests() {
    let mut snapshot = observed();
    snapshot["observability"]["recent_http_status"] = json!("unavailable");
    let mut desktop = app(snapshot);
    desktop.installation_prompted = true;
    desktop.filter = "old filter".into();
    desktop.request_status = "failed".into();
    desktop.request_action = "old.action".into();
    desktop.telemetry_before = 250;
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Requests");
    click(&mut desktop, &ctx, "Open request history", 0);
    assert_eq!(desktop.current(), "Requests");
    assert!(desktop.filter.is_empty() && desktop.request_action.is_empty());
    assert_eq!(desktop.request_status, "all");
    assert_eq!(desktop.telemetry_before, 0);
}

#[test]
fn recent_requests_respect_backend_history_availability_and_staleness() {
    for (status, records, expected) in [
        ("unavailable", json!([]), "Request history not reported"),
        ("available", json!([]), "No recent records in this snapshot"),
        ("stale", json!([{"request_id":"old"}]), "Last reported · Request history is stale."),
    ] {
        let mut snapshot = observed();
        snapshot["observability"]["recent_http_status"] = json!(status);
        snapshot["observability"]["recent_http"] = records;
        let mut desktop = app(snapshot);
        let ctx = context();
        open_panel(&mut desktop, &ctx, "Requests");
        let output = frame(&mut desktop, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
        assert!(labels(&output).contains(&expected), "{status}: {:?}", labels(&output));
    }
}

#[test]
fn recent_requests_report_malformed_snapshot_rows() {
    for (records, expected) in [
        (json!([null]), "Request history not reported"),
        (json!([{"request_id":"valid"}, null]), "1 of 2 received HTTP records"),
    ] {
        let mut snapshot = observed();
        snapshot["observability"]["recent_http"] = records;
        let mut desktop = app(snapshot);
        let ctx = context();
        open_panel(&mut desktop, &ctx, "Requests");
        let output = frame(&mut desktop, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
        assert!(labels(&output).contains(&expected), "{:?}", labels(&output));
    }
}

#[test]
fn recent_request_actions_are_humanized_until_technical_details_expand() {
    let mut snapshot = observed();
    snapshot["observability"]["recent_http"][0]["request_id"] =
        json!("req_0123456789abcdef0123456789abcdef0123456789abcdef");
    snapshot["observability"]["recent_http"][0]["debug_trace_id"] =
        json!("0123456789abcdef0123456789abcdef");
    snapshot["observability"]["recent_http"][2]["debug_trace_id"] =
        json!("cccccccccccccccccccccccccccccccc");
    snapshot["observability"]["recent_http"][2]["action"] = json!("future_internal_action");
    snapshot["observability"]["recent_http"][0]["action"] = json!("<path>");
    snapshot["observability"]["recent_http"][0]["route"] = json!("/api/reason");
    snapshot["observability"]["recent_http"][2]["route"] = json!("<path>");
    let mut app = app(snapshot);
    let ctx = context();
    open_panel(&mut app, &ctx, "Requests");
    let size = egui::vec2(1200.0, 1800.0);
    let _ = frame(&mut app, &ctx, size, vec![], false);
    let output = frame(&mut app, &ctx, size, vec![], false);
    let visible_labels = labels(&output);
    let tree = output.platform_output.accesskit_update.as_ref().unwrap();
    assert!(tree.nodes.iter().any(|(_, node)| {
        node.label() == Some("Technical details") || node.value() == Some("Technical details")
    }));
    assert!(visible_labels.contains(&"Delegated work"));
    assert!(visible_labels.contains(&"Reasoning request"));
    assert!(request_row_has_accessible_label(
        &output,
        "cccccccccccccccccccccccccccccccc",
        "Hub request"
    ));
    assert!(!visible_labels.contains(&"/api/reason"));
    assert!(!visible_labels.contains(&"<path>"));
    assert!(visible_labels.contains(&"Find request trace · 0123456789abcdef0123456789abcdef"));
    assert!(!visible_labels.iter().any(|label| label.starts_with("Find request trace · req_")));
    assert!(!visible_labels.iter().any(|label| {
        label.contains("fallback:1797283596.297664")
            || label.contains("/api/reason")
            || label.contains("<path>")
    }));
    assert!(!visible_labels
        .iter()
        .any(|label| label.starts_with("Action: local_ai_")
            || label.contains("future_internal_action")));
    let bounds = tree
        .nodes
        .iter()
        .filter(|(_, node)| {
            node.label() == Some("Technical details") || node.value() == Some("Technical details")
        })
        .filter_map(|(_, node)| node.bounds())
        .collect::<Vec<_>>();
    let mut bounds = bounds;
    bounds.sort_by(|a, b| a.y0.total_cmp(&b.y0));
    let bounds = bounds[0];
    let pos = egui::pos2(
        bounds.x0 as f32 + 8.0,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = frame(
            &mut app,
            &ctx,
            size,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            false,
        );
    }
    let expanded = frame(&mut app, &ctx, size, vec![], false);
    assert!(
        labels(&expanded).contains(&"Action: <path>")
            && labels(&expanded).contains(&"Route: /api/reason")
            && labels(&expanded).contains(&"Request ID: req_0123456789abcdef0123456789abcdef0123456789abcdef"),
        "{:?}",
        labels(&expanded)
    );
}

#[test]
fn recent_request_route_fallback_and_details_are_bilingual() {
    for (locale, route_action, preferred_action, fallback, route_detail) in [
        (
            settings::Locale::English,
            "Reasoning request",
            "Delegated work",
            "Hub request",
            "Route: /api/reason",
        ),
        (
            settings::Locale::Czech,
            "Požadavek na uvažování",
            "Delegovaná práce",
            "Požadavek Hubu",
            "Trasa: /api/reason",
        ),
    ] {
        let mut snapshot = observed();
        snapshot["observability"]["recent_http"][0]["action"] = json!("<path>");
        snapshot["observability"]["recent_http"][0]["route"] = json!("/api/reason");
        snapshot["observability"]["recent_http"][1]["route"] = json!("/api/reason");
        snapshot["observability"]["recent_http"][1]["action"] = json!("local_ai_work");
        snapshot["observability"]["recent_http"][2]["debug_trace_id"] =
            json!("cccccccccccccccccccccccccccccccc");
        snapshot["observability"]["recent_http"][2]["action"] = json!("future_internal_action");
        snapshot["observability"]["recent_http"][2]["route"] = json!("<path>");
        let mut app = app(snapshot);
        app.locale = locale;
        let ctx = context();
        open_panel(&mut app, &ctx, "Requests");
        let size = egui::vec2(1200.0, 1800.0);
        let _ = frame(&mut app, &ctx, size, vec![], false);
        let output = frame(&mut app, &ctx, size, vec![], false);
        let visible = labels(&output);
        assert!(visible.contains(&route_action));
        assert!(visible.contains(&preferred_action));
        assert!(request_row_has_accessible_label(
            &output,
            "cccccccccccccccccccccccccccccccc",
            fallback
        ));
        assert!(!visible.contains(&"/api/reason"));
        assert!(!visible.contains(&"<path>"));
        assert!(!visible.contains(&"future_internal_action"));

        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let technical_details = translations::text(locale, "Technical details");
        assert!(tree.nodes.iter().any(|(_, node)| node.label() == Some(technical_details)
            && node.is_expanded() == Some(false)));
        let details = tree
            .nodes
            .iter()
            .filter(|(_, node)| node.role() == egui::accesskit::Role::Button
                && node.label() == Some(technical_details))
            .filter_map(|(_, node)| node.bounds())
            .min_by(|a, b| a.y0.total_cmp(&b.y0))
            .expect("the first request exposes its technical-details control");
        let pos = egui::pos2(
            details.x0 as f32 + 8.0,
            ((details.y0 + details.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                &ctx,
                size,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
                false,
            );
        }
        let expanded = frame(&mut app, &ctx, size, vec![], false);
        assert!(expanded.platform_output.accesskit_update.as_ref().unwrap().nodes.iter()
            .any(|(_, node)| node.label() == Some(technical_details) && node.is_expanded() == Some(true)));
        assert!(labels(&expanded).contains(&route_detail), "{route_detail}: {:?}", labels(&expanded));
    }
}

#[test]
fn recent_request_actions_use_czech_human_labels_and_unknown_fallback() {
    let mut snapshot = observed();
    for (index, id) in [
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "cccccccccccccccccccccccccccccccc",
    ].into_iter().enumerate() {
        snapshot["observability"]["recent_http"][index]["debug_trace_id"] = json!(id);
    }
    snapshot["observability"]["recent_http"][2]["action"] = json!("future_internal_action");
    let mut app = app(snapshot);
    app.locale = settings::Locale::Czech;
    let ctx = context();
    open_panel(&mut app, &ctx, "Requests");
    let size = egui::vec2(1200.0, 1800.0);
    let _ = frame(&mut app, &ctx, size, vec![], false);
    let output = frame(&mut app, &ctx, size, vec![], false);
    let visible_labels = labels(&output);
    assert!(visible_labels.contains(&"Nástroje repozitáře"));
    assert!(visible_labels.contains(&"Delegovaná práce"));
    assert!(visible_labels.contains(&"Požadavek Hubu"));
    for trace_id in [
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "cccccccccccccccccccccccccccccccc",
    ] {
        let trace_name = format!("Najít stopu požadavku · {trace_id}");
        assert!(visible_labels.contains(&trace_name.as_str()));
        assert_eq!(
            visible_labels.iter().filter(|label| label.contains(trace_id)).copied().collect::<Vec<_>>(),
            [trace_name.as_str()],
            "debug trace ID should appear only in its exact trace action before details expand"
        );
    }
    assert!(!visible_labels
        .iter()
        .any(|label| label.starts_with("Akce: local_ai_")
            || label.contains("future_internal_action")));
}

#[test]
fn recent_patterns_are_visible_on_default_and_project_overview_without_backend_reads() {
    let mut snapshot = observed();
    snapshot["observability"]["data_available"] = json!(true);
    snapshot["observability"]["hotspots"] = json!([
        {"signal":"inference_failure_rate","value":0.125},
        {"signal":"queue_wait","value_ms":750},
        {"signal":"low_cache_hit_rate","value":0.15},
        {"signal":"frequent_model_fallbacks","count":8},
        {"signal":"frequent_ollama_retries","count":12},
        {"signal":"telemetry_queue_drops","count":3}
    ]);
    for (locale, title, failure, wait, cache, fallback, retry, drops) in [
        (settings::Locale::English, "Recent patterns", "Inference failure rate", "Average queue wait", "Low cache hit rate", "Model fallback count", "Inference retry count", "Dropped telemetry records (writer status)"),
        (settings::Locale::Czech, "Signály k prověření", "Podíl neúspěšných požadavků na model", "Průměrné čekání ve frontě", "Nízká míra využití mezipaměti", "Použití náhradního modelu", "Opakované pokusy inference", "Ztracené záznamy telemetrie (stav zápisu)"),
    ] {
        for repo in ["", "/projects/atlas-a"] {
            let mut app = app(snapshot.clone());
            app.locale = locale;
            app.repo = repo.into();
            let ctx = context();
            for width in [800.0, 1200.0] {
                let out = frame(&mut app, &ctx, egui::vec2(width, 2400.0), vec![], false);
                let visible = labels(&out);
                for expected in [title, failure, wait, cache, fallback, retry, drops, "12.5%", "750 ms", "15.0%", "8", "12", "3"] {
                    assert!(visible.contains(&expected), "missing {expected} for {repo} at {width}: {visible:?}");
                }
                assert!(!visible.iter().any(|label| label.contains("frequent_ollama_retries")));
                assert!(app.operations.is_empty(), "Rendering must not issue an additional report request");
            }
        }
    }
}

#[test]
fn default_overview_shows_savings_ranges_without_opening_usage() {
    let mut snapshot = observed();
    let obs = &mut snapshot["observability"];
    obs["pricing_profiles"] = json!({
        "selected": {"name":"Selected profile", "input":10.0, "output":20.0, "cache_read":30.0}
    });
    obs["cloud_usage_scenario"] = json!({
        "status":"available", "interpretation":"modeled_not_measured",
        "recorded_accounting":{"status":"available","estimated_tokens":{"input":-300,"output":65}},
        "estimated_tokens":{"repository_slice":1200,"agent_output":500,"cache_read":2000}
    });
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        let mut app = app(snapshot.clone());
        app.locale = locale;
        app.selected_pricing_profile = "selected".into();
        if locale == settings::Locale::Czech {
            assert_eq!(translations::text(locale, "See savings details"), "Zobrazit podrobnosti úspor");
        }
        let ctx = context();
        for width in [800.0, 1200.0] {
            let out = frame(&mut app, &ctx, egui::vec2(width, 1800.0), vec![], false);
            let visible = labels(&out);
            for label in ["Estimated savings range (USD)", "Total tokens", "Input tokens", "Output tokens", "See savings details"] {
                let expected = translations::text(locale, label);
                assert!(visible.contains(&expected), "missing {expected} at {width}: {visible:?}");
            }
            for value in ["-$0.0017 – +$0.0803", "-235 – +3465", "-300 – +900", "+65 – +565"] {
                assert!(visible.contains(&value), "missing {value} at {width}: {visible:?}");
            }
            assert!(visible.iter().any(|label| label.contains("Selected profile")));
            assert_eq!(home_panel_scroll_key(&ctx, app.scope_id), "live");
            assert!(app.operations.is_empty());
        }
        open_panel(&mut app, &ctx, "See savings details");
        assert_eq!(home_panel_scroll_key(&ctx, app.scope_id), "usage");
        assert_eq!(app.selected_pricing_profile, "selected");
        let out = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
        assert!(labels(&out).contains(&"-$0.0017 – +$0.0803"));
    }
}

#[test]
fn overview_savings_preview_keeps_unavailable_and_stale_data_unknown() {
    let mut snapshot = observed();
    snapshot["observability"]["cloud_usage_scenario"] = json!({
        "status":"incomplete", "interpretation":"modeled_not_measured",
        "recorded_accounting":{"status":"available", "estimated_tokens":{"input":-300,"output":65}},
        "estimated_tokens":{"agent_output":500,"cache_read":2000},
        "pricing":{"input_usd_per_million":10.0,"output_usd_per_million":20.0,"cache_read_usd_per_million":30.0}
    });
    let mut incomplete = app(snapshot.clone());
    let out = frame(&mut incomplete, &context(), egui::vec2(1200.0, 1800.0), vec![], false);
    let visible = labels(&out);
    assert!(visible.contains(&"+65 – +565"));
    assert!(!visible.iter().any(|label| label.contains('$')));
    assert!(!visible.iter().any(|label| label.contains("-300 –")));
    assert!(visible.contains(&"Not reported"));
    let mut unavailable_snapshot = snapshot.clone();
    unavailable_snapshot["observability"]["data_available"] = json!(false);
    let mut unavailable = app(unavailable_snapshot);
    let out = frame(&mut unavailable, &context(), egui::vec2(1200.0, 1800.0), vec![], false);
    assert!(labels(&out).contains(&"No current measurements for this period."));
    assert!(!labels(&out).contains(&"+65 – +565"));
    snapshot["observability"]["stale"] = json!(true);
    let mut stale = app(snapshot);
    let out = frame(&mut stale, &context(), egui::vec2(1200.0, 1800.0), vec![], false);
    assert!(labels(&out).contains(&"No current measurements for this period."));
    assert!(!labels(&out).contains(&"+65 – +565"));
}

#[test]
fn overview_prices_recorded_and_modeled_tokens_using_the_same_selected_profile() {
    let mut data = observed();
    let obs = &mut data["observability"];
    obs["active_pricing_profile"] = json!("active");
    obs["pricing_profiles"] = json!({
        "active": {"name": "Active profile", "input": 999.0, "output": 999.0, "cache_read": 999.0},
        "selected": {"name": "Selected profile", "input": 10.0, "output": 20.0, "cache_read": 30.0}
    });
    obs["estimated_savings_usd"] = json!(999.0);
    obs["cloud_usage_scenario"] = json!({
        "kind": "discovery_heuristic_v1",
        "interpretation": "modeled_not_measured",
        "estimated_tokens": {"agent_output": 500, "cache_read": 2000, "repository_slice": 1200, "net_cloud_delta": 1234},
        "status": "available",
        "estimated_cost_delta_usd": {"total": 0.5, "agent_output": 0.1, "cache_read": 0.2, "repository_input": 0.2},
        "recorded_accounting": {
            "status": "available",
            "estimated_tokens": {"input": -300, "output": 65},
            "estimated_cost_delta_usd": {"total": -0.1, "input": -0.3, "output": 0.2}
        },
        "delta_convention": "positive_is_modeled_savings",
        "assumptions": {"agent_output_tokens_per_event": 250, "repository_slice_tokens_per_event": 600}
    });
    obs["net_cloud_token_delta_est"] = json!(35);
    obs["gross_input_cloud_tokens_avoided_est"] = json!(20);
    obs["agent_tool_response_tokens_est"] = json!(50);
    obs["gross_output_cloud_tokens_avoided_est"] = json!(80);
    obs["agent_tool_request_tokens_est"] = json!(15);
    let mut app = app(data);
    app.selected_pricing_profile = "selected".into();
    let ctx = context();
    open_panel(&mut app, &ctx, "Usage & estimates");
    for size in [egui::vec2(800.0, 1200.0), egui::vec2(1200.0, 900.0)] {
        let output = frame(&mut app, &ctx, size, vec![], false);
        let labels = labels(&output);
        for expected in [
            "Estimated savings range (USD)",
            "Recorded net token savings (est.)",
            "-$0.0017 – +$0.0803",
            "+35",
            "Token delta breakdown",
            "Conservative",
            "Modeled",
            "Total",
            "Conservative: input + output; cache unknown.",
            "-235",
            "+3465",
            "Input",
            "-300",
            "+900",
            "Output",
            "+65",
            "+565",
            "Cache",
            "Not reported",
            "+2000",
            "Scenario assumptions:",
            "Input tokens per event: 600",
            "Output tokens per event: 250",
            "Positive values mean estimated savings; negative values mean overhead.",
        ] {
            assert!(
                labels.contains(&expected),
                "{expected} at {size:?}: {labels:?}"
            );
        }
        assert!(!labels.iter().any(|label| label.contains("999")));
    }
}

#[test]
fn overview_keeps_token_scenario_when_scenario_cost_is_unavailable() {
    let mut data = observed();
    let obs = &mut data["observability"];
    obs["active_pricing_profile"] = json!("selected");
    obs["pricing_profiles"] = json!({
        "selected": {"name": "Selected profile", "input": null, "output": null, "cache_read": 0.25}
    });
    obs["scope"] = json!("window");
    obs["window_days"] = json!(7);
    obs["metrics_period"] = json!("stale process period");
    obs["tool_accounting_events"] = json!(107_446);
    obs["token_accounting_storage"] = json!("daily_rollups_and_boundary_events");
    obs["accounting_boundary_incomplete"] = json!(true);
    obs["net_cloud_token_delta_est"] = json!(35);
    obs["estimated_savings_usd"] = Value::Null;
    obs["cloud_usage_scenario"] = json!({
        "kind": "discovery_heuristic_v1",
        "interpretation": "modeled_not_measured",
        "estimated_tokens": {"agent_output": 2_364_928_000_i64, "cache_read": 9_459_712_000_i64, "repository_slice": 5_675_827_200_i64, "net_cloud_delta": 1234},
        "status": "incomplete",
        "estimated_cost_delta_usd": {"total": 999.0},
        "recorded_accounting": { "status": "unavailable", "estimated_cost_delta_usd": {"total": null} },
        "delta_convention": "positive_is_modeled_savings",
        "assumptions": {"agent_output_tokens_per_event": 250}
    });
    obs["gross_input_cloud_tokens_avoided_est"] = json!(20);
    obs["agent_tool_response_tokens_est"] = json!(5);
    obs["gross_output_cloud_tokens_avoided_est"] = json!(80);
    obs["agent_tool_request_tokens_est"] = json!(15);
    for (locale, expected, event_summary, balance, conservative_prefix, conservative_input, conservative_output, conservative_cache, scenario_prefix, scenario_tokens) in [
        (
            settings::Locale::English,
            "Not reported",
            "Last 7 days · 107446 tool accounting records · Some tool accounting records may be missing at the start of the selected period",
            "+35",
            "Conservative",
            "Not reported",
            "Not reported",
            "Not reported",
            "Token delta breakdown",
            "+9459712000",
        ),
        (
            settings::Locale::Czech,
            "Bez údajů",
            "Za posledních 7 dní · 107446 záznamů o účtování nástrojů · Na začátku vybraného období mohou chybět některé záznamy o účtování nástrojů",
            "+35",
            "Konzervativní",
            "Bez údajů",
            "Bez údajů",
            "Bez údajů",
            "Rozpis změny tokenů",
            "+9459712000",
        ),
    ] {
        let mut app = app(data.clone());
        app.locale = locale;
        app.selected_pricing_profile = "selected".into();
        let ctx = context();
        open_panel(&mut app, &ctx, "Usage & estimates");
        for size in [egui::vec2(800.0, 1200.0), egui::vec2(1200.0, 1200.0)] {
            let output = frame(&mut app, &ctx, size, vec![], false);
            let labels = labels(&output);
            assert!(
                labels.contains(&expected),
                "{expected} at {size:?}: {labels:?}"
            );
            assert!(
                labels.contains(&event_summary),
                "{event_summary} at {size:?}: {labels:?}"
            );
            for token_detail in [balance, conservative_prefix, conservative_input, conservative_output, conservative_cache,
                scenario_prefix, scenario_tokens] {
                assert!(
                    labels.iter().any(|label| label.contains(token_detail)),
                    "Missing token detail {token_detail} while pricing is incomplete: {labels:?}"
                );
            }
            let assumptions_label = match locale {
                settings::Locale::English => "Scenario assumptions:",
                settings::Locale::Czech => "Předpoklady scénáře:",
            };
            assert!(labels.iter().any(|label| label.contains(assumptions_label)));
            assert!(
                labels.iter().all(|label| !label.contains('$')),
                "USD must stay hidden while pricing is incomplete: {labels:?}"
            );
        }
    }
}

#[test]
fn savings_period_distinguishes_zero_from_missing_tool_accounting_events() {
    let zero = json!({"scope":"window","window_days":7,"tool_accounting_events":0});
    assert_eq!(
        savings_measurement_summary(settings::Locale::English, Some(&zero)),
        "Last 7 days · 0 tool accounting records"
    );
    assert_eq!(
        savings_measurement_summary(settings::Locale::Czech, Some(&zero)),
        "Za posledních 7 dní · 0 záznamů o účtování nástrojů"
    );

    let missing = json!({"scope":"window","window_days":7});
    assert_eq!(
        savings_measurement_summary(settings::Locale::English, Some(&missing)),
        "Last 7 days · Tool accounting records unavailable"
    );
    assert_eq!(
        savings_measurement_summary(settings::Locale::Czech, Some(&missing)),
        "Za posledních 7 dní · Počet záznamů o účtování nástrojů není dostupný"
    );
}

#[test]
fn savings_period_warns_only_for_an_explicit_incomplete_accounting_boundary() {
    let base = json!({
        "scope":"window",
        "window_days":7,
        "tool_accounting_events":107446,
        "token_accounting_storage":"daily_rollups_and_boundary_events"
    });
    let mut incomplete = base.clone();
    incomplete["accounting_boundary_incomplete"] = json!(true);
    assert_eq!(
        savings_measurement_summary(settings::Locale::English, Some(&incomplete)),
        "Last 7 days · 107446 tool accounting records · Some tool accounting records may be missing at the start of the selected period"
    );
    assert_eq!(
        savings_measurement_summary(settings::Locale::Czech, Some(&incomplete)),
        "Za posledních 7 dní · 107446 záznamů o účtování nástrojů · Na začátku vybraného období mohou chybět některé záznamy o účtování nástrojů"
    );

    let mut complete = base.clone();
    complete["accounting_boundary_incomplete"] = json!(false);
    for report in [Some(&complete), Some(&base)] {
        let summary = savings_measurement_summary(settings::Locale::English, report);
        assert_eq!(summary, "Last 7 days · 107446 tool accounting records");
        assert!(!summary.contains("start of the selected period"));
        assert!(!summary.contains("začátku vybraného období"));
    }
}

#[test]
fn overview_scenario_summary_actions_stay_inside_wide_and_narrow_viewports() {
    let data = observed();
    let mut app = app(data);
    let ctx = context();
    open_panel(&mut app, &ctx, "Usage & estimates");

    for size in [egui::vec2(800.0, 1200.0), egui::vec2(1200.0, 1200.0)] {
        let output = frame(&mut app, &ctx, size, vec![], true);
        let update = output.platform_output.accesskit_update.unwrap();
        let cost_action = update.nodes.iter().find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Not reported")
        });
        let bounds = cost_action
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing cost action at {size:?}"));
        let viewport_right = size.x as f64 * output.pixels_per_point as f64;
        assert!(
            bounds.x0 >= 0.0 && bounds.x1 <= viewport_right,
            "cost action overflows viewport at {size:?}, ppp {}: {bounds:?}",
            output.pixels_per_point
        );
        for (_, node) in update
            .nodes
            .iter()
            .filter(|(_, node)| node.role() == egui::accesskit::Role::Button)
        {
            if let Some(bounds) = node.bounds() {
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= viewport_right,
                    "button {:?} overflows viewport at {size:?}: {bounds:?}",
                    node.label()
                );
            }
        }
    }
    click(
        &mut app,
        &ctx,
        "Not reported",
        0,
    );
    assert_eq!(app.current(), "Telemetry report");
}

#[test]
fn aggregate_home_prioritizes_hub_workload_before_project_directory() {
    let mut app = app(observed());
    let ctx = context();
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 2400.0), vec![], false);
    let update = output.platform_output.accesskit_update.unwrap();
    let top = |label: &str| {
        update
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing Overview item: {label}"))
            .y0
    };

    assert!(top("Hub overview") < top("Current work"));
    assert!(!update.nodes.iter().any(|(_, node)| node.value() == Some("Project groups")));
    open_panel(&mut app, &ctx, "Projects");
    let directory = frame(&mut app, &ctx, egui::vec2(1200.0, 1200.0), vec![], false);
    assert_eq!(
        rendered_label_count(&directory, "Project groups"),
        1,
        "project summary heading appears once with counts: {:?}",
        labels(&directory)
    );
    assert!(!labels(&directory).contains(&"Project overview"));
    assert!(!labels(&directory).contains(&"Current work"));
}

#[test]
fn global_home_distinguishes_disabled_missing_warming_and_stale_data() {
    for (value, expected, panel) in [
        (
            json!({"success":true,"hub_online":true}),
            "Project inventory not reported",
            "Projects",
        ),
        (
            json!({"success":true,"hub_online":true,"snapshot_warming":true,"preprocessing":{"success":true,"projects":[]}}),
            "Overview still loading. Refresh to retry.",
            "Projects",
        ),
        (
            json!({"success":true,"hub_online":true,"observability":{"enabled":false}}),
            "Request telemetry disabled",
            "Requests",
        ),
        (
            json!({"success":true,"hub_online":true,"preprocessing":{"success":true,"enabled":false,"projects":[{"root":"/repo","status":"ready","root_available":true}]}}),
            "Indexing disabled",
            "Projects",
        ),
        (
            json!({"success":true,"hub_online":true,"observability":{"enabled":true,"mode":"minimal","requests_total":0}}),
            "Detailed request history unavailable",
            "Requests",
        ),
    ] {
        let mut app = app(value);
        let ctx = context();
        open_panel(&mut app, &ctx, panel);
        let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
        let text = labels(&output);
        assert!(text.contains(&expected), "Missing {expected}: {text:?}");
        assert!(!text.contains(&"No registered projects yet"));
        assert!(
            app.operations.is_empty(),
            "Rendering must not schedule extra reads"
        );
    }
    let warming_value = json!({
        "success":true,
        "hub_online":true,
        "snapshot_warming":true,
        "observability":{"enabled":true,"active_request_count":0},
        "scheduler":{"enabled":true,"inflight":0,"queued":0}
    });
    let mut warming_app = app(warming_value);
    let warming_output = frame(
        &mut warming_app,
        &context(),
        egui::vec2(1200.0, 760.0),
        vec![],
        false,
    );
    let warming_labels = labels(&warming_output);
    assert!(warming_labels.contains(&"Overview still loading. Refresh to retry."));
    assert!(!warming_labels.contains(&"Current work not reported"));
    assert!(!warming_labels.contains(&"No current work reported"));
    assert!(!warming_labels.contains(&"API request state not reported."));
    assert!(!warming_labels.contains(&"Scheduler state not reported."));

    let mut value = observed();
    value["snapshot_stale"] = json!(true);
    value["observability"]["summary_cache_stale"] = json!(true);
    let mut app = app(value);
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let text = labels(&output);
    assert!(text
        .contains(&"Some data is out of date. Refresh before acting."));

    open_panel(&mut app, &ctx, "Requests");
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let text = labels(&output);
    assert!(text.contains(&"Last reported · Request history is stale."));
    assert!(text.contains(&"Outcome unknown · HTTP 503"));
    assert!(text.contains(&"Failed · HTTP 200"));

    app.service = Some(false);
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let text = labels(&output);
    assert!(text.contains(&"Offline") && text.contains(&"Start Hub"));
    assert!(text.contains(
        &"Last known data. Refresh when reconnected."
    ));
    assert!(!text.contains(&"Online") && !text.contains(&"View all requests"));
    assert!(app.operations.is_empty());
}

#[test]
fn overview_current_work_groups_have_czech_labels() {
    let mut app = app(observed());
    app.locale = settings::Locale::Czech;
    let output = frame(
        &mut app,
        &context(),
        egui::vec2(1200.0, 760.0),
        vec![],
        false,
    );
    let visible = labels(&output);
    assert!(visible.contains(&translations::text(app.locale, "Active requests")));
    assert!(visible.contains(&translations::text(app.locale, "Running jobs")));
    assert!(visible.contains(&translations::text(app.locale, "Main loaded models")));
}

#[test]
fn global_home_request_link_opens_unfiltered_history() {
    let mut app = app(observed());
    app.request_status = "failed".into();
    app.request_action = "unrelated action".into();
    app.request_period = "3600".into();
    app.filter = "unrelated query".into();
    app.telemetry_before = 500;
    let ctx = context();
    click_role_at_size(
        &mut app,
        &ctx,
        "View all requests",
        0,
        egui::accesskit::Role::Button,
        egui::vec2(1200.0, 3000.0),
    );
    assert_eq!(app.current(), "Requests");
    assert!(app.repo.is_empty());
    assert_eq!(app.request_status, "all");
    assert!(
        app.request_action.is_empty() && app.request_period.is_empty() && app.filter.is_empty()
    );
    assert_eq!(app.telemetry_before, 0);
    assert_eq!(app.operations.len(), 1);
    assert_eq!(app.operations[0].label, "Requests");
    assert!(!app.operations[0].mutating);
    assert!(app.operations[0].conflict_scope.is_empty());
}

#[test]
fn global_home_keeps_toolbar_picker_and_request_history_without_duplicate_action() {
    for (locale, request_label) in [
        (settings::Locale::English, "View all requests"),
        (settings::Locale::Czech, "Zobrazit všechny požadavky"),
    ] {
        let mut app = app(observed());
        app.locale = locale;
        let ctx = context();
        let output = frame(
            &mut app,
            &ctx,
            egui::vec2(1200.0, 760.0),
            vec![],
            true,
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>();
        assert!(labels.contains(&request_label));
        assert!(!labels.contains(&translations::text(locale, "Choose project")));
        assert_eq!(
            tree.nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node
                            .label()
                            .is_some_and(|label| label.contains("Ctrl/Cmd+L"))
                })
                .count(),
            1,
            "Global overview should expose one project picker"
        );
        assert!(app.repo.is_empty());
        assert!(app.operations.is_empty());
    }
}

#[test]
fn global_home_keeps_project_context_and_history_link_without_duplicate_picker() {
    let narrow = egui::vec2(390.0, 760.0);
    let wide = egui::vec2(800.0, 760.0);
    for (locale, title, request_label) in [
        (settings::Locale::English, "Hub overview", "View all requests"),
        (
            settings::Locale::Czech,
            "Přehled Hubu",
            "Zobrazit všechny požadavky",
        ),
    ] {
        let mut app = app(observed());
        app.locale = locale;
        let ctx = context();
        for (size, title_visible) in [(narrow, false), (wide, true)] {
            let _ = frame(&mut app, &ctx, size, vec![], false);
            let output = frame(&mut app, &ctx, size, vec![], false);
            let update = output.platform_output.accesskit_update.unwrap();
            let labels = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>();
            let bounds = |label| {
                update
                    .nodes
                    .iter()
                    .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing Home control: {label}"))
            };
            assert_eq!(labels.contains(&title), title_visible);
            assert!(labels.contains(&request_label));
            assert!(labels.contains(&translations::text(locale, "Browse projects")));
            assert!(!labels.contains(&translations::text(locale, "Choose project")));
            for label in [request_label, translations::text(locale, "Browse projects")] {
                let link = bounds(label);
                assert!(link.x0 >= 0.0 && link.x1 <= f64::from(size.x));
                assert!(link.y0 >= 0.0 && link.y1 <= f64::from(size.y));
            }
        }
        assert!(app.operations.is_empty());
    }
}

#[test]
fn global_home_pages_reported_roots_without_leaving_home_or_fetching() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["enabled"] = json!(false);
    snapshot["snapshot_stale"] = json!(true);
    snapshot["preprocessing"]["projects"]
        .as_array_mut()
        .unwrap()
        .extend([
            json!({"project":"Missing root"}),
            json!({"root":"/archive/atlas-b"}),
            json!({"root":"/projects/main-a", "is_worktree":false}),
            json!({"root":"/projects/main-b", "is_worktree":false}),
            json!({"root":"/local/unavailable", "root_available":false}),
            json!({"root":"/local/ember", "root_available":true}),
            json!({"root":"/local/forge", "root_available":true}),
            json!({"root":"/worktrees/atlas-c", "project":"Atlas", "is_worktree":true, "root_available":true}),
        ]);
    let mut app = app(snapshot);
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");
    let size = egui::vec2(1200.0, 1800.0);

    let output = frame(&mut app, &ctx, size, vec![], false);
    let text = labels(&output);
    assert!(text.contains(&"Next projects"), "{text:?}");
    assert!(text.contains(&"Page 1 of 2"), "{text:?}");
    assert!(text.contains(&"Browse projects"));
    let update = output.platform_output.accesskit_update.as_ref().unwrap();
    let bounds = |label: &str| {
        update
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing {label}"))
    };
    assert!(
        bounds("Browse projects").y1 <= bounds("Right now").y0,
        "Browse projects belongs in the page action row above the content panel tabs"
    );
    assert!(text.contains(&"Open project · /archive/atlas-b"));
    assert!(text.contains(&"Open project · /projects/atlas-a"));
    assert!(text.contains(&"Open project · /worktrees/atlas-c"));
    assert!(text.contains(&"Worktree"));
    assert!(text.contains(&"Open project · /local/ember"));
    assert!(text.contains(&"Folder last reported missing"));
    assert!(!text.contains(&"Folder unavailable"));
    assert!(text.contains(&"Indexing disabled"));
    assert!(text
        .contains(&"Some data is out of date. Refresh before acting."));
    assert!(output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .any(|(_, node)| {
            node.label() == Some("Browse projects · /local/unavailable · Folder was last reported missing. Refresh projects to check again.")
                && !node.is_disabled()
        }));

    click(&mut app, &ctx, "Next projects", 0);
    let output = frame(&mut app, &ctx, size, vec![], false);
    let text = labels(&output);
    assert!(text.contains(&"Open project · /local/forge"));
    assert!(!text.contains(&"Open project · /local/ember"));
    click(&mut app, &ctx, "Previous projects", 0);
    let output = frame(&mut app, &ctx, size, vec![], false);
    assert!(labels(&output).contains(&"Open project · /worktrees/atlas-c"));
    assert!(app.repo.is_empty());
    assert_eq!(app.current(), "Overview");
    assert!(app.operations.is_empty());

    click(&mut app, &ctx, "Open project · /worktrees/atlas-c", 0);
    assert_eq!(app.repo, "/worktrees/atlas-c");
    assert_eq!(app.operations.len(), 1);
    assert_eq!(app.operations[0].conflict_scope, "/worktrees/atlas-c");
}

#[test]
fn missing_project_opens_global_inventory_without_selecting_missing_root() {
    let mut snapshot = observed();
    snapshot["preprocessing"]["projects"] = json!([{"root":"/missing", "root_available":false}]);
    let mut desktop = app(snapshot);
    desktop.installation_prompted = true;
    let ctx = context();
    open_panel(&mut desktop, &ctx, "Projects");
    click(&mut desktop, &ctx, "Browse projects · /missing · This registered folder is missing.", 0);
    assert_eq!(desktop.current(), "Projects");
    assert!(desktop.repo.is_empty());
}

#[test]
fn home_requests_and_projects_tabs_keep_their_content_separate_at_common_widths() {
    for width in [535.0, 636.0, 696.0, 800.0, 1200.0] {
        let mut snapshot = observed();
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        for (index, request) in snapshot["observability"]["recent_http"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .enumerate()
        {
            request["created_at"] = json!(now.saturating_sub(index as u64 * 10));
            if index < 2 {
                request["debug_trace_id"] = json!(if index == 0 {
                    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                } else {
                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
                });
            }
        }
        snapshot["preprocessing"]["projects"]
            .as_array_mut()
            .unwrap()
            .extend((0..2).map(|index| {
                json!({
                    "root": if index == 0 { "/alpha/Shared".to_owned() } else { format!("/projects/fixture-{index}") },
                    "project": if index == 0 { "Shared".to_owned() } else { format!("Fixture {index}") },
                    "status": if index == 0 { "paused" } else { "ready" },
                    "root_available": true,
                    "is_worktree": false
                })
            }));
        snapshot["preprocessing"]["projects"]
            .as_array_mut()
            .unwrap()
            .extend((0..3).map(|index| {
                let waiting_reason = match index {
                    0 => "Queued for worker execution",
                    1 => "Waiting for scheduler background capacity",
                    _ => "Waiting for preprocessing slot (max 6)",
                };
                json!({
                    "root": format!("/projects/queued-{index}"),
                    "project": format!("Queued {index}"),
                    "status": "waiting",
                    "waiting": true,
                    "waiting_reason": waiting_reason,
                    "is_worktree": false
                })
            }));
        assert_eq!(
            project_inventory(Some(&snapshot["preprocessing"])).groups.len(),
            8,
            "fixture must stay within one project page"
        );
        let mut app = app(snapshot);
        let ctx = context();
        let size = egui::vec2(width, 1200.0);
        let render_home = |app: &mut Desktop| {
            let mut input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                ..Default::default()
            };
            if width == 636.0 {
                input.viewports.get_mut(&egui::ViewportId::ROOT).unwrap()
                    .native_pixels_per_point = Some(1.25);
            }
            crate::run_ui_frame(&ctx, input, |ui| app.home(ui, &ctx))
        };

        open_panel(&mut app, &ctx, "Requests");
        let requests = render_home(&mut app);
        let request_update = requests.platform_output.accesskit_update.as_ref().unwrap();
        let request_labels = labels(&requests);
        for trace_id in [
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        ] {
            let trace_action = format!("Find request trace · {trace_id}");
            assert!(request_labels.contains(&trace_action.as_str()), "{width}: missing {trace_action}");
        }
        assert!(!request_labels.contains(&"Project groups"), "Projects leaked into Requests at {width}");
        assert!(!request_update.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label().is_some_and(|label| label.starts_with("Open project · "))
        }), "project rows leaked into Requests at {width}");
        let request_bounds = |label: &str| {
            request_update.nodes.iter()
                .find(|(_, node)| node.label() == Some(label) || node.value() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label} at width {width}"))
        };
        let request_bounds_near = |label: &str, anchor: egui::accesskit::Rect| {
            request_update.nodes.iter()
                .filter(|(_, node)| node.label() == Some(label) || node.value() == Some(label))
                .filter_map(|(_, node)| node.bounds())
                .min_by(|left, right| {
                    let center = |rect: egui::accesskit::Rect| (rect.y0 + rect.y1) / 2.0;
                    (center(*left) - center(anchor)).abs().total_cmp(&(center(*right) - center(anchor)).abs())
                })
                .unwrap_or_else(|| panic!("Missing {label} at width {width}"))
        };
        let viewport_right = f64::from(width) * requests.pixels_per_point as f64;
        if width == 636.0 || width >= 760.0 {
            for (request_id, status_label, action_label) in [
                ("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Succeeded · HTTP 200", "Repository tools"),
                ("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "Failed · HTTP 200", "Delegated work"),
            ] {
                let trace = request_bounds(&format!("Find request trace · {request_id}"));
                let identity = request_bounds_near(action_label, trace);
                let status = request_bounds_near(status_label, trace);
                let details = request_update.nodes.iter()
                    .filter(|(_, node)| node.label().or_else(|| node.value()) == Some("Technical details"))
                    .filter_map(|(_, node)| node.bounds())
                    .min_by(|left, right| {
                        let center = |rect: egui::accesskit::Rect| (rect.y0 + rect.y1) / 2.0;
                        (center(*left) - (identity.y0 + identity.y1) / 2.0).abs()
                            .total_cmp(&(center(*right) - (identity.y0 + identity.y1) / 2.0).abs())
                    })
                    .expect("Technical details action for request row");
                let center_y = |rect: egui::accesskit::Rect| (rect.y0 + rect.y1) / 2.0;
                assert!((center_y(identity) - center_y(status)).abs() <= 5.0);
                assert!((center_y(identity) - center_y(trace)).abs() <= 5.0);
                assert!((center_y(identity) - center_y(details)).abs() <= 5.0);
                for rect in [identity, status, trace, details] {
                    assert!(rect.x0 >= 0.0 && rect.x1 <= viewport_right, "request row overflows at {width}: {rect:?}");
                }
            }
        }

        open_panel(&mut app, &ctx, "Projects");
        let projects = render_home(&mut app);
        if width == 636.0 { assert_eq!(projects.pixels_per_point, 1.25); }
        let project_update = projects.platform_output.accesskit_update.as_ref().unwrap();
        let project_labels = labels(&projects);
        assert!(project_labels.contains(&"Project groups"), "{width}: {project_labels:?}");
        assert!(!project_update.nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label().is_some_and(|label| label.starts_with("Find request trace · "))
        }), "request rows leaked into Projects at {width}");
        let project_bounds = |label: &str| {
            project_update.nodes.iter()
                .find(|(_, node)| node.label() == Some(label) || node.value() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label} at width {width}"))
        };
        let visible_project_actions = project_update.nodes.iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label().is_some_and(|label| label.starts_with("Open project · "))
                    && node.bounds().is_some_and(|rect| rect.y1 <= 1200.0)
            })
            .count();
        assert_eq!(visible_project_actions, 8, "all fixture project rows visible at {width}");
        let shared = project_bounds("Shared");
        let status = project_bounds("Indexing paused");
        let action = project_bounds("Open project · /alpha/Shared");
        let center_y = |rect: egui::accesskit::Rect| (rect.y0 + rect.y1) / 2.0;
        assert!((center_y(shared) - center_y(status)).abs() <= 5.0, "status left project identity row at {width}");
        assert!((center_y(shared) - center_y(action)).abs() <= 5.0, "action left project identity row at {width}");
        assert!(action.x0 >= 0.0 && action.x1 <= viewport_right, "project action overflows at {width}: {action:?}");
    }
}

#[test]
fn global_project_row_exposes_fresh_preprocessing_and_marks_cached_progress() {
    let project = json!({
        "root":"/projects/fixture", "project":"Fixture", "status":"running",
        "root_available":true, "phase":"hash", "phase_index":3, "total_phases":12,
        "phase_progress_measured":true, "overall_progress_pct":42.8,
        "phase_progress_counts":{"basis":"hashed","unit":"files","scope":"registered_files","completed":24,"total":120},
        "speed_str":"20.0 files/s", "eta_str":"~5s",
        "step_activity":{"state":"executing","phase":"hash","age_seconds":2.5}
    });
    for (locale, phase, step, eta, stale_label) in [
        (settings::Locale::English, "Current phase: File hashing", "Configured step 3/12", "Phase time remaining: ~5s", "Live progress unavailable (stale or cached)"),
        (settings::Locale::Czech, "Aktuální fáze: Hašování souborů", "Krok preprocessingu 3/12", "Zbývající čas fáze: ~5s", "Živý průběh nedostupný (zastaralý nebo uložený stav)"),
    ] {
        for (status_stale, cached) in [(false, false), (true, false), (false, true)] {
            let ctx = context();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(440.0, 360.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let columns = super::project_row_columns(ui, locale, &[&project], status_stale);
                    project_row(ui, locale, &project, true, status_stale, cached, columns);
                },
            );
            let items = labels(&output);
            let fresh = !status_stale && !cached;
            for expected in [phase, step, eta, "24/120", "20.0 files/s", "42%"] {
                assert_eq!(items.iter().any(|label| label.contains(expected)), fresh, "{items:?}");
            }
            assert_eq!(items.iter().any(|label| label.contains(stale_label)), !fresh, "{items:?}");
        }
    }
}

#[test]
fn project_row_preserves_badge_width_and_full_identity_when_narrow() {
    let root = "/projects/a-very-long-parent-folder/Shared-worktree-project-with-a-long-name";
    let name = "Shared worktree project with a deliberately long display name";
    let project = json!({
        "root":root,
        "project":name,
        "status":"paused",
        "root_available":true
    });
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        for width in [500.0, 300.0] {
            let ctx = context();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 180.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let columns = super::project_row_columns(ui, locale, &[&project], false);
                    project_row(ui, locale, &project, true, false, false, columns);
                },
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let bounds = |role, label: &str| {
                nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == role
                            && node.label().or_else(|| node.value()) == Some(label)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing accessible {label} at {width}pt / {locale:?}"))
            };
            let name_bounds = bounds(egui::accesskit::Role::Label, name);
            let path_bounds = bounds(egui::accesskit::Role::Label, root);
            let status_bounds = bounds(
                egui::accesskit::Role::Label,
                translations::text(locale, "Indexing paused"),
            );
            let open_label = format!("{} · {root}", translations::text(locale, "Open project"));
            let open_bounds = bounds(egui::accesskit::Role::Button, &open_label);
            let center_y = |bounds: egui::accesskit::Rect| (bounds.y0 + bounds.y1) / 2.0;
            assert!(
                status_bounds.y1 - status_bounds.y0 <= 28.0,
                "status badge must stay compact instead of wrapping vertically at {width}pt: {status_bounds:?}"
            );
            for rect in [name_bounds, path_bounds, status_bounds, open_bounds] {
                assert!(rect.x0 >= 0.0 && rect.x1 <= f64::from(width));
            }
            if width >= 500.0 {
                assert!(
                    (center_y(name_bounds) - center_y(status_bounds)).abs() <= 5.0
                        && (center_y(name_bounds) - center_y(open_bounds)).abs() <= 5.0
                );
            } else {
                assert!(
                    (center_y(name_bounds) - center_y(path_bounds)).abs() <= 5.0
                        && (center_y(status_bounds) - center_y(open_bounds)).abs() <= 5.0
                        && center_y(status_bounds) > center_y(name_bounds),
                    "narrow rows should stack identity then status/action: {name_bounds:?}, {path_bounds:?}, {status_bounds:?}, {open_bounds:?}"
                );
            }
        }
    }
}

#[test]
fn project_row_localizes_gpu_wait_without_duplicate_detail_line() {
    let projects = [
        json!({"root":"/projects/gpu","project":"GPU","status":"waiting","waiting":true,"waiting_reason":"GPU busy","root_available":true}),
        json!({"root":"/projects/custom","project":"Custom","status":"waiting","waiting":true,"waiting_reason":"custom backend wait","root_available":true}),
        json!({"root":"/projects/error","project":"Error","status":"error","last_error":"index failed","root_available":true}),
    ];
    let locale = settings::Locale::Czech;
    let ctx = context();
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 360.0),
            )),
            ..Default::default()
        },
        |ui| {
            let columns = super::project_row_columns(
                ui,
                locale,
                &projects.iter().collect::<Vec<_>>(),
                false,
            );
            for project in &projects {
                project_row(ui, locale, project, false, false, false, columns);
            }
        },
    );
    let labels = labels(&output);
    assert!(labels.contains(&"Indexování čeká"));
    assert!(!labels.iter().any(|label| label.contains("GPU busy")));
    assert!(labels.iter().any(|label| label.contains("custom backend wait")));
    assert!(labels.iter().any(|label| label.contains("index failed")));
}

#[test]
fn project_rows_align_path_status_and_open_columns_across_statuses() {
    let projects = [
        json!({"root":"/projects/alpha","project":"Alpha","status":"ready","is_worktree":false,"root_available":true}),
        json!({"root":"/worktrees/beta","project":"Beta","status":"waiting","is_worktree":true,"waiting_reason":"Queued for worker execution","root_available":true}),
        json!({"root":"/projects/gamma","project":"Gamma","status":"paused","is_worktree":false,"root_available":true}),
    ];
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        let ctx = context();
        let width = 1200.0;
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, 420.0),
                )),
                ..Default::default()
            },
            |ui| {
                let columns = super::project_row_columns(
                    ui,
                    locale,
                    &projects.iter().collect::<Vec<_>>(),
                    false,
                );
                for project in &projects {
                    project_row(ui, locale, project, true, false, false, columns);
                }
            },
        );
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let bounds = |label: &str| {
            nodes
                .iter()
                .find(|(_, node)| node.label() == Some(label) || node.value() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label} at {locale:?}"))
        };
        let rows = [
            ("Alpha", "/projects/alpha", "Indexed"),
            ("Beta", "/worktrees/beta", "Indexing waiting"),
            ("Gamma", "/projects/gamma", "Indexing paused"),
        ];
        let mut path_x: Option<f64> = None;
        let mut status_x: Option<f64> = None;
        let mut open_x: Option<f64> = None;
        for (name, root, status_label) in rows {
            let path = bounds(root);
            let status = bounds(translations::text(locale, status_label));
            let open = bounds(&format!("{} · {root}", translations::text(locale, "Open project")));
            for (slot, x) in [
                (&mut path_x, path.x0),
                (&mut status_x, status.x0),
                (&mut open_x, open.x0),
            ] {
                if let Some(expected) = *slot {
                    assert!((expected - x).abs() <= 1.0, "{name} column drift at {locale:?}: {expected} vs {x}");
                } else {
                    *slot = Some(x);
                }
            }
            assert!(status.x1 <= open.x0 && status.y1 - status.y0 <= 24.0,
                "status overlaps the action or wraps at {locale:?}: {status:?} {open:?}");
        }
    }
}

#[test]
fn collapsed_project_status_counts_stay_readable_at_compact_and_wide_widths() {
    let status_counts = std::collections::BTreeMap::from([
        (("Indexing paused", "warning"), 1),
        (("Indexing waiting", "warning"), 1),
    ]);
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        for width in [800.0, 1600.0] {
            let ctx = context();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    if width == 800.0 {
                        ui.allocate_ui_with_layout(
                            egui::vec2(20.0, 60.0),
                            egui::Layout::top_down(egui::Align::Min),
                            |ui| super::project_group_status_summary(ui, locale, &status_counts),
                        );
                    } else {
                        super::project_group_status_summary(ui, locale, &status_counts);
                    }
                },
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for (status, count) in [("Indexing paused", 1), ("Indexing waiting", 1)] {
                let expected = translations::status_count(locale, status, count);
                let bounds = nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Label
                            && node.label().or_else(|| node.value()) == Some(expected.as_str())
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing {expected} at {width}pt / {locale:?}"));
                assert!(
                    bounds.x1 - bounds.x0 >= 70.0,
                    "status count must not collapse into a narrow vertical strip at {width}pt / {locale:?}: {bounds:?}"
                );
                assert!(
                    bounds.y1 - bounds.y0 <= 28.0,
                    "status count must wrap as a whole compact chip at {width}pt / {locale:?}: {bounds:?}"
                );
            }
        }
    }
}

#[test]
fn global_project_drilldown_keeps_duplicate_names_distinct_and_preserves_drafts() {
    let mut app = app(observed());
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");
    click(&mut app, &ctx, "Open project · /archive/atlas-b", 0);
    assert_eq!(app.repo, "/archive/atlas-b");
    assert_eq!(app.current(), "Overview");
    assert_eq!(app.operations[0].conflict_scope, "/archive/atlas-b");

    let mut app = self::app(observed());
    let receipt = json!({"success":true,"file_revision":"revision-1","plan":{"id":"plan-global","title":"Original","description":"","tasks":{}}});
    let mut draft = PlanDraft::from_response(&receipt, "plan-global", "").unwrap();
    draft
        .edited
        .insert("title".into(), json!("Keep this draft"));
    app.parked_plan_drafts.push_back(draft);
    let ctx = context();
    open_panel(&mut app, &ctx, "Projects");
    click(&mut app, &ctx, "Open project · /archive/atlas-b", 0);
    assert!(app.repo.is_empty());
    assert!(app.drafts.pending.is_some());
    assert_eq!(app.parked_plan_drafts[0].edited["title"], "Keep this draft");
    assert!(app.operations.is_empty());
}

#[test]
fn recent_request_link_opens_exact_retained_trace_and_restores_focus() {
    let mut snapshot = observed();
    snapshot["observability"]["recent_http"][1]["debug_trace_id"] = json!("0123456789abcdef0123456789abcdef");
    let mut app = app(snapshot);
    // Keep this synthetic navigation focused on route history; the fixture's
    // nonexistent install path must not open the first-run installation modal.
    app.installation_prompted = true;
    app.trace_request_id = "previous-request".into();
    app.trace_kind = "unrelated-kind".into();
    app.trace_query = "unrelated-query".into();
    let ctx = context();
    open_panel(&mut app, &ctx, "Requests");
    click(
        &mut app,
        &ctx,
        "Find request trace · 0123456789abcdef0123456789abcdef",
        0,
    );
    assert_eq!(app.current(), "Trace index");
    assert_eq!(app.entity, "0123456789abcdef0123456789abcdef");
    assert!(app.repo.is_empty());

    let _ = frame(
        &mut app,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![egui::Event::Key {
            key: egui::Key::ArrowLeft,
            physical_key: Some(egui::Key::ArrowLeft),
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::ALT,
        }],
        true,
    );
    assert_eq!(app.current(), "Overview");
    let returned = frame(
        &mut app,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        true,
    );
    let tree = returned.platform_output.accesskit_update.unwrap();
    let focused = tree
        .nodes
        .iter()
        .find(|(id, _)| *id == tree.focus)
        .map(|(_, node)| node)
        .expect("focus returns to the selected recent request");
    assert_eq!(
        focused.label(),
        Some("Find request trace · 0123456789abcdef0123456789abcdef")
    );
}

#[test]
fn overview_request_restore_preserves_text_edit_and_replaces_back_button_focus() {
    let ctx = context();
    let mut text = String::new();
    let mut text_id = None;
    crate::run_ui_frame(
        &ctx,
        egui::RawInput::default(),
        |ui| {
            let response = ui
                .add(egui::TextEdit::singleline(&mut text).id_source("restore_focus_text"));
            response.request_focus();
            text_id = Some(response.id);
            let button = ui.button("Request trace");
            restore_overview_button(&button, true, Some(&ctx));
        },
    );
    assert!(overview_text_edit_focused(&ctx));
    assert_eq!(ctx.memory(|memory| memory.focused()), text_id);

    let ctx = context();
    let mut target_id = None;
    crate::run_ui_frame(
        &ctx,
        egui::RawInput::default(),
        |ui| {
            let back = ui.button("Back");
            back.request_focus();
            let target = ui.button("Request trace");
            restore_overview_button(&target, true, Some(&ctx));
            target_id = Some(target.id);
        },
    );
    assert_eq!(ctx.memory(|memory| memory.focused()), target_id);
}

#[test]
fn deferred_overview_restore_ignores_alt_left_and_drops_on_new_input() {
    for (events, expected) in [
        (vec![], false),
        (
            vec![egui::Event::Key {
                key: egui::Key::ArrowLeft,
                physical_key: Some(egui::Key::ArrowLeft),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::ALT,
            }],
            false,
        ),
        (
            vec![egui::Event::Key {
                key: egui::Key::Tab,
                physical_key: Some(egui::Key::Tab),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
            true,
        ),
        (vec![egui::Event::Text("query".into())], true),
        (
            vec![egui::Event::PointerButton {
                pos: egui::pos2(10.0, 10.0),
                button: egui::PointerButton::Primary,
                pressed: true,
                modifiers: egui::Modifiers::NONE,
            }],
            true,
        ),
        (
            vec![egui::Event::MouseWheel {
                unit: egui::MouseWheelUnit::Point,
                delta: egui::vec2(0.0, -8.0),
                phase: egui::TouchPhase::Move,
                source: egui::MouseWheelSource::Wheel,
                modifiers: egui::Modifiers::NONE,
            }],
            true,
        ),
    ] {
        let ctx = context();
        let mut interrupted = false;
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                events,
                ..Default::default()
            },
            |_| interrupted = overview_restore_interrupted(&ctx),
        );
        assert_eq!(interrupted, expected);
    }

    let ctx = context();
    let mut back_id = None;
    let mut interrupted = true;
    crate::run_ui_frame(
        &ctx,
        egui::RawInput::default(),
        |ui| {
            let back = ui.button("Back");
            back.request_focus();
            back_id = Some(back.id);
            interrupted = overview_restore_interrupted(&ctx);
        },
    );
    assert_eq!(ctx.memory(|memory| memory.focused()), back_id);
    assert!(!interrupted, "existing Back focus must not cancel row restoration");
}

#[test]
fn aggregate_primary_action_and_counts_fit_both_native_window_sizes_without_fetches() {
    for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
        let mut snapshot = observed();
        snapshot["overview_resident_models"] = json!({
            "success": true, "loaded_models": ["resident-qwen"]
        });
        snapshot["observability"]["enabled"] = json!(true);
        snapshot["observability"]["scope"] = json!("window");
        snapshot["observability"]["window_days"] = json!(7);
        snapshot["observability"]["metrics_period"] = json!("stale process period");
        snapshot["observability"]["by_model"] = json!([{"model":"used-llama","calls":7}]);
        snapshot["observability"]["inference_events"] = json!(7);
        snapshot["observability"]["active_request_count"] = json!(0);
        snapshot["observability"]["active_requests"] = json!([]);
        snapshot["scheduler"]["inflight"] = json!(0);
        snapshot["scheduler"]["inflight_jobs"] = json!([]);
        snapshot["scheduler"]["pending_jobs_total"] = json!(0);
        snapshot["scheduler"]["pending_jobs"] = json!([]);
        let mut app = app(snapshot);
        let ctx = context();
        let _ = frame(&mut app, &ctx, size, vec![], true);
        let output = frame(&mut app, &ctx, size, vec![], true);
        assert!(labels(&output).contains(&"Models used · calls in period · used-llama · 7 · Last 7 days"));
        for expected in [
            "Main loaded models · resident-qwen",
            "Models used · calls in period · used-llama · 7 · Last 7 days",
            "View all requests",
            "Active requests · 0",
            "Running jobs · 0",
            "Queued jobs · 0",
        ] {
            let bounds = output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label().or_else(|| node.value()) == Some(expected)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {expected}"));
            assert!(
                bounds.x0 >= 0.0
                    && bounds.x1 <= f64::from(size.x)
                    && bounds.y0 >= 0.0
                    && bounds.y1 <= f64::from(size.y),
                "{expected} outside {size:?}: {bounds:?}"
            );
        }
        assert!(
            output.platform_output.accesskit_update.as_ref().unwrap().nodes.iter().any(
                |(_, node)| node.role() == egui::accesskit::Role::Button
                    && node.label().or_else(|| node.value()) == Some("Browse projects")
            ),
            "Browse projects must remain reachable from the Overview"
        );
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        let metric_bounds = |label: &str| {
            update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label().or_else(|| node.value()) == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        let requests = metric_bounds("Queued jobs · 0");
        let models = metric_bounds("Main loaded models · resident-qwen");
        let active = metric_bounds("Active requests · 0");
        assert!(active.x1 < requests.x0);
        if size.x >= 1200.0 {
            assert!((models.y0 - requests.y0).abs() <= 1.0 && models.x0 >= requests.x1);
            let usage = metric_bounds("Models used · calls in period · used-llama · 7 · Last 7 days");
            assert!(usage.y0 >= models.y1 && (usage.x0 - models.x0).abs() <= 1.0);
        } else {
            assert!(models.y0 >= requests.y1 && models.y0 - requests.y1 <= 10.0);
            assert!((active.x0 - models.x0).abs() <= 1.0);
        }
        let section_bounds = |label: &str| {
            update
                .nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        let title = section_bounds("Current work");
        let zero = section_bounds("No API or scheduler work reported");
        assert!(
            ((title.y0 + title.y1) / 2.0 - (zero.y0 + zero.y1) / 2.0).abs() <= 6.0,
            "Known API/scheduler zero with background unknown should sit beside Current work title: {title:?}, {zero:?}"
        );
        assert!(
            output.shapes.iter().any(|clipped| match &clipped.shape {
                egui::Shape::Text(text) if text.galley.text() == "Select project…" => clipped
                    .clip_rect
                    .contains_rect(egui::Rect::from_min_size(text.pos, text.galley.size())),
                _ => false,
            }),
            "Toolbar project picker must be painted inside its actual clip"
        );
        assert!(!labels(&output).contains(&"Choose project"));
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
}

#[test]
fn populated_czech_light_overview_keeps_work_and_model_summary_visible_at_both_widths() {
    let locale = settings::Locale::Czech;
    let request_action = crate::views::requests::known_request_action_label(
        locale,
        "local_ai_repo",
    )
    .expect("the known repository action has a Czech human label");
    let expected_request_row = format!("codex · {request_action}");
    for size in [egui::vec2(800.0, 600.0), egui::vec2(1200.0, 760.0)] {
        let mut snapshot = observed();
        snapshot["overview_resident_models"] = json!({
            "success": true, "loaded_models": ["resident-qwen"]
        });
        snapshot["observability"]["enabled"] = json!(true);
        snapshot["observability"]["scope"] = json!("window");
        snapshot["observability"]["window_days"] = json!(7);
        snapshot["observability"]["by_model"] = json!([{"model":"used-llama","calls":7}]);
        snapshot["observability"]["inference_events"] = json!(7);
        snapshot["observability"]["active_request_count"] = json!(1);
        snapshot["observability"]["active_requests"] = json!([{
            "request_id":"req-czech-exact-1", "action":"local_ai_repo",
            "agent":"codex", "age_ms":3200
        }]);
        snapshot["scheduler"]["inflight"] = json!(1);
        snapshot["scheduler"]["inflight_jobs"] = json!([{
            "job_id":"running-czech-1", "state":"running", "source":"codex",
            "model":"qwen-local", "wait_ms":1250, "service_ms":9800
        }]);
        snapshot["scheduler"]["pending_jobs_total"] = json!(1);
        snapshot["scheduler"]["pending_jobs"] = json!([{
            "job_id":"queued-czech-1", "state":"queued", "source":"opencode",
            "model":"llama-local", "wait_ms":2400, "wait_reason":"gpu-reservation"
        }]);

        let mut app = app(snapshot);
        app.locale = locale;
        app.appearance = settings::Appearance::Light;
        let ctx = context();
        ctx.set_theme(app.appearance.preference());
        assert!(
            !ctx.style_of(egui::Theme::Light).visuals.dark_mode,
            "fixture must render the light theme"
        );

        let _ = frame(&mut app, &ctx, size, vec![], true);
        let output = frame(&mut app, &ctx, size, vec![], true);
        assert!(!ctx.style_of(egui::Theme::Light).visuals.dark_mode);
        let visible = labels(&output);
        let period = translations::text(locale, "Last {} days").replace("{}", "7");
        let expected_models_used = format!(
            "{} · used-llama · 7 · {period}",
            translations::text(locale, "Models used · calls in period")
        );
        for expected in [
            "Zobrazit všechny požadavky",
            translations::text(locale, "Browse projects"),
            translations::text(locale, "Active requests"),
            translations::text(locale, "Running jobs"),
            translations::text(locale, "Queued jobs"),
        ] {
            assert!(
                visible.contains(&expected),
                "Missing Czech Overview label {expected:?}: {visible:?}"
            );
        }
        for expected in [
            format!("{} · 1", translations::text(locale, "Active requests")),
            format!("{} · 1", translations::text(locale, "Running jobs")),
            format!("{} · 1", translations::text(locale, "Queued jobs")),
            format!("{} · resident-qwen", translations::text(locale, "Main loaded models")),
            expected_models_used.clone(),
            expected_request_row.clone(),
        ] {
            assert!(
                visible.contains(&expected.as_str()),
                "Missing populated Czech Overview value {expected:?}: {visible:?}"
            );
        }
        assert!(
            !visible.iter().any(|label| label.contains("local_ai_repo")),
            "Known internal action keys stay hidden in the ordinary Overview row"
        );
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        for expected in [
            format!("{} · 1", translations::text(locale, "Active requests")),
            format!("{} · 1", translations::text(locale, "Running jobs")),
            format!("{} · 1", translations::text(locale, "Queued jobs")),
            format!("{} · resident-qwen", translations::text(locale, "Main loaded models")),
            expected_models_used,
        ] {
            let bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label().or_else(|| node.value()) == Some(expected.as_str())
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing visible metric {expected:?}"));
            assert!(
                bounds.x0 >= 0.0
                    && bounds.x1 <= f64::from(size.x)
                    && bounds.y0 >= 0.0
                    && bounds.y1 <= f64::from(size.y),
                "{expected:?} clipped at {size:?}: {bounds:?}"
            );
        }
        assert!(
            app.operations.is_empty(),
            "Rendering the populated overview must not fetch extra data"
        );
        assert!(app.pending.is_none());
        if size.x > 1000.0 {
            click_in_row(
                &mut app,
                &ctx,
                translations::text(locale, "API request"),
                translations::text(locale, "Find trace"),
            );
            assert_eq!(app.current(), "Trace index");
            assert_eq!(app.trace_request_id, "req-czech-exact-1");
        }
    }
}


#[test]
fn savings_incomplete_reason_distinguishes_missing_channels_and_boundary() {
    let missing_channels = "USD range unavailable: incomplete input/output accounting.";
    let missing_boundary = "Some accounting records may be missing.";
    let unknown = "Savings estimate unavailable; reason unknown.";
    let mut scenario = json!({"status":"incomplete","recorded_accounting":{"unavailable_reasons":["pricing_incomplete"]}});
    assert_eq!(savings_unavailable_notes(&scenario, false), vec![missing_channels]);
    assert_eq!(savings_unavailable_notes(&scenario, true), vec![missing_channels, missing_boundary]);
    scenario["recorded_accounting"]["unavailable_reasons"] = json!(["accounting_boundary_incomplete"]);
    assert_eq!(savings_unavailable_notes(&scenario, false), vec![missing_boundary]);
    scenario["recorded_accounting"]["unavailable_reasons"] = json!(["future_unknown_reason"]);
    assert_eq!(savings_unavailable_notes(&scenario, false), vec![unknown]);
    assert_ne!(translations::text(settings::Locale::Czech, missing_channels), missing_channels);
    assert_ne!(translations::text(settings::Locale::Czech, unknown), unknown);
    scenario["status"] = json!("available");
    assert!(savings_unavailable_notes(&scenario, false).is_empty());
}

#[test]
fn overview_missing_channel_counters_does_not_invent_complete_usd_range() {
    let mut data = observed();
    let obs = &mut data["observability"];
    obs["accounting_boundary_incomplete"] = json!(false);
    obs["pricing_profiles"] = json!({"selected":{"name":"Selected profile","input":10.0,"output":20.0,"cache_read":30.0}});
    obs["cloud_usage_scenario"] = json!({"status":"incomplete","interpretation":"modeled_not_measured",
        "estimated_tokens":{"agent_output":500,"cache_read":2000,"repository_slice":1200},
        "recorded_accounting":{"status":"unavailable","unavailable_reasons":["pricing_incomplete"]}});
    let mut app = app(data);
    app.selected_pricing_profile = "selected".into();
    let ctx = context();
    open_panel(&mut app, &ctx, "Usage & estimates");
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1200.0), vec![], false);
    let visible = labels(&output);
    assert!(visible.contains(&"USD range unavailable: incomplete input/output accounting."));
    assert!(!visible.contains(&"Some accounting records may be missing."));
    assert!(visible.contains(&"+2000"), "known modeled cache tokens remain visible");
    assert!(visible.iter().all(|label| !label.contains('$')), "no complete USD range from incomplete channels");
}
