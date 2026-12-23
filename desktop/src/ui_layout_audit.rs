use super::*;

pub(super) fn populated_snapshot(route: &str) -> Option<Value> {
    let path = match route {
        "Requests" | "Telemetry history" => "timeline",
        "Diagnostics" => "checks",
        "Active requests" => "observability/active_requests",
        "Scheduler queue" => "scheduler/pending_jobs",
        "Scheduler running" => "scheduler/inflight_jobs",
        "Recovery journal" => "requests",
        "Async jobs" => "async_jobs/recent",
        "Work orders" => "work_orchestrator/recent",
        "Trace index" => "items",
        "Commands" => "runtime_stats/commands/active",
        "Process sessions" => "metrics/sessions",
        "Recent errors" => "observability/recent_errors",
        "Run history" | "Tasks" => "tasks",
        "Memory" => "records",
        "Search workspaces" => "workspaces",
        "Endpoint analytics" => "items",
        "Incidents" => "incidents",
        "Projects" => "projects",
        "Plans" => "plans",
        "Worktrees" => "worktrees",
        "File leases" => "leases",
        "Session briefing" => "active_tasks",
        "Model inventory" => "data",
        "Ollama management" => "models",
        "Execution profiles" => "runtime_profile/execution/models",
        "Model statistics" => "observability/by_model",
        "Cache layers" => "observability/cache_layers",
        "Agent statistics" => "observability/by_agent",
        "Execution routes" => "observability/execution_routes",
        "Laya capture" => "observability/laya_capture_reasons",
        "Agent event stream" => "events",
        _ => return None,
    };
    let row = json!({
        "id":"fixture-id", "request_id":"request-123", "trace_id":"trace-123",
        "task_id":"task-123", "job_id":"job-123", "work_id":"work-123",
        "record_id":"record-123", "lease_id":"lease-123", "session_id":"session-123",
        "name":"Long descriptive workspace – vývoj a ověřování",
        "title":"Long descriptive workspace – vývoj a ověřování",
        "goal":"Long descriptive workspace – vývoj a ověřování",
        "project":"Long descriptive workspace – vývoj a ověřování",
        "root":"/projects/long-directory-name/another-long-directory-name/workspace",
        "path":"/projects/long-directory-name/another-long-directory-name/workspace",
        "action":"local_ai_repo", "agent":"Codex", "owner":"Team",
        "status":"active", "state":"running", "lifecycle":"active",
        "type":"mcp", "model":"model:latest", "calls":12, "failures":1,
        "duration_ms":1200, "p95_ms":1200, "success_rate":95.0,
        "created_at":"2026-12-13T10:00:00Z", "updated_at":"2026-12-13T10:00:00Z",
        "status_code":200, "success":true
    });
    let mut snapshot = json!({"success":true,"enabled":true,"complete":true});
    let mut cursor = &mut snapshot;
    for segment in path.split('/') {
        if cursor.is_null() {
            *cursor = json!({});
        }
        cursor = &mut cursor[segment];
    }
    *cursor = json!([row]);
    Some(snapshot)
}

