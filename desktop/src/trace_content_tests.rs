use super::*;

#[test]
fn event_count_summary_collapses_equal_counts_but_keeps_both_counts_accessibly() {
    let (visible, accessible) = super::trace_event_count_labels(
        crate::settings::Locale::English,
        1,
        1,
    );
    assert_eq!(visible, "Events: 1");
    assert_eq!(accessible, "Loaded events: 1; latest page: 1");
    assert!(!visible.contains("1 events"));

    let (visible, accessible) = super::trace_event_count_labels(
        crate::settings::Locale::Czech,
        3,
        2,
    );
    assert_eq!(visible, "Události: načteno 3 · na nejnovější stránce: 2");
    assert_eq!(accessible, "Načtené události: 3; nejnovější stránka: 2");
}

#[test]
fn restored_empty_latest_page_offers_an_explicit_first_page_read() {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let size = egui::vec2(1024.0, 760.0);
    let mut app = app_with_content("Stored content", 14);
    app.trace_workspace = State::default();
    app.trace_workspace.tab = Tab::Events;
    let snapshot = app.snapshot.as_mut().unwrap();
    snapshot["events"] = json!([]);
    snapshot["events_total"] = json!(3);
    snapshot["next_seq"] = json!(3);
    snapshot["has_more"] = json!(false);

    let output = frame(&ctx, &mut app, Vec::new(), size);
    let labels: Vec<_> = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(labels.contains(&"Loaded events: 0; retained events: 3. Event cursor: 3"));
    click(&ctx, &mut app, &output, "First event page", size);

    let read = app
        .trace_workspace
        .reads
        .values()
        .find(|read| read.trace_id == "trace_exact")
        .expect("Explicit first-page click should create a read for the selected trace");
    assert_eq!(read.trace_id, "trace_exact");
    assert_eq!((read.after, read.before), (0, 0));
}

#[test]
fn trace_header_localizes_known_actions_and_keeps_raw_route_in_details() {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let size = egui::vec2(800.0, 600.0);
    let mut app = app_with_content("Stored content", 14);
    app.snapshot.as_mut().unwrap()["session"]["action"] = json!("/api/rag/workspaces");

    let output = frame(&ctx, &mut app, Vec::new(), size);
    let labels: Vec<_> = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(labels
        .iter()
        .any(|label| label.contains("Search indexes · /api/rag/workspaces")));
    click(&ctx, &mut app, &output, "Trace details", size);
    let details = frame(&ctx, &mut app, Vec::new(), size);
    let detail_labels: Vec<_> = details
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(detail_labels
        .iter()
        .any(|label| label.contains("Action · /api/rag/workspaces")));

    let mut unknown = app_with_content("Stored content", 14);
    unknown.snapshot.as_mut().unwrap()["session"]["action"] = json!("<path>");
    let output = frame(&ctx, &mut unknown, Vec::new(), size);
    let labels: Vec<_> = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(labels.iter().any(|label| label == &"<path>"));
}

#[test]
fn bundle_export_trace_separates_http_server_write_and_unconfirmed_client_delivery() {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let size = egui::vec2(800.0, 600.0);

    for locale in [
        crate::settings::Locale::English,
        crate::settings::Locale::Czech,
    ] {
        let mut app = app_with_content("Stored content", 14);
        app.locale = locale;
        app.trace_workspace.close_content();
        app.trace_workspace.tab = Tab::Overview;
        app.snapshot.as_mut().unwrap()["session"]["response"] = json!({
            "http_status_code": 200,
            "server_write_status": "interrupted",
            "client_delivery": "unconfirmed"
        });
        let output = frame(&ctx, &mut app, Vec::new(), size);
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for expected in [
            format!("{} · 200", translations::text(locale, "HTTP status")),
            format!(
                "{} · {}",
                translations::text(locale, "Server write"),
                translations::text(locale, "Interrupted")
            ),
            format!(
                "{} · {}",
                translations::text(locale, "Client delivery"),
                translations::text(locale, "Unconfirmed")
            ),
        ] {
            assert!(labels.contains(&expected.as_str()), "Missing {expected:?}: {labels:?}");
        }

        let mut absent = app_with_content("Stored content", 14);
        absent.locale = locale;
        absent.trace_workspace.close_content();
        absent.trace_workspace.tab = Tab::Overview;
        let output = frame(&ctx, &mut absent, Vec::new(), size);
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(!labels.iter().any(|label| {
            label.contains(translations::text(locale, "Server write"))
                || label.contains(translations::text(locale, "Client delivery"))
        }));
    }
}

