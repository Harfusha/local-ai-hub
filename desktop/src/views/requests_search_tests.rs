use super::super::super::*;
use super::{trace_content_label, TRACE_ACTION_FILTER_HELP, TRACE_SEARCH_SCOPE_NOTICE};

#[test]
fn trace_filter_scope_notice_is_compact_and_precedes_paging() {
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("selected request ID"));
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("before paging"));
    assert!(!TRACE_SEARCH_SCOPE_NOTICE.contains("full retained set"));
    assert_eq!(
        super::translations::text(crate::settings::Locale::Czech, TRACE_ACTION_FILTER_HELP),
        "Akce se porovnává přesně; HTTP stopy používají cestu požadavku."
    );
}

#[test]
fn trace_content_choices_name_all_supported_fields() {
    assert_eq!(
        trace_content_label("request", crate::settings::Locale::English),
        "Request input"
    );
    assert_eq!(
        trace_content_label("effective_payload", crate::settings::Locale::English),
        "Effective input"
    );
    assert_eq!(
        trace_content_label("output", crate::settings::Locale::English),
        "Operation output"
    );
    assert_eq!(
        trace_content_label("response", crate::settings::Locale::English),
        "Response output"
    );
    assert_eq!(
        trace_content_label("event:42", crate::settings::Locale::English),
        "Event payload"
    );
    assert_eq!(
        trace_content_label("unknown", crate::settings::Locale::English),
        "Unknown field"
    );
}

#[test]
fn choosing_trace_output_resets_only_content_offset() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (page, view) = view_destination("Trace index").unwrap();
    assert!(app.navigate(page, view));
    app.shell.expanded_actions = true;
    app.entity = "trace_selected".into();
    app.trace_content_offset = 100;
    app.trace_cursor = 7;
    let frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1800.0, 1800.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.requests(ui, &ctx),
        )
    };
    let find = |output: &egui::FullOutput, name: &str| {
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        let node = update
            .nodes
            .iter()
            .find(|(_, n)| n.label() == Some(name) || n.value() == Some(name))
            .and_then(|(_, n)| n.bounds())
            .unwrap_or_else(|| panic!("missing {name}"));
        egui::pos2(
            ((node.x0 + node.x1) / 2.0) as f32,
            ((node.y0 + node.y1) / 2.0) as f32,
        )
    };
    let click = |app: &mut Desktop, pos| {
        for pressed in [true, false] {
            let _ = frame(
                app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
    };
    let _ = frame(&mut app, vec![]);
    let initial = frame(&mut app, vec![]);
    click(&mut app, find(&initial, "Request input"));
    let menu = frame(&mut app, vec![]);
    click(&mut app, find(&menu, "Operation output"));
    assert_eq!(app.trace_content_field, "output");
    assert_eq!(app.trace_content_offset, 0);
    assert_eq!(app.trace_cursor, 7);
    assert_eq!(app.entity, "trace_selected");
}

#[test]
fn trace_inventory_keeps_common_actions_visible_and_technical_tools_in_the_workspace() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    (app.page, app.view) = view_destination("Trace index").unwrap();
    let frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 1000.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.requests(ui, &ctx),
        )
    };
    let labels = |output: egui::FullOutput| {
        output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect::<Vec<_>>()
    };
    let _ = frame(&mut app, vec![]);
    let inventory = labels(frame(&mut app, vec![]));
    for label in [
        "All traces",
        "Running",
        "Failed",
        "Trace tools",
        "Telemetry settings",
        "Filters",
    ] {
        assert!(
            inventory.iter().any(|value| value == label),
            "Missing {label}"
        );
    }
    for label in [
        "Open trace",
        "After sequence",
        "Before sequence (0 = unset)",
        "Read stored content page",
        "Export redacted trace page",
    ] {
        assert!(
            !inventory.iter().any(|value| value == label),
            "Technical control leaked into inventory: {label}"
        );
    }
    let tools = frame(&mut app, vec![]);
    let bounds = tools
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .iter()
        .find(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Trace tools")
        })
        .and_then(|(_, node)| node.bounds())
        .expect("Trace tools disclosure should be available");
    let pos = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
    }
    let advanced = labels(frame(&mut app, vec![]));
    for label in [
        "Open trace",
        "After sequence",
        "Before sequence (0 = unset)",
        "Read stored content page",
        "Export redacted trace page",
    ] {
        assert!(
            advanced.iter().any(|value| value == label),
            "Missing advanced control: {label}"
        );
    }
}

#[test]
fn active_request_records_keep_exact_identity_and_report_age_instead_of_latency() {
    let id = "0123456789ab00000000000000000001";
    let row = json!({"request_id":id,"agent":"codex","action":"/api/reason","age_ms":4200});
    let snapshot = json!({"observability":{"active_requests":[row]}});
    let table = records::records("Active requests", &snapshot).unwrap();
    assert_eq!(table.columns, &["request_id", "agent", "action", "age_ms"]);
    assert_eq!(
        records::selection_id("Active requests", table.values[0]),
        Some(id)
    );
    assert_eq!(records::column_label("age_ms"), "Age (ms)");
}