#[test]
fn populated_views_keep_text_inside_the_window() {
    let name = "Workspace with a long descriptive name – vývoj a ověřování";
    let root = "/projects/long-directory-name/another-long-directory-name/workspace";
    let mut overflow = Vec::new();
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        for size in [
            egui::vec2(640.0, 480.0),
            egui::vec2(837.0, 660.0),
            egui::vec2(1024.0, 768.0),
            egui::vec2(1600.0, 900.0),
        ] {
            for route in [
                "Projects",
                "Search workspaces",
                "Tasks",
                "Endpoint analytics",
                "Plans",
                "Requests",
                "Model inventory",
                "Overview",
            ] {
                let mut app = Desktop::new();
                app.locale = locale;
                app.repo = root.into();
                app.service = Some(true);
                app.auto_probe = false;
                app.auto_log = false;
                app.installation_open = false;
                (app.page, app.view) = view_destination(route).unwrap();
                app.snapshot_view = route.into();
                app.snapshot = Some(match route {
                    "Projects" => json!({"success":true,"enabled":true,"paused":false,"projects":[
                        {"project":name,"root":root,"status":"running","phase":"files","phase_progress_measured":true,"overall_progress_pct":40.0,"files":20}
                    ]}),
                    "Search workspaces" => {
                        json!({"success":true,"total":1,"limit":100,"offset":0,"workspaces":[
                            {"project":name,"root":root,"verified_at":"2026-12-13T10:00:00Z"}
                        ]})
                    }
                    "Tasks" => json!({"success":true,"tasks":[
                        {"task_id":"task_exact","goal":name,"status":"active","owner":"Team","checkpoint":{"next_action":root}}
                    ]}),
                    "Plans" => json!({"success":true,"plans":[
                        {"id":"plan_exact","title":name,"lifecycle":"active","task_count":2}
                    ],"offset":0,"limit":100,"has_more":false,"partial":false,"complete":true}),
                    "Requests" => json!({"success":true,"enabled":true,"timeline":[
                        {"request_id":"request_exact","project":name,"action":"local_ai_repo","status_code":200}
                    ],"has_more":false}),
                    "Model inventory" => json!({"object":"list","data":[{"id":name}]}),
                    "Overview" => {
                        json!({"hub_online":true,"observability":{"active_request_count":3},
                        "dependency_status":{"scheduler":{"degraded":true}}})
                    }
                    _ => json!({"success":true,"items":[
                        {"name":name,"type":"mcp","calls":4,"fail_calls":1,"p95_ms":1200,"issues":["failing","slow"]}
                    ]}),
                });
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let input = || egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    focused: false,
                    ..Default::default()
                };
                let _ = run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
                let output = run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
                if route != "Overview" && route != "Requests" {
                    let exposes_name = |output: &egui::FullOutput| {
                        output.platform_output.accesskit_update.as_ref().is_some_and(|tree| {
                            tree.nodes.iter().any(|(_, node)| {
                                node.label().or_else(|| node.value())
                                    .is_some_and(|label| label.contains(name))
                            })
                        })
                    };
                    let mut visible = exposes_name(&output);
                    // A scrollable page may place its first record below the fold.
                    for _ in 0..8 {
                        if visible {
                            break;
                        }
                        let mut scroll = input();
                        scroll.events = vec![
                            egui::Event::PointerMoved(egui::pos2(size.x * 0.6, size.y - 80.0)),
                            egui::Event::MouseWheel {
                                unit: egui::MouseWheelUnit::Point,
                                delta: egui::vec2(0.0, -180.0),
                                phase: egui::TouchPhase::Move,
                                modifiers: egui::Modifiers::NONE,
                                source: egui::MouseWheelSource::Wheel,
                            },
                        ];
                        let frame = run_ui_frame(&ctx, scroll, |ui| app.render_ui(ui));
                        visible = exposes_name(&frame);
                        let frame = run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
                        visible |= exposes_name(&frame);
                    }
                    assert!(
                        visible,
                        "{route} must expose the populated fixture at {size:?} in {locale:?} after scrolling"
                    );
                }
                for shape in &output.shapes {
                    if let egui::Shape::Text(text) = &shape.shape {
                        let rect = text.galley.rect.translate(text.pos.to_vec2());
                        let clip = shape.clip_rect;
                        if rect.intersects(clip)
                            && rect.bottom() > 0.0
                            && rect.top() < size.y
                            && (rect.left() < clip.left() - 4.0
                                || rect.right() > clip.right() + 4.0)
                        {
                            overflow.push(format!(
                                "{route} {locale:?} {size:?} {:?} {rect:?} {clip:?}",
                                text.galley.text()
                            ));
                        }
                    }
                }
            }
        }
    }
    assert!(
        overflow.is_empty(),
        "Clipped inventory text: {}",
        overflow.join("\n")
    );
}

#[test]
fn every_route_renders_at_wide_and_compact_sizes_in_both_languages() {
    let mut overflow = Vec::new();
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        for size in [
            egui::vec2(640.0, 480.0),
            egui::vec2(837.0, 660.0),
            egui::vec2(1024.0, 768.0),
            egui::vec2(1600.0, 900.0),
        ] {
            for (page, (_, views)) in PAGES.iter().enumerate() {
                for (view, name) in views.iter().enumerate() {
                    for populated in [false, true] {
                        let snapshot = populated.then(|| populated_snapshot(name)).flatten();
                        let mut app = Desktop::new();
                        app.locale = locale;
                        app.repo = "/fixture/project".into();
                        app.service = Some(true);
                        app.auto_probe = false;
                        app.auto_log = false;
                        app.auto_live = false;
                        app.active_requests_follow = false;
                        app.activity_follow = false;
                        app.installation_open = false;
                        app.page = page;
                        app.view = view;
                        if let Some(snapshot) = snapshot {
                            app.snapshot_view = (*name).into();
                            app.snapshot = Some(snapshot);
                        }
                        let ctx = egui::Context::default();
                        theme::install(&ctx);
                        ctx.enable_accesskit();
                        let input = || egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                            focused: false,
                            ..Default::default()
                        };
                        let _ = run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
                        let output = run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
                        assert!(!output.shapes.is_empty(), "{name} at {size:?}");
                        for shape in &output.shapes {
                            if let egui::Shape::Text(text) = &shape.shape {
                                let rect = text.galley.rect.translate(text.pos.to_vec2());
                                let clip = shape.clip_rect;
                                if rect.intersects(clip)
                                    && rect.bottom() > 0.0
                                    && rect.top() < size.y
                                    && (rect.left() < clip.left() - 4.0
                                        || rect.right() > clip.right() + 4.0)
                                {
                                    overflow.push(format!(
                                    "{name} {locale:?} {size:?} text {:?} {rect:?} clipped by {clip:?}",
                                    text.galley.text()
                                ));
                                }
                            }
                        }
                        let tree = output
                            .platform_output
                            .accesskit_update
                            .expect("accessible UI");
                        for (_, node) in &tree.nodes {
                            if node.role() != egui::accesskit::Role::Button {
                                continue;
                            }
                            if let Some(bounds) = node.bounds() {
                                if bounds.y1 > 0.0
                                    && bounds.y0 < size.y as f64
                                    && (bounds.x0 < -2.0 || bounds.x1 > size.x as f64 + 2.0)
                                {
                                    overflow.push(format!(
                                        "{name} {locale:?} {size:?} {:?} {bounds:?}",
                                        node.label()
                                    ));
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    assert!(
        overflow.is_empty(),
        "Controls or text outside their bounds: {}",
        overflow.join("\n")
    );
}