fn detail(id: &str) -> Value {
    json!({"success":true,"session":{"trace_id":id,"state":"running","action":"reason",
        "request":{"prompt":"Captured input"},"effective_payload":{"messages":[{"content":"Effective input"}]},
        "output":"Current live output", "thinking":"Current thinking",
        "content_previews":{"output":{"offset":20000,"shown_chars":8192,"total_chars":28192}}},
        "events":[{"seq":1,"event_type":"thinking","payload":{"text":"Thinking event"}}],
        "next_seq":1,"events_total":1,"has_more":false})
}

fn content(id: &str, field: &str, offset: u64, text: &str, total: u64) -> Value {
    let next = offset + text.chars().count() as u64;
    json!({"success":true,"trace_id":id,"full_payload_requested":true,
        "content_page":{"field":field,"encoding":if field == "output" { "text" } else { "json" },
            "offset":offset,"next_offset":next,"total_chars":total,"has_more":next < total,
            "storage_truncated":false,"text":text}})
}

fn app_with_content(text: &str, total: u64) -> Desktop {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.install.root = PathBuf::from("/nonexistent-trace-content-test-installation");
    (app.page, app.view) = view_destination("Trace index").unwrap();
    app.entity = "trace_exact".into();
    app.snapshot_view = "Trace detail".into();
    let snapshot = detail(&app.entity);
    app.trace_workspace.load_content_fixture(
        app.scope_id,
        &snapshot,
        &content(&app.entity, "output", 0, text, total),
    );
    app.snapshot = Some(snapshot);
    app
}

fn frame(
    ctx: &egui::Context,
    app: &mut Desktop,
    events: Vec<egui::Event>,
    size: egui::Vec2,
) -> egui::FullOutput {
    crate::run_ui_frame(
        ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
            events,
            ..Default::default()
        },
        |ui| {
            assert!(app.render_trace_workspace(ui, ctx));
        },
    )
}

fn button(output: &egui::FullOutput, label: &str) -> egui::Rect {
    let bounds = output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && (node.label() == Some(label)
                    || (label == "Trace details"
                        && node
                            .label()
                            .is_some_and(|name| name.ends_with(" · Trace details"))))
        })
        .and_then(|(_, node)| node.bounds())
        .unwrap_or_else(|| panic!("Missing {label}"));
    egui::Rect::from_min_max(
        egui::pos2(bounds.x0 as f32, bounds.y0 as f32),
        egui::pos2(bounds.x1 as f32, bounds.y1 as f32),
    )
}

fn click(
    ctx: &egui::Context,
    app: &mut Desktop,
    output: &egui::FullOutput,
    label: &str,
    size: egui::Vec2,
) {
    let position = button(output, label).center();
    for pressed in [true, false] {
        frame(
            ctx,
            app,
            vec![
                egui::Event::PointerMoved(position),
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            size,
        );
    }
}

#[test]
fn trace_index_opens_vision_review_in_the_current_project() {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.install.root = PathBuf::from("/nonexistent-trace-vision-test-installation");
    app.repo = "/example-project".into();
    (app.page, app.view) = view_destination("Trace index").unwrap();
    let render = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1024.0, 720.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        )
    };
    render(&mut app, Vec::new());
    render(
        &mut app,
        vec![egui::Event::Key {
            key: egui::Key::K,
            physical_key: Some(egui::Key::K),
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::COMMAND,
        }],
    );
    render(&mut app, vec![egui::Event::Text("Vision review".into())]);
    render(
        &mut app,
        vec![egui::Event::Key {
            key: egui::Key::Enter,
            physical_key: Some(egui::Key::Enter),
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        }],
    );
    assert_eq!(app.current(), "Vision review");
    assert_eq!(app.repo, "/example-project");
}