#[test]
fn request_filters_have_no_duplicate_apply_action_beside_request_identity() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.telemetry_before = 100;
    app.telemetry_page_back = vec![0];
    let panel_id = egui::Id::unique(("request_history_panel", app.scope_id));
    ctx.data_mut(|data| data.insert_temp(panel_id, super::RequestPanel::Filters));
    app.snapshot_view = "Requests".into();
    app.snapshot = Some(json!({
        "success":true,
        "enabled":true,
        "timeline":[{"request_id":"request-100","action":"local_ai_repo","status_code":200}],
        "next_cursor":50,
        "has_more":true
    }));
    let frame = |app: &mut Desktop| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 1000.0),
                )),
                ..Default::default()
            },
            |ui| app.requests(ui, &ctx),
        )
    };
    let _ = frame(&mut app);
    let output = frame(&mut app);
    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
    let labels: Vec<_> = nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
        .collect();
    let bounds = |label| {
        nodes.iter().find_map(|(_, node)| {
            (node.label().or_else(|| node.value()) == Some(label))
                .then(|| node.bounds())
                .flatten()
        })
    };

    assert!(labels.iter().any(|label| label == "Newest requests"));
    assert!(labels.iter().any(|label| label == "Reset filters"));
    let control_bounds = |value| {
        nodes.iter().find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::ComboBox && node.value() == Some(value))
                .then(|| node.bounds())
                .flatten()
        })
    };
    let status_row = control_bounds("All HTTP statuses").expect("request status control bounds");
    let period_row = control_bounds("All loaded").expect("time period control bounds");
    assert!(
        (period_row.y0 - status_row.y0).abs() <= 1.0 && period_row.x0 > status_row.x1,
        "status and period should share a row without overlapping at 1200 px: {status_row:?} {period_row:?}"
    );
    assert!(!labels.iter().any(|label| {
        label == "All projects · Search and filters apply to this page."
    }));
    let summary_ctx = egui::Context::default();
    summary_ctx.enable_accesskit();
    let mut summary_app = Desktop::ready_for_test();
    summary_app.auto_probe = false;
    let (page, view) = view_destination("Requests").unwrap();
    assert!(summary_app.navigate(page, view));
    summary_app.snapshot_view = "Requests".into();
    summary_app.snapshot = Some(json!({
        "success":true,
        "enabled":true,
        "timeline":[{"request_id":"summary-row","action":"local_ai_repo","status_code":200}],
        "has_more":false
    }));
    let summary_output = crate::run_ui_frame(
        &summary_ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1200.0, 1000.0),
            )),
            ..Default::default()
        },
        |ui| summary_app.render_ui(ui),
    );
    let summary_update = summary_output
        .platform_output
        .accesskit_update
        .unwrap();
    let summary_labels: Vec<_> = summary_update
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
        .collect();
    assert!(summary_labels.iter().any(|label| label == "1 loaded · Across all projects"));
    assert!(!summary_labels.iter().any(|label| label == "1 loaded"));
    assert!(bounds("Model, project, agent and route").is_some());
    let first = bounds("Model contains").unwrap();
    for label in ["Project or path contains", "Agent contains", "Route or action contains"] {
        let field = bounds(label).unwrap();
        assert!((first.y0 - field.y0).abs() <= 1.0, "misaligned {label}");
    }
    assert!(bounds("Exact action").is_none());
    assert!(bounds("Selected request (click a row or enter its ID)").is_none());
    ctx.data_mut(|data| data.insert_temp(panel_id, super::RequestPanel::Options));
    let options = frame(&mut app).platform_output.accesskit_update.unwrap();
    let option_labels: Vec<_> = options.nodes.iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(option_labels.contains(&"Exact action"));
    assert!(option_labels.contains(&"Selected request (click a row or enter its ID)"));
    assert!(!option_labels.contains(&"Model contains"));
    assert!(
        !labels.iter().any(|label| label == "Apply request filters"),
        "Filtering is immediate on the loaded page; paging controls already return to newest: {labels:?}"
    );
}

#[test]
fn request_field_filters_intersect_and_reset_to_newest() {
    let mut app = Desktop::ready_for_test();
    app.request_fields.model = " QWEN ".into();
    app.request_fields.project = "alpha".into();
    app.request_fields.agent = "editor".into();
    app.request_fields.route = "/reason".into();
    assert_eq!(app.request_fields.active_count(), 4);
    {
        let matches = app.request_fields.predicate();
        let row = json!({"model":"qwen:7b","root":"/repo/Alpha","agent":"Editor A","route":"/api/reason"});
        assert!(matches(&row));
        assert!(matches(&json!({"model":"qwen","project":"Alpha","agent":"editor","action":"/api/reason"})));
        for field in ["model", "root", "agent", "route"] {
            let mut other = row.clone();
            other[field] = Value::Null;
            assert!(!matches(&other), "missing {field} matched");
        }
    }
    app.telemetry_page_older(500);
    app.reset_request_filters();
    assert_eq!(app.request_fields.active_count(), 0);
    assert_eq!(app.telemetry_before, 0);
    assert!(app.telemetry_page_back.is_empty());
    assert!(app.request_fields.predicate()(&json!({})));
    app.request_fields.model = "previous".into();
    app.select_failed_request_history();
    assert_eq!(app.request_status, "failed");
    assert_eq!(app.request_fields.active_count(), 0);
    app.request_fields.project = "old-project".into();
    app.reset_scope();
    assert_eq!(app.request_fields.active_count(), 0);
    assert_eq!(app.request_status, "all");
}

