use super::super::super::*;
use super::{trace_content_label, TRACE_SEARCH_SCOPE_NOTICE};

#[test]
fn trace_filter_scope_notice_is_compact_and_precedes_paging() {
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("selected request ID"));
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("before paging"));
    assert!(!TRACE_SEARCH_SCOPE_NOTICE.contains("full retained set"));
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
    let mut app = Desktop::new();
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
    let mut app = Desktop::new();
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
    let mut app = Desktop::new();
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
    let mut summary_app = Desktop::new();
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
    let mut app = Desktop::new();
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
fn request_history_keeps_advanced_fields_out_of_the_default_view() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let mut app = Desktop::new();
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
    let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
        let mut app = Desktop::new();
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
    let mut app = Desktop::new();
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