#[test]
fn selected_trace_has_one_refresh_and_f5_reloads_that_trace() {
    for size in [egui::vec2(800.0, 600.0), egui::vec2(1200.0, 760.0)] {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = app_with_content("Stored content", 14);
        app.trace_workspace.close_content();
        app.trace_workspace.follow = false;
        app.trace_workspace.cursor = 23;
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(&mut app, Vec::new());
        let output = render(&mut app, Vec::new());
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button)
                    .then(|| node.label())
                    .flatten()
            })
            .collect();
        assert_eq!(
            labels
                .iter()
                .filter(|&&name| name == "Refresh trace")
                .count(),
            1
        );
        assert!(!labels.contains(&"Refresh"));
        assert!(!labels.contains(&"Vision review"));
        assert!(labels.contains(&"Trace tools"));

        render(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::F5,
                physical_key: Some(egui::Key::F5),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Trace detail");
        let read = &app.trace_workspace.reads[&app.operations[0].request_id];
        assert_eq!(read.trace_id, "trace_exact");
        assert_eq!(read.scope_id, app.scope_id);
        assert_eq!((read.after, read.before), (23, 0));
        assert_eq!(app.snapshot_view, "Trace detail");
        assert!(!app.trace_workspace.follow);
    }
}

#[test]
fn retained_unicode_windows_cover_the_server_page_without_skips_or_extra_reads() {
    let text = "č秘密😀\n".repeat(10_000);
    let total = text.chars().count() as u64 + 300;
    let mut app = app_with_content(&text, total);
    let mut collected = String::new();
    loop {
        let reader = app.trace_workspace.content.as_ref().unwrap();
        let window = reader.text().unwrap();
        assert!(window.chars().count() <= CONTENT_WINDOW_CHARS);
        collected.push_str(window);
        let end = reader.window_end;
        let next = app.trace_workspace.open_content("output", end);
        if end == text.chars().count() as u64 {
            let next = next.expect("Crossing the server page must request its exact next offset");
            assert_eq!(next["args"]["offset"], end);
            assert_eq!(next["args"]["field"], "output");
            assert_eq!(next["args"]["id"], "trace_exact");
            assert_eq!(next["args"]["confirmed"], true);
            break;
        }
        assert!(
            next.is_none(),
            "Buffered windows must not start another transport read"
        );
    }
    assert_eq!(collected, text);
    assert_eq!(app.snapshot_view, "Trace detail");
    assert_eq!(app.entity, "trace_exact");
}

#[test]
fn retained_reader_rejects_late_trace_scope_field_and_reopened_page_responses() {
    let mut app = app_with_content("First page", 10);
    let payload = app.trace_workspace.open_content("output", 50).unwrap();
    app.trace_workspace
        .record_content_request(1, app.scope_id, &payload);
    let read = app.trace_workspace.take_content_request(1).unwrap();
    let result = Ok(content("trace_exact", "output", 50, "Later page", 60));
    assert!(matches!(
        app.trace_workspace
            .observe_content(&read, app.scope_id + 1, "trace_exact", &result),
        ContentReceipt::Rejected
    ));
    assert!(matches!(
        app.trace_workspace
            .observe_content(&read, app.scope_id, "another_trace", &result),
        ContentReceipt::Rejected
    ));
    app.trace_workspace.open_content("request", 0);
    assert!(matches!(
        app.trace_workspace
            .observe_content(&read, app.scope_id, "trace_exact", &result),
        ContentReceipt::Rejected
    ));
    app.trace_workspace.open_content("output", 50);
    assert!(matches!(
        app.trace_workspace
            .observe_content(&read, app.scope_id, "trace_exact", &result),
        ContentReceipt::Rejected
    ));
    app.trace_workspace.close_content();
    assert!(matches!(
        app.trace_workspace
            .observe_content(&read, app.scope_id, "trace_exact", &result),
        ContentReceipt::Rejected
    ));
    app.trace_workspace.select("another_trace", app.scope_id);
    assert!(app.trace_workspace.content.is_none());
    app.trace_workspace.select("trace_exact", app.scope_id);
    app.trace_workspace.open_content("output", 50);
    assert!(matches!(
        app.trace_workspace
            .observe_content(&read, app.scope_id, "trace_exact", &result),
        ContentReceipt::Rejected
    ));
}