#[test]
fn clearing_request_search_on_first_page_reloads_unfiltered_history() {
    let ctx = egui::Context::default();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.filter = "older-request".into();
    app.snapshot_view = "Requests".into();
    app.snapshot = Some(json!({
        "success": true,
        "enabled": true,
        "timeline": [{"request_id":"older-request", "action":"/api/run"}],
        "has_more": false
    }));

    app.reset_request_history_controls(&ctx);

    assert!(app.filter.is_empty());
    assert_eq!(app.operations.len(), 1, "reset must fetch newest unfiltered history");
    assert!(app.latest_view_read.is_some());
}

#[test]
fn request_search_explains_history_and_page_filter_scopes() {
    for (locale, expected) in [
        (
            crate::settings::Locale::English,
            "Search covers retained history; other filters apply to the loaded page.",
        ),
        (
            crate::settings::Locale::Czech,
            "Hledání prochází uchovanou historií; ostatní filtry platí pro načtenou stránku.",
        ),
    ] {
        for view_name in ["Requests", "Telemetry history"] {
            for size in [egui::vec2(535.0, 900.0), egui::vec2(1200.0, 900.0)] {
                let ctx = egui::Context::default();
                ctx.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.locale = locale;
                let (page, view) = view_destination(view_name).unwrap();
                assert!(app.navigate(page, view));
                app.snapshot_view = view_name.into();
                app.snapshot = Some(json!({
                    "success": true,
                    "enabled": true,
                    "timeline": [],
                    "has_more": false
                }));
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    },
                    |ui| app.requests(ui, &ctx),
                );
                let labels: Vec<_> = output
                    .platform_output
                    .accesskit_update
                    .unwrap()
                    .nodes
                    .iter()
                    .filter_map(|(_, node)| {
                        node.label()
                            .or_else(|| node.value())
                            .map(str::to_owned)
                    })
                    .collect();
                assert!(
                    labels.iter().any(|label| label == expected),
                    "missing scope note on {view_name} at {size:?}: {labels:?}"
                );
            }
        }
    }
}

#[test]
fn request_search_debounce_coalesces_typing_and_keeps_scope() {
    let start = std::time::Instant::now();
    let mut pending = None;
    super::schedule_request_search(&mut pending, 7, 11, "q", start);
    assert!(!super::request_search_dispatch_due(
        &mut pending,
        7,
        11,
        "q",
        start + std::time::Duration::from_millis(249),
    ));

    let changed = start + std::time::Duration::from_millis(249);
    super::schedule_request_search(&mut pending, 7, 11, "qwen", changed);
    assert!(!super::request_search_dispatch_due(
        &mut pending,
        7,
        11,
        "qwen",
        start + std::time::Duration::from_millis(498),
    ));
    assert!(super::request_search_dispatch_due(
        &mut pending,
        7,
        11,
        "qwen",
        start + std::time::Duration::from_millis(499),
    ));
    // A due intent is not a dispatched request until submit admits it.
    assert!(super::request_search_dispatch_due(
        &mut pending, 7, 11, "qwen",
        start + std::time::Duration::from_millis(500),
    ));
    pending.as_mut().unwrap().dispatched_request = Some(42);
    assert!(!super::request_search_dispatch_due(
        &mut pending,
        7,
        11,
        "qwen",
        start + std::time::Duration::from_millis(600),
    ));
    assert!(!super::request_search_dispatch_due(
        &mut pending,
        8,
        11,
        "qwen",
        start + std::time::Duration::from_secs(2),
    ));
    assert!(pending.is_none(), "pending search must not cross repository scopes");
}

#[test]
fn request_search_loading_copy_is_localized() {
    assert_eq!(
        super::translations::text(
            crate::settings::Locale::English,
            "Updating search across retained history…",
        ),
        "Updating search across retained history…"
    );
    assert_eq!(
        super::translations::text(
            crate::settings::Locale::Czech,
            "Updating search across retained history…",
        ),
        "Aktualizuji hledání v uchované historii…"
    );
}

#[test]
fn due_request_search_dispatches_once_and_shows_waiting_state() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.filter = "qwen".into();
    app.snapshot_view = "Requests".into();
    app.snapshot = Some(json!({
        "success": true,
        "enabled": true,
        "timeline": [{"request_id":"qwen-request", "action":"/api/run"}],
        "has_more": false
    }));
    let pending_id = egui::Id::unique(("request_history_search_debounce", app.scope_id));
    ctx.data_mut(|data| {
        data.insert_temp(
            pending_id,
            super::PendingRequestSearch {
                scope_id: app.scope_id,
                view_id: app.view_id,
                query: "qwen".into(),
                changed_at: std::time::Instant::now() - std::time::Duration::from_millis(300),
                dispatched_request: None,
            },
        );
    });

    let first = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    let labels: Vec<_> = first
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
        .collect();
    assert_eq!(app.operations.len(), 1);
    assert!(labels.iter().any(|label| label == "Updating search across retained history…"));

    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    assert_eq!(app.operations.len(), 1, "same query must not dispatch twice");
}