#[test]
fn invalid_or_failed_content_reads_keep_the_last_readable_window() {
    for invalid in [
        "trace",
        "field",
        "offset",
        "range",
        "total",
        "more",
        "encoding",
        "oversized",
    ] {
        let mut app = app_with_content("First page", 100);
        let payload = app.trace_workspace.open_content("output", 50).unwrap();
        app.trace_workspace
            .record_content_request(1, app.scope_id, &payload);
        let read = app.trace_workspace.take_content_request(1).unwrap();
        let mut value = content("trace_exact", "output", 50, "Later page", 100);
        match invalid {
            "trace" => value["trace_id"] = json!("other"),
            "field" => value["content_page"]["field"] = json!("request"),
            "offset" => value["content_page"]["offset"] = json!(49),
            "range" => value["content_page"]["next_offset"] = json!(51),
            "total" => value["content_page"]["total_chars"] = json!(10),
            "more" => value["content_page"]["has_more"] = json!(false),
            "encoding" => value["content_page"]["encoding"] = json!("binary"),
            _ => {
                value = content(
                    "trace_exact",
                    "output",
                    50,
                    &"x".repeat(MAX_CONTENT_PAGE_CHARS + 1),
                    MAX_CONTENT_PAGE_CHARS as u64 + 51,
                )
            }
        }
        assert!(
            matches!(
                app.trace_workspace
                    .observe_content(&read, app.scope_id, "trace_exact", &Ok(value)),
                ContentReceipt::Failed
            ),
            "{invalid}"
        );
        let reader = app.trace_workspace.content.as_ref().unwrap();
        assert_eq!(reader.text(), Some("First page"));
        assert!(reader.error.is_some());
        assert!(matches!(
            app.trace_workspace.observe_content(
                &read,
                app.scope_id,
                "trace_exact",
                &Err("Hub unavailable".into())
            ),
            ContentReceipt::Failed
        ));
        assert_eq!(
            app.trace_workspace.content.as_ref().unwrap().text(),
            Some("First page")
        );
    }
}

#[test]
fn receiving_auxiliary_content_keeps_the_selected_live_trace_and_newer_primary_read() {
    let mut app = app_with_content("First page", 100);
    let before = app.snapshot.clone();
    let payload = app.trace_workspace.open_content("output", 50).unwrap();
    app.trace_workspace
        .record_content_request(7, app.scope_id, &payload);
    app.latest_view_read = Some((app.scope_id, app.view_id, 8));
    let (sender, receiver) = mpsc::channel();
    let (key, mutating) = request_operation_key(&payload);
    app.operation_views.insert(7, app.view_id);
    app.operations.push(RunningOperation {
        request_id: 7,
        scope_id: app.scope_id,
        key,
        conflict_scope: app.repo.clone(),
        label: "Trace content".into(),
        mutating,
        lifecycle_restart: false,
        receiver,
    });
    sender
        .send(Completed {
            request_id: 7,
            scope_id: app.scope_id,
            view_id: app.view_id,
            label: "Trace content".into(),
            result: Ok(content("trace_exact", "output", 50, "Later page", 100)),
            probe: false,
            live: false,
        })
        .unwrap();
    app.receive();
    assert_eq!(app.snapshot, before);
    assert_eq!(app.snapshot_view, "Trace detail");
    assert_eq!(app.entity, "trace_exact");
    assert_eq!(
        app.trace_workspace.content.as_ref().unwrap().text(),
        Some("Later page")
    );
    assert_eq!(app.latest_view_read, Some((app.scope_id, app.view_id, 8)));
    assert!(app.trace_workspace.follow);
}

#[test]
fn retained_reader_controls_fit_small_windows_and_page_without_losing_the_trace() {
    let size = egui::vec2(800.0, 600.0);
    let text = "Captured 😀 text\n".repeat(2000);
    let mut app = app_with_content(&text, text.chars().count() as u64);
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    frame(&ctx, &mut app, vec![], size);
    let output = frame(&ctx, &mut app, vec![], size);
    for label in [
        "Earlier",
        "Newer",
        "Beginning",
        "Latest output",
        "Copy this page",
        "Jump to latest",
    ] {
        let rect = button(&output, label);
        assert!(
            rect.min.x >= 0.0 && rect.max.x <= size.x && rect.min.y >= 0.0 && rect.max.y <= size.y,
            "{label}: {rect:?}"
        );
    }
    click(&ctx, &mut app, &output, "Newer", size);
    assert_eq!(
        app.trace_workspace.content.as_ref().unwrap().window_offset,
        CONTENT_WINDOW_CHARS as u64
    );
    assert!(app.operations.is_empty());
    let output = frame(&ctx, &mut app, vec![], size);
    click(&ctx, &mut app, &output, "Earlier", size);
    assert_eq!(
        app.trace_workspace.content.as_ref().unwrap().window_offset,
        0
    );
    let output = frame(&ctx, &mut app, vec![], size);
    click(&ctx, &mut app, &output, "Latest output", size);
    assert!(app.trace_workspace.content.is_none());
    assert!(app.trace_workspace.follow && app.trace_workspace.follow_output);
    assert_eq!(app.entity, "trace_exact");
    assert_eq!(app.snapshot_view, "Trace detail");
}

#[test]
fn retained_reader_offers_no_copy_for_an_empty_field() {
    let size = egui::vec2(1200.0, 800.0);
    let mut app = app_with_content("", 0);
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    frame(&ctx, &mut app, vec![], size);
    let output = frame(&ctx, &mut app, vec![], size);
    let tree = output.platform_output.accesskit_update.unwrap();
    let labels: Vec<_> = tree
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(
        labels.contains(&"No captured characters in this field."),
        "{labels:?}"
    );
    assert!(!labels.contains(&"Copy this page"));
}

#[test]
fn full_compact_window_reserves_visible_retained_text_even_when_updates_fail() {
    let size = egui::vec2(800.0, 600.0);
    let identity = "0123456789ab0123456789ab01234567";
    let marker = "Retained body line · captured exactly";
    let text = format!("{marker}\n").repeat(400);
    let large_error = "Retained content read failed · detail 😀\n".repeat(200_000);
    for (failed, content_failed) in [(false, false), (true, false), (false, true), (true, true)] {
        let mut app = app_with_content(&text, text.chars().count() as u64);
        app.service = Some(true);
        app.entity = identity.into();
        let snapshot = detail(identity);
        app.trace_workspace.load_content_fixture(
            app.scope_id,
            &snapshot,
            &content(
                identity,
                "output",
                8192,
                &text,
                8192 + text.chars().count() as u64,
            ),
        );
        app.snapshot = Some(snapshot);
        if failed {
            app.trace_workspace
                .record_error("Hub disconnected during the latest refresh.");
        }
        if content_failed {
            let payload = app.trace_workspace.open_content("output", 60_000).unwrap();
            app.trace_workspace
                .record_content_request(9, app.scope_id, &payload);
            let read = app.trace_workspace.take_content_request(9).unwrap();
            assert!(matches!(
                app.trace_workspace.observe_content(
                    &read,
                    app.scope_id,
                    identity,
                    &Err(large_error.clone())
                ),
                ContentReceipt::Failed
            ));
            let error = app
                .trace_workspace
                .content
                .as_ref()
                .unwrap()
                .error
                .as_ref()
                .unwrap();
            assert!(error.chars().count() < MAX_ERROR_CHARS + 64);
            assert!(error.contains("Additional error detail omitted"));
        }
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(&mut app);
        render(&mut app);
        let output = render(&mut app);
        let (clip, text_shape) = output
            .shapes
            .iter()
            .find_map(|shape| match &shape.shape {
                egui::Shape::Text(text) if text.galley.text().starts_with(marker) => {
                    Some((shape.clip_rect, text))
                }
                _ => None,
            })
            .expect("The retained body must be painted in the full app window");
        let visible = clip.intersect(egui::Rect::from_min_size(
            text_shape.pos,
            text_shape.galley.size(),
        ));
        let rows = text_shape
            .galley
            .rows
            .iter()
            .filter(|row| visible.contains_rect(row.rect().translate(text_shape.pos.to_vec2())))
            .count();
        assert!(
            visible.height() >= 120.0 || rows >= 5,
            "Retained body needs 120px or five full lines: failed={failed}, content_failed={content_failed}, visible={visible:?}, rows={rows}"
        );
        if !failed && !content_failed {
            assert!(
                visible.height() >= 120.0,
                "The normal retained reader must reserve at least 120px"
            );
        }
        assert!(
            rows >= 5,
            "At least five actual captured lines must be visible: failed={failed}, rows={rows}"
        );
        assert!(visible.min.y >= 0.0 && visible.max.y <= size.y);
        for label in [
            "Back to traces",
            "Earlier",
            "Newer",
            "Beginning",
            "Latest output",
            "Copy this page",
        ] {
            let rect = button(&output, label);
            assert!(
                rect.min.x >= 0.0
                    && rect.max.x <= size.x
                    && rect.min.y >= 0.0
                    && rect.max.y <= visible.min.y,
                "Primary control must remain reachable above the text: {label}: {rect:?}"
            );
        }
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels
            .iter()
            .any(|label| label.contains(&format!("Trace {identity}"))));
        assert!(labels
            .iter()
            .any(|label| label.ends_with(" · Trace details")));
        assert!(!labels.contains(&"First event page"));
        assert!(!labels.contains(&"Next event page"));
        if failed {
            assert!(labels.contains(&"Updates paused"));
            assert!(labels.contains(&"Refresh error"));
        }
        if content_failed {
            assert!(labels.contains(&"Content read failed"));
            button(&output, "Retry content read");
            assert!(labels.contains(&"Content error"));
            assert!(!labels
                .iter()
                .any(|label| label.starts_with("Retained content read failed · detail")));
        }
    }
}