fn stage_due_history_query(app: &mut Desktop, ctx: &egui::Context, query: &str) {
    app.filter = query.into();
    app.refilter();
    app.reset_telemetry_paging();
    app.fence_request_search_read();
    let pending_id = egui::Id::unique(("request_history_search_debounce", app.scope_id));
    let mut pending = None;
    super::schedule_request_search(
        &mut pending,
        app.scope_id,
        app.view_id,
        query,
        std::time::Instant::now() - std::time::Duration::from_millis(300),
    );
    ctx.data_mut(|data| data.insert_temp(pending_id, pending.unwrap()));
}

fn complete_history_query(app: &mut Desktop, id: u64, result: Result<Value, String>) {
    let scope_id = app.scope_id;
    let view_id = *app.operation_views.get(&id).unwrap();
    app.test_transport.as_mut().unwrap().remove(&id).unwrap()
        .send(crate::Completed {
            request_id: id,
            scope_id,
            view_id,
            label: "Requests".into(),
            result,
            probe: false,
            live: false,
        }).unwrap();
    app.receive();
}

#[test]
fn request_search_aba_waits_for_exact_old_read_and_dispatches_latest_once() {
    let ctx = egui::Context::default();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.filter = "alpha".into();
    app.refresh(&ctx);
    let old_a = app.next_request_id;

    stage_due_history_query(&mut app, &ctx, "beta");
    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    let old_b = app.next_request_id;
    assert_ne!(old_a, old_b);
    assert_eq!(app.operations.len(), 2);

    stage_due_history_query(&mut app, &ctx, "alpha");
    let fenced_id = app.next_request_id;
    for _ in 0..2 {
        let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
        assert_eq!(app.next_request_id, fenced_id);
        assert_eq!(app.operations.len(), 2);
    }
    complete_history_query(&mut app, old_b, Ok(json!({
        "success": true, "enabled": true, "timeline":[{"request_id":"stale-b"}]
    })));
    complete_history_query(&mut app, old_a, Ok(json!({
        "success": true, "enabled": true, "timeline":[{"request_id":"stale-a"}]
    })));
    assert!(app.snapshot.is_none());
    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    let new_a = app.next_request_id;
    assert_ne!(new_a, fenced_id);
    assert_eq!(app.operations.len(), 1);
    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    assert_eq!(app.next_request_id, new_a);
    complete_history_query(&mut app, new_a, Ok(json!({
        "success": true, "enabled": true, "timeline":[{"request_id":"fresh-a"}]
    })));
    assert_eq!(app.snapshot.as_ref().unwrap()["timeline"][0]["request_id"], "fresh-a");
    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    assert!(app.operations.is_empty());
    assert_eq!(app.next_request_id, new_a);
}

#[test]
fn explicit_history_refresh_consumes_pending_search_and_failure_does_not_retry() {
    let ctx = egui::Context::default();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    stage_due_history_query(&mut app, &ctx, "alpha");
    app.refresh(&ctx);
    let explicit = app.next_request_id;
    assert_eq!(app.operations.len(), 1);
    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    assert_eq!(app.next_request_id, explicit);
    complete_history_query(&mut app, explicit, Err("fixture read unavailable".into()));
    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    assert_eq!(app.next_request_id, explicit);
    assert!(app.operations.is_empty());
}

#[test]
fn request_history_search_intent_cannot_cross_view_roundtrip() {
    let ctx = egui::Context::default();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    stage_due_history_query(&mut app, &ctx, "alpha");
    let old_view = app.view_id;
    let (other_page, other_view) = view_destination("Telemetry history").unwrap();
    assert!(app.navigate(other_page, other_view));
    assert!(app.navigate(page, view));
    assert_ne!(app.view_id, old_view);
    assert_eq!(app.filter, "alpha");
    let before = app.next_request_id;
    let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    assert_eq!(app.next_request_id, before);
    let pending_id = egui::Id::unique(("request_history_search_debounce", app.scope_id));
    assert!(ctx.data(|data| data.get_temp::<super::PendingRequestSearch>(pending_id).is_none()));
    app.refresh(&ctx);
    assert_eq!(app.operations.len(), 1);
}

#[test]
fn request_search_change_rejects_late_response_for_previous_query() {
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.snapshot_view = "Requests".into();
    app.snapshot = Some(json!({
        "success": true,
        "timeline": [{"request_id":"current-results"}],
        "has_more": false
    }));
    let old_request_id = 41;
    let (sender, receiver) = std::sync::mpsc::channel();
    app.operations.push(crate::RunningOperation {
        request_id: old_request_id,
        scope_id: app.scope_id,
        key: "read:timeline_page".into(),
        conflict_scope: "read:timeline_page".into(),
        label: "Requests".into(),
        mutating: false,
        lifecycle_restart: false,
        receiver,
    });
    app.next_request_id = old_request_id;
    app.operation_views.insert(old_request_id, app.view_id);
    app.latest_view_read = Some((app.scope_id, app.view_id, old_request_id));

    app.fence_request_search_read();
    sender
        .send(crate::Completed {
            request_id: old_request_id,
            scope_id: app.scope_id,
            view_id: app.view_id,
            label: "Requests".into(),
            result: Ok(json!({
                "success": true,
                "timeline": [{"request_id":"stale-results"}],
                "has_more": false
            })),
            probe: false,
            live: false,
        })
        .unwrap();

    app.receive();

    assert_eq!(
        app.snapshot.as_ref().unwrap()["timeline"][0]["request_id"],
        "current-results"
    );
    assert_eq!(app.background_results.len(), 1, "stale receipt remains inspectable");
}

#[test]
fn async_job_error_state_refresh_button_reloads_inventory() {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    app.service = Some(true);
    app.repo = "/repo".into();
    let (page, view) = view_destination("Async jobs").unwrap();
    assert!(app.navigate(page, view));
    app.snapshot_view = "Async jobs".into();
    app.snapshot = Some(json!({"success": false, "error": "synthetic inventory failure"}));
    let render = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 900.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        )
    };
    let output = render(&mut app, vec![]);
    let tree = output.platform_output.accesskit_update.unwrap();
    let refresh = tree
        .nodes
        .iter()
        .find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button && node.label() == Some("Refresh")
        })
        .and_then(|(_, node)| node.bounds())
        .expect("error state exposes a refresh action");
    assert!(tree.nodes.iter().any(|(_, node)| {
        node.label()
            .or_else(|| node.value())
            .is_some_and(|text| text.contains("Inventory unavailable"))
    }), "error state should be visible in AccessKit: {:?}", tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect::<Vec<_>>());
    let pos = egui::pos2(
        ((refresh.x0 + refresh.x1) / 2.0) as f32,
        ((refresh.y0 + refresh.y1) / 2.0) as f32,
    );

    for pressed in [true, false] {
        let _ = render(
            &mut app,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
    }

    assert_eq!(app.operations.len(), 1);
    assert_eq!(app.operations[0].label, "Async jobs");
    assert_eq!(app.latest_view_read.map(|(_, _, id)| id), Some(app.operations[0].request_id));
}

#[test]
fn request_history_keeps_advanced_fields_out_of_the_default_view() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.snapshot_view = "Requests".into();
    app.snapshot = Some(json!({"enabled":true, "timeline":[], "has_more":false}));
    let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
    let labels: Vec<_> = nodes.iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(labels.contains(&"Model, project, agent and route"));
    assert!(labels.contains(&"Sorting, page size and ID"));
    assert!(!labels.contains(&"Reset filters"));
    assert!(!labels.contains(&"Exact action"));
    assert!(!labels.contains(&"Selected request (click a row or enter its ID)"));
    assert!(!labels.contains(&"Older requests"));

    app.request_status = "failed".into();
    let active = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    let active_labels: Vec<_> = active
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(active_labels.contains(&"Reset filters"));
}

#[test]
fn request_history_off_without_rows_prioritizes_privacy_and_settings() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.snapshot_view = "Requests".into();
    app.snapshot = Some(json!({"enabled":false, "timeline":[]}));
    let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.requests(ui, &ctx));
    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
    let labels: Vec<_> = nodes.iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(labels.contains(&"Open telemetry settings"));
    assert!(labels.iter().any(|label| label.contains("sensitive data")));
    assert!(!labels.contains(&"Request status"));
    assert!(!labels.contains(&"Reset filters"));
    assert!(app.operations.is_empty());
}

#[test]
fn request_time_filter_distinguishes_supported_and_unknown_periods_in_both_locales() {
    use crate::settings::Locale;

    for (locale, period, expected) in [
        (Locale::English, "3600", "Last hour"),
        (Locale::English, "60", "Unknown period"),
        (Locale::Czech, "3600", "Poslední hodina"),
        (Locale::Czech, "60", "Neznámé období"),
    ] {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.locale = locale;
        let (page, view) = view_destination("Requests").unwrap();
        assert!(app.navigate(page, view));
        app.request_period = period.into();

        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            app.requests(ui, &ctx);
        });
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        assert!(nodes.iter().any(|(_, node)| {
            node.role() == egui::Role::ComboBox && node.value() == Some(expected)
        }));
        assert_eq!(app.request_period, period);
    }
}