#[test]
fn compact_trace_input_displays_both_captured_previews_before_the_fold() {
    let size = egui::vec2(800.0, 600.0);
    let mut app = app_with_content("First page", 10);
    app.trace_workspace.close_content();
    app.trace_workspace.tab = Tab::Input;
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let render = |app: &mut Desktop| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        )
    };
    render(&mut app);
    let input = render(&mut app);
    for text in ["Captured input", "Effective input"] {
        assert!(
            input.shapes.iter().any(|entry| {
                let egui::Shape::Text(shape) = &entry.shape else {
                    return false;
                };
                shape.galley.text().contains(text)
                    && !shape.galley.job.justify
                    && shape.galley.rows.iter().any(|row| {
                        entry
                            .clip_rect
                            .contains_rect(row.rect().translate(shape.pos.to_vec2()))
                    })
            }),
            "Missing visible preview: {text}"
        );
    }
    let original = button(&input, "Copy Original request");
    let effective = button(&input, "Copy Effective model input");
    assert!(
        original.max.x < effective.min.x && original.max.y < size.y && effective.max.y < size.y
    );
    for label in ["Read full input", "Read full effective input"] {
        assert!(button(&input, label).max.y < size.y, "{label}");
    }
    assert!(!input
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .any(|(_, node)| node.label() == Some("First event page")));
    app.trace_workspace.tab = Tab::Events;
    let events = render(&mut app);
    let event_labels = events
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect::<Vec<_>>();
    assert!(event_labels.contains(&"Loaded events: 1; latest page: 1. Event cursor: 1"));
    assert!(!event_labels.contains(&"First event page"));
    assert!(!event_labels.contains(&"Next event page"));

    app.snapshot.as_mut().unwrap()["has_more"] = json!(true);
    let older_available = render(&mut app);
    button(&older_available, "Next event page");
    let older_labels = older_available
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect::<Vec<_>>();
    assert!(!older_labels.contains(&"First event page"));
}

#[test]
fn full_input_and_thinking_event_reads_are_discoverable_and_exact() {
    let size = egui::vec2(1000.0, 1000.0);
    for (tab, label, expected) in [
        (
            Tab::Overview,
            "Read full effective input",
            "effective_payload",
        ),
        (Tab::Input, "Read full input", "request"),
        (Tab::Input, "Read full effective input", "effective_payload"),
        (Tab::Thinking, "Read full event", "event:1"),
    ] {
        let mut app = app_with_content("First page", 10);
        app.trace_workspace.close_content();
        app.trace_workspace.tab = tab;
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        frame(&ctx, &mut app, vec![], size);
        let output = frame(&ctx, &mut app, vec![], size);
        click(&ctx, &mut app, &output, label, size);
        if tab == Tab::Overview {
            let labels: Vec<_> = output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.iter().any(|label| label.contains("Effective input")));
            assert!(!labels.iter().any(|label| label.contains("Captured input")));
        }
        assert_eq!(
            app.trace_workspace.content.as_ref().unwrap().field,
            expected
        );
        assert_eq!(
            app.trace_workspace
                .content
                .as_ref()
                .unwrap()
                .requested_offset,
            0
        );
        assert_eq!(app.snapshot_view, "Trace detail");
        assert_eq!(app.entity, "trace_exact");
        assert_eq!(
            app.trace_workspace
                .content_reads
                .values()
                .next()
                .unwrap()
                .field,
            expected
        );
        assert!(
            app.latest_view_read.is_none(),
            "An auxiliary read must not own the primary trace response"
        );
    }
}