#[test]
fn active_and_historical_request_details_open_exact_traces_despite_previous_filters() {
    for source in ["Active requests", "Requests"] {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.installation_open = false;
        app.installation_error = None;
        app.install.root = PathBuf::from("/nonexistent-request-link-test-installation");
        app.repo = "/an-unrelated-selected-project".into();
        let (page, view) = view_destination("Trace index").unwrap();
        assert!(app.navigate(page, view));
        app.trace_kind = "async_job".into();
        app.trace_state = "failed".into();
        app.trace_action = "different action".into();
        app.trace_query = "previous query".into();
        app.trace_min_ms = 90_000;
        app.trace_offset = 100;
        app.trace_sort = "oldest".into();
        app.trace_cursor = 40;
        app.trace_before = 70;
        app.trace_content_offset = 512;
        app.entity = "previous_trace".into();
        let (page, view) = view_destination(source).unwrap();
        assert!(app.navigate(page, view));
        let request_id = "0123456789ab00000000000000000002";
        let row = json!({"request_id":request_id,"action":"/api/reason","age_ms":4200});
        app.snapshot_view = source.into();
        app.snapshot = Some(if source == "Active requests" {
            json!({"success":true,"observability":{"active_requests":[row],"active_request_count":1}})
        } else {
            json!({"success":true,"timeline":[row]})
        });
        app.record_detail = Some(row);
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let expected_trace_action = super::translations::text(
            app.locale,
            "Search trace events for request {}",
        )
        .replace("{}", request_id);
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(expected_trace_action.as_str())
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing exact request trace action in {source}"));
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        assert_eq!(app.current(), "Trace index");
        assert_eq!(app.trace_request_id, request_id);
        assert!(app.trace_kind.is_empty());
        assert!(app.trace_state.is_empty());
        assert!(app.trace_action.is_empty());
        assert!(app.trace_query.is_empty());
        assert_eq!(app.trace_min_ms, 0);
        assert_eq!(app.trace_offset, 0);
        assert_eq!(app.trace_cursor, 0);
        assert_eq!(app.trace_before, 0);
        assert_eq!(app.trace_content_offset, 0);
        assert_eq!(app.trace_sort, "newest");
        assert!(app.entity.is_empty());
        assert!(app.record_detail.is_none());
    }
}

#[test]
fn retained_structured_unknown_outcomes_are_never_presented_as_success_or_failure() {
    for success in [true, false] {
        let result = Ok(json!({"success":success,"outcome_unknown":true}));
        assert_eq!(super::retained_result_outcome(&result), "Outcome unknown");
        assert!(super::retained_result_summary(&result).contains("could not be confirmed"));
    }
}

#[test]
fn reading_stored_trace_content_still_requires_explicit_confirmation() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (page, view) = view_destination("Trace index").unwrap();
    assert!(app.navigate(page, view));
    app.shell.expanded_actions = true;
    app.entity = "trace_selected".into();

    let render = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1800.0, 1200.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.requests(ui, &ctx),
        )
    };
    let initial = render(&mut app, vec![]);
    let update = initial.platform_output.accesskit_update.as_ref().unwrap();
    let bounds = update
        .nodes
        .iter()
        .find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Read stored content page"))
            .then(|| node.bounds().unwrap())
        })
        .expect("Stored content read action should be available");
    let pos = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = render(
            &mut app,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
    }
    assert_eq!(
        app.pending.as_ref().map(|pending| pending.label.as_str()),
        Some("Read sensitive locally retained content")
    );
    assert!(app.operations.is_empty(), "Read must wait for confirmation");
}

#[test]
fn request_action_choices_count_exact_actions_on_the_current_records_page() {
    let snapshot = json!({
        "timeline": [
            {"action": "/api/reason"},
            {"action": "/api/status"},
            {"action": "/api/reason"},
            {"action": ""},
        ],
        "unrelated": [{"action": "/api/ignored"}],
    });
    let (total, counts) = super::request_action_counts(&snapshot);

    assert_eq!(total, 4);
    assert_eq!(
        counts.keys().map(String::as_str).collect::<Vec<_>>(),
        ["/api/reason", "/api/status"]
    );
    assert_eq!(counts.get("/api/reason"), Some(&2));
    assert_eq!(counts.get("/api/status"), Some(&1));
    assert!(!counts.contains_key("/api/ignored"));
}

#[test]
fn next_trace_page_advances_offset_and_dispatches_trace_page_read() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    let (page, view) = view_destination("Trace index").unwrap();
    assert!(app.navigate(page, view));
    app.snapshot_view = "Trace index".into();
    app.snapshot = Some(json!({"total": 250, "traces": []}));
    let frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1800.0, 1800.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.requests(ui, &ctx),
        )
    };
    let find = |output: &egui::FullOutput, name: &str| {
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        let node = update
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some(name) || node.value() == Some(name))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("missing {name}"));
        egui::pos2(
            ((node.x0 + node.x1) / 2.0) as f32,
            ((node.y0 + node.y1) / 2.0) as f32,
        )
    };
    let _ = frame(&mut app, vec![]);
    let initial = frame(&mut app, vec![]);
    let pos = find(&initial, "Next trace page");
    for pressed in [true, false] {
        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
    }

    assert_eq!(app.trace_offset, 100);
    let key = app.operations.last().map(|operation| operation.key.as_str()).unwrap();
    assert!(key.starts_with("trace_page:"));
    assert!(key.contains("\"offset\":100"));
    assert_eq!(app.test_transport.as_ref().unwrap().len(), 1);
}

#[test]
fn recovery_journal_action_normalization_matches_bridge_limits() {
    assert_eq!(super::canonical_recovery_journal_action("  preprocess_workspace \t"), Some("preprocess_workspace"));
    assert_eq!(super::canonical_recovery_journal_action("\u{001c} \n\u{001f}"), Some(""));
    assert_eq!(super::canonical_recovery_journal_action("bad\0action"), None);
    let at_cap = "ž".repeat(128);
    assert_eq!(super::canonical_recovery_journal_action(&at_cap), Some(at_cap.as_str()));
    assert_eq!(super::canonical_recovery_journal_action(&"ž".repeat(129)), None);
}

fn recovery_journal_frame(app: &mut Desktop, ctx: &egui::Context, events: Vec<egui::Event>) -> egui::FullOutput {
    crate::run_ui_frame(ctx, egui::RawInput {
        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1200.0, 800.0))),
        events,
        ..Default::default()
    }, |ui| app.requests(ui, ctx))
}

fn click_recovery_journal_button(app: &mut Desktop, ctx: &egui::Context, label: &str) {
    // AccessKit updates are incremental; find the control in the current frame.
    let output = recovery_journal_frame(app, ctx, vec![]);
    let update = output.platform_output.accesskit_update.expect("AccessKit fixture");
    let bounds = update.nodes.iter().find_map(|(_, node)| {
        (node.role() == egui::accesskit::Role::Button && node.label() == Some(label))
            .then(|| node.bounds()).flatten()
    }).expect("journal button present");
    let pos = egui::pos2(((bounds.x0+bounds.x1)/2.0) as f32, ((bounds.y0+bounds.y1)/2.0) as f32);
    for pressed in [true, false] {
        let _ = recovery_journal_frame(app, ctx, vec![
            egui::Event::PointerMoved(pos),
            egui::Event::PointerButton { pos, button: egui::PointerButton::Primary, pressed,
                modifiers: egui::Modifiers::NONE }
        ]);
    }
}

fn complete_recovery_journal(app: &mut Desktop, id: u64, next: Option<i64>) {
    let scope_id = app.scope_id;
    let view_id = *app.operation_views.get(&id).unwrap();
    let offset = app.recovery_journal_offset;
    let rows = if next.is_some() {
        (0..50).map(|row| json!({"request_id":format!("synthetic-{row}"),"action":"fixture"})).collect::<Vec<_>>()
    } else {
        Vec::new()
    };
    let total = if next.is_some() { offset + 51 } else { offset };
    app.test_transport.as_mut().unwrap().remove(&id).unwrap()
        .send(crate::Completed {
            request_id: id, scope_id, view_id,
            label: "Recovery journal".into(),
            result: Ok(json!({"success":true,"requests":rows,"total":total,"offset":offset,
                "limit":50,"has_more":next.is_some(),"next_offset":next})),
            probe: false, live: false,
        }).unwrap();
    app.receive();
}

#[test]
fn recovery_journal_typing_keeps_applied_results_and_enter_reads_once() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Recovery journal").unwrap();
    assert!(app.navigate(page, view));
    app.recovery_journal_offset = 50;
    app.snapshot_view = "Recovery journal".into();
    let original = json!({"success":true,"requests":[{"request_id":"prior-row"}],"offset":50,
        "has_more":false,"next_offset":null});
    app.snapshot = Some(original.clone());
    let _ = recovery_journal_frame(&mut app, &ctx, vec![]);
    let input_id = egui::Id::unique(("recovery_journal_action_input", app.scope_id));
    ctx.memory_mut(|memory| memory.request_focus(input_id));
    for ch in "preprocess_workspace".chars() {
        let _ = recovery_journal_frame(&mut app, &ctx, vec![egui::Event::Text(ch.to_string())]);
        assert!(app.operations.is_empty(), "typing is not an applied read");
        assert_eq!(app.snapshot.as_ref(), Some(&original));
        assert!(app.recovery_journal_action.is_empty());
    }
    let _ = recovery_journal_frame(&mut app, &ctx, vec![egui::Event::Key {
        key: egui::Key::Enter, physical_key: None, pressed:true, repeat:false,
        modifiers:egui::Modifiers::NONE,
    }]);
    assert_eq!(app.recovery_journal_action, "preprocess_workspace");
    assert_eq!(app.recovery_journal_offset, 0);
    assert_eq!(app.operations.len(), 1);
    assert!(app.operations[0].key.contains("\"journal_action\":\"preprocess_workspace\""));
    let first = app.next_request_id;
    let _ = recovery_journal_frame(&mut app, &ctx, vec![]);
    assert_eq!(app.next_request_id, first);
    complete_recovery_journal(&mut app, first, None);
    assert!(app.operations.is_empty());
}

#[test]
fn recovery_journal_applies_and_clears_exact_action_only_when_read_is_idle() {
    for (locale, apply, clear) in [
        (crate::settings::Locale::English, "Apply action filter", "Clear action filter"),
        (crate::settings::Locale::Czech, "Použít filtr akce", "Zrušit filtr akce"),
    ] {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.locale = locale;
        let (page, view) = view_destination("Recovery journal").unwrap();
        assert!(app.navigate(page, view));
        let draft_id = egui::Id::unique(("recovery_journal_action_draft", app.scope_id));
        ctx.data_mut(|data| data.insert_temp(draft_id, super::RecoveryJournalActionDraft {
            view_id: app.view_id, applied: String::new(), value: "  action_b  ".into(),
        }));
        click_recovery_journal_button(&mut app, &ctx, apply);
        assert_eq!(app.recovery_journal_action, "action_b");
        assert_eq!(app.operations.len(), 1);
        let first = app.next_request_id;
        click_recovery_journal_button(&mut app, &ctx, clear);
        assert_eq!(app.recovery_journal_action, "action_b");
        assert_eq!(app.next_request_id, first);
        complete_recovery_journal(&mut app, first, None);
        click_recovery_journal_button(&mut app, &ctx, clear);
        assert!(app.recovery_journal_action.is_empty());
        assert_eq!(app.operations.len(), 1);
        assert!(app.operations[0].key.contains("\"journal_action\":\"\""));
        let second = app.next_request_id;
        complete_recovery_journal(&mut app, second, Some(50));
        assert!(app.operations.is_empty());
        click_recovery_journal_button(&mut app, &ctx, super::translations::text(locale, "Older requests"));
        assert_eq!(app.recovery_journal_offset, 50);
        assert!(app.operations[0].key.contains("\"offset\":50"));
        assert!(app.operations[0].key.contains("\"journal_action\":\"\""));
    }
}