#[test]
fn missing_original_request_keeps_other_recorded_inputs_separate() {
    let size = egui::vec2(1000.0, 1000.0);
    for has_effective_input in [true, false] {
        let mut app = app_with_content("First page", 10);
        app.trace_workspace.close_content();
        app.trace_workspace.tab = Tab::Input;
        let snapshot = app.snapshot.as_mut().unwrap();
        snapshot["session"]["request"] = Value::Null;
        if !has_effective_input {
            snapshot["session"]["effective_payload"] = Value::Null;
        }
        snapshot["events"] = json!([
            {"seq":1,"event_type":"tool_call","payload":{"arguments":"Observed tool argument"}}
        ]);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        frame(&ctx, &mut app, vec![], size);
        let output = frame(&ctx, &mut app, vec![], size);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Original request"));
        assert!(labels.contains(&"The original request was not captured."));
        assert!(!labels.contains(&"Read full input"));
        assert_eq!(
            labels.contains(&"Read full effective input"),
            has_effective_input
        );
        assert_eq!(
            labels.contains(&"Recorded input preview"),
            !has_effective_input
        );
    }
}

#[test]
fn structured_trace_metadata_and_event_copy_redact_credentials_without_losing_identity() {
    let size = egui::vec2(1000.0, 1000.0);
    let mut app = app_with_content("First page", 10);
    let snapshot = app.snapshot.as_mut().unwrap();
    snapshot["session"]["request_id"] = json!("request-exact");
    snapshot["session"]["owner"] = json!("agent-exact");
    snapshot["session"]["clientSecret"] = json!("metadata-secret");
    let event_payload = json!({
        "event_id": "event-exact",
        "message": "Safe event detail",
        "x-api-key": "event-secret"
    });
    snapshot["events"][0]["payload"] = event_payload.clone();
    app.trace_workspace.events[0]["payload"] = event_payload;

    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    app.trace_workspace.close_content();
    app.trace_workspace.tab = Tab::Raw;
    frame(&ctx, &mut app, vec![], size);
    let raw = frame(&ctx, &mut app, vec![], size);
    let labels: Vec<_> = raw
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    let rendered = labels.join("\n");
    assert!(rendered.contains("trace_exact"));
    assert!(rendered.contains("request-exact"));
    assert!(rendered.contains("agent-exact"));
    assert!(rendered.contains("[redacted]"));
    assert!(!rendered.contains("metadata-secret"));
    assert!(!rendered.contains("event-secret"));

    let position = button(&raw, "Copy Recorded response").center();
    let copied_raw = frame(
        &ctx,
        &mut app,
        vec![
            egui::Event::PointerMoved(position),
            egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: true,
                modifiers: egui::Modifiers::NONE,
            },
            egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: false,
                modifiers: egui::Modifiers::NONE,
            },
        ],
        size,
    );
    assert!(copied_raw.platform_output.commands.iter().any(|command| {
        matches!(command, egui::OutputCommand::CopyText(value)
            if value.contains("trace_exact")
                && value.contains("request-exact")
                && value.contains("[redacted]")
                && !value.contains("metadata-secret")
                && !value.contains("event-secret"))
    }));

    app.trace_workspace.tab = Tab::Events;
    frame(&ctx, &mut app, vec![], size);
    let events = frame(&ctx, &mut app, vec![], size);
    let labels: Vec<_> = events
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    let rendered = labels.join("\n");
    assert!(rendered.contains("event-exact"));
    assert!(rendered.contains("Safe event detail"));
    assert!(rendered.contains("[redacted]"));
    assert!(!rendered.contains("event-secret"));

    let position = button(&events, "Copy event").center();
    let copied = frame(
        &ctx,
        &mut app,
        vec![
            egui::Event::PointerMoved(position),
            egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: true,
                modifiers: egui::Modifiers::NONE,
            },
            egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: false,
                modifiers: egui::Modifiers::NONE,
            },
        ],
        size,
    );
    assert!(copied.platform_output.commands.iter().any(|command| {
        matches!(command, egui::OutputCommand::CopyText(value)
            if value.contains("event-exact")
                && value.contains("[redacted]")
                && !value.contains("event-secret"))
    }));
}

#[test]
fn manual_output_scrolling_pauses_follow_and_jump_to_latest_resumes_it() {
    let size = egui::vec2(1000.0, 1000.0);
    let mut app = app_with_content("First page", 10);
    app.trace_workspace.close_content();
    app.snapshot.as_mut().unwrap()["session"]["output"] =
        json!("Captured output line\n".repeat(500));
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    for _ in 0..3 {
        frame(&ctx, &mut app, vec![], size);
    }
    assert!(app.trace_workspace.follow_output);
    frame(
        &ctx,
        &mut app,
        vec![
            egui::Event::PointerMoved(egui::pos2(450.0, 400.0)),
            egui::Event::MouseWheel {
                unit: egui::MouseWheelUnit::Point,
                delta: egui::vec2(0.0, 250.0),
                phase: egui::TouchPhase::Move,
                source: egui::MouseWheelSource::Unknown,
                modifiers: egui::Modifiers::NONE,
            },
        ],
        size,
    );
    assert!(
        !app.trace_workspace.follow_output,
        "Manual scrolling must be reflected in the follow control"
    );
    assert!(
        !app.trace_workspace.follow,
        "A moving tail must not keep discarding the text being read"
    );
    let output = frame(&ctx, &mut app, vec![], size);
    click(&ctx, &mut app, &output, "Jump to latest", size);
    assert!(app.trace_workspace.follow_output && app.trace_workspace.follow);
    assert!(app.trace_workspace.content.is_none());
    assert_eq!(app.entity, "trace_exact");
}

#[test]
fn confirmed_technical_content_read_uses_the_retained_reader_without_flattening_capture() {
    let size = egui::vec2(1400.0, 1200.0);
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.install.root = PathBuf::from("/nonexistent-trace-content-test-installation");
    (app.page, app.view) = view_destination("Trace index").unwrap();
    app.entity = "trace_exact".into();
    app.trace_content_field = "output".into();
    app.trace_content_offset = 12;
    app.shell.expanded_actions = true;
    app.snapshot_view = "Trace index".into();
    app.snapshot = Some(json!({"success":true,"items":[],"total":0}));
    let initial_snapshot = app.snapshot.clone();
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    let form_frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                events,
                ..Default::default()
            },
            |ui| app.operations(ui, &ctx),
        )
    };
    form_frame(&mut app, vec![]);
    let output = form_frame(&mut app, vec![]);
    let position = button(&output, "Read stored content page").center();
    for pressed in [true, false] {
        form_frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(position),
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
    }
    let pending = app
        .pending
        .as_ref()
        .expect("The technical reader still requires its reviewed confirmation");
    assert_eq!(pending.label, "Read sensitive locally retained content");
    assert_eq!(pending.payload["op"], "trace_content");
    assert_eq!(
        pending.payload["args"],
        json!({"id":"trace_exact","field":"output","offset":12,"confirmed":true})
    );
    assert!(
        app.trace_workspace.content.is_none(),
        "Cancelling the review must leave the reader untouched"
    );
    let window_frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                events,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        )
    };
    window_frame(&mut app, vec![]);
    let output = window_frame(&mut app, vec![]);
    let position = button(&output, "Confirm").center();
    for pressed in [true, false] {
        window_frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(position),
                egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
    }
    assert!(app.pending.is_none());
    assert!(!app.shell.expanded_actions);
    assert!(app.latest_view_read.is_none());
    let operation = app
        .operations
        .iter_mut()
        .find(|operation| operation.label == "Trace content")
        .unwrap();
    let (sender, receiver) = mpsc::channel();
    operation.receiver = receiver;
    let literal = "token=literal; fully captured local output 😀";
    sender
        .send(Completed {
            request_id: operation.request_id,
            scope_id: operation.scope_id,
            view_id: app.view_id,
            label: operation.label.clone(),
            result: Ok(content(
                "trace_exact",
                "output",
                12,
                literal,
                12 + literal.chars().count() as u64,
            )),
            probe: false,
            live: false,
        })
        .unwrap();
    app.receive();
    assert_eq!(app.snapshot, initial_snapshot);
    assert_eq!(app.snapshot_view, "Trace index");
    assert_eq!(
        app.trace_workspace.content.as_ref().unwrap().text(),
        Some(literal)
    );
    assert!(app.rows.iter().all(|row| !row.value.contains(literal)));
    let rendered = frame(&ctx, &mut app, vec![], egui::vec2(800.0, 600.0));
    let labels: Vec<_> = rendered
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()))
        .collect();
    assert!(labels.contains(&literal));
    button(&rendered, "Latest output");
}