#[test]
fn request_history_page_authority_requires_exact_http_query_arguments() {
    let source = json!({"before":0,"limit":100,"event_type":"http","search":"alpha"});
    let key = format!("timeline_page:{source}");
    let authority = RequestHistoryPageAuthority::from_read_key(&key).unwrap();
    assert!(authority.matches(0,100," alpha "));
    assert!(!authority.matches(0,100,"beta"));
    assert!(!authority.matches(50,100,"alpha"));
    assert!(!authority.matches(0,250,"alpha"));
    assert!(RequestHistoryPageAuthority::from_read_key("timeline_page:{}").is_none());
    assert!(RequestHistoryPageAuthority::from_read_key(&format!("read:{source}")).is_none());
    let wrong = json!({"before":0,"limit":100,"event_type":"stage","search":"alpha"});
    assert!(RequestHistoryPageAuthority::from_read_key(&format!("timeline_page:{wrong}")).is_none());
}

#[test]
fn request_history_older_cursor_never_crosses_pending_search_or_cached_roundtrip() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.filter = "alpha".into();
    app.refresh(&ctx);
    let initial = app.next_request_id;
    complete_history_query(&mut app, initial, Ok(json!({
        "success":true,"enabled":true,"timeline":[{"id":51,"request_id":"alpha-51"}],
        "has_more":true,"next_cursor":51
    })));
    assert!(app.request_history_page_is_current());

    // A changed query intentionally retains the last page until its new receipt.
    app.filter = "beta".into();
    app.refilter();
    app.reset_telemetry_paging();
    app.fence_request_search_read();
    let fenced = app.next_request_id;
    let output = recovery_journal_frame(&mut app, &ctx, vec![]);
    let update = output.platform_output.accesskit_update.unwrap();
    let older = update.nodes.iter().find_map(|(_,node)| {
        (node.role() == egui::accesskit::Role::Button && node.label() == Some("Older requests"))
            .then_some(node)
    }).unwrap();
    assert!(older.is_disabled());
    assert_eq!(app.snapshot.as_ref().unwrap()["next_cursor"], 51);
    assert_eq!(app.telemetry_before, 0);
    assert_eq!(app.next_request_id, fenced);

    let (other_page, other_view) = view_destination("Telemetry history").unwrap();
    assert!(app.navigate(other_page, other_view));
    assert!(app.navigate(page, view));
    assert_eq!(app.filter, "beta");
    assert!(!app.request_history_page_is_current());
    assert_eq!(app.snapshot.as_ref().unwrap()["next_cursor"], 51);

    app.refresh(&ctx);
    let latest = app.next_request_id;
    assert!(!app.request_history_page_is_current());
    complete_history_query(&mut app, latest, Ok(json!({
        "success":true,"enabled":true,"timeline":[{"id":151,"request_id":"beta-151"}],
        "has_more":true,"next_cursor":151
    })));
    assert!(app.request_history_page_is_current());
    click_recovery_journal_button(&mut app, &ctx, "Older requests");
    assert_eq!(app.telemetry_before, 151);
    assert_eq!(app.telemetry_page_back, vec![0]);
    assert!(app.operations[0].key.contains("\"search\":\"beta\""));
    assert!(app.operations[0].key.contains("\"before\":151"));
}

#[test]
fn request_history_aba_does_not_reauthorize_old_cursor_and_failed_read_does_not_unlock_it() {
    let ctx = egui::Context::default();
    let mut app = Desktop::ready_for_test();
    let (page, view) = view_destination("Requests").unwrap();
    assert!(app.navigate(page, view));
    app.filter = "alpha".into();
    app.refresh(&ctx);
    let initial = app.next_request_id;
    complete_history_query(&mut app, initial, Ok(json!({
        "success":true,"enabled":true,"timeline":[{"id":51,"request_id":"alpha-51"}],
        "has_more":true,"next_cursor":51
    })));
    assert!(app.request_history_page_is_current());
    app.filter = "beta".into();
    app.fence_request_search_read();
    app.filter = "alpha".into();
    app.fence_request_search_read();
    assert!(!app.request_history_page_is_current());
    app.refresh(&ctx);
    let latest = app.next_request_id;
    complete_history_query(&mut app, latest, Err("fixture unavailable".into()));
    assert!(!app.request_history_page_is_current());
    assert!(app.operations.is_empty());
}
