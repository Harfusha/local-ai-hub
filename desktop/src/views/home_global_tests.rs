use super::*;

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
fn recent_request_roots_use_basename_and_remain_available_in_expanded_details() {
    let mut snapshot = observed();
    snapshot["observability"]["recent_http"] = json!([
        {"id":1,"root":"C:\\Users\\Adam\\repo","action":"local_ai_repo"},
        {"id":2,"root":"/worktrees/repo/","action":"local_ai_repo"},
        {"id":3,"root":"","action":"local_ai_repo"},
        {"id":4,"action":"local_ai_repo"}
    ]);
    let mut app = app(snapshot);
    let ctx = context();
    let size = egui::vec2(1200.0, 1800.0);
    let output = frame(&mut app, &ctx, size, vec![], false);
    let visible = labels(&output);
    assert!(visible.iter().filter(|label| **label == "repo").count() >= 2);
    assert!(visible.contains(&"Project not recorded"));
    assert!(!visible.contains(&"C:\\Users\\Adam\\repo"));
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
fn recent_request_label_handles_both_separators_and_roots() {
    assert_eq!(project_request_label("C:\\Users\\Adam\\repo\\"), "repo");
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

fn app(snapshot: Value) -> Desktop {
    let mut app = Desktop::new();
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

fn click(app: &mut Desktop, ctx: &egui::Context, label: &str, index: usize) {
    click_role(app, ctx, label, index, egui::accesskit::Role::Button);
}

fn click_role(
    app: &mut Desktop,
    ctx: &egui::Context,
    label: &str,
    index: usize,
    role: egui::accesskit::Role,
) {
    let size = egui::vec2(1200.0, 1800.0);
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
        count(
            component(Some(&snapshot), "scheduler", "scheduler"),
            "pending_jobs_total"
        ),
        "0"
    );
    assert_eq!(count(None, "pending_jobs_total"), "—");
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
    assert_eq!(count(component(Some(&degraded), "scheduler", "scheduler"), "inflight"), "2", "An unrelated failed dependency must not discard separately verified scheduler observations");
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
    let output = frame(
        &mut desktop,
        &ctx,
        egui::vec2(1200.0, 1800.0),
        vec![],
        false,
    );
    let visible = labels(&output);
    assert!(visible.contains(&"Registrované kořenové složky: 2 · Pracovní stromy: 1"));
    assert!(visible.iter().any(|label| {
        label.starts_with("Aktivní požadavky zahrnují všechny požadavky")
            && label.contains("seznam procházet po stránkách")
    }));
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
    let output = frame(&mut desktop, &ctx, egui::vec2(800.0, 620.0), vec![], false);
    let visible = labels(&output);
    assert!(
        visible
            .iter()
            .any(|text| text.contains("Registered folders 3")),
        "{visible:?}"
    );
    assert_eq!(
        visible
            .iter()
            .filter(|label| **label == "Browse projects")
            .count(),
        1,
        "{visible:?}"
    );
    assert!(!visible
        .iter()
        .any(|label| label.starts_with("Registered roots:")));
    assert!(visible.contains(&"Active requests"), "{visible:?}");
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
        {"root":"/projects/atlas", "project":"Atlas", "git_common_dir":"/projects/atlas/.git", "status":"ready"},
        {"root":"/worktrees/atlas-feature", "project":"Atlas", "git_common_dir":"/projects/atlas/.git", "is_worktree":true, "status":"running"}
    ]);
    let mut app = app(snapshot);
    let ctx = context();

    click_role(
        &mut app,
        &ctx,
        "Atlas · Registered roots: 2",
        0,
        egui::accesskit::Role::DisclosureTriangle,
    );
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let tree = output.platform_output.accesskit_update.as_ref().unwrap();
    for root in ["/projects/atlas", "/worktrees/atlas-feature"] {
        let label = format!("Open project · {root}");
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label.as_str())
            }),
            "Missing accessible action for {root}"
        );
    }

    click(&mut app, &ctx, "Open project · /worktrees/atlas-feature", 0);
    assert_eq!(app.repo, "/worktrees/atlas-feature");
}

#[test]
fn aggregate_home_shows_loading_only_during_initial_or_warming_load() {
    let warming = json!({"snapshot_warming":true});
    let unreported = json!({"success":true});
    let degraded = json!({"success":false,"degraded":true});
    assert!(project_inventory_loading(None, true));
    assert!(!project_inventory_loading(None, false));
    assert!(project_inventory_loading(Some(&warming), false));
    assert!(!project_inventory_loading(Some(&unreported), false));
    assert!(!project_inventory_loading(Some(&degraded), false));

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
    projects[0] = json!({"root":"/projects/gone", "project":"Gone", "status":"missing"});
    projects[1] = json!({"root":"/projects/unknown", "project":"Unknown", "status":"future"});
    let mut app = app(snapshot);
    let ctx = context();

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
        translations::text(crate::settings::Locale::Czech, "Indexing degraded"),
        "Indexování je omezené"
    );
    assert_eq!(
        translations::text(crate::settings::Locale::Czech, "Indexing unavailable"),
        "Indexování není dostupné"
    );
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
fn recent_request_action_names_are_hidden_until_technical_details_expand() {
    let mut app = app(observed());
    let ctx = context();
    let size = egui::vec2(1200.0, 1800.0);
    let _ = frame(&mut app, &ctx, size, vec![], false);
    let output = frame(&mut app, &ctx, size, vec![], false);
    let visible_labels = labels(&output);
    let tree = output.platform_output.accesskit_update.as_ref().unwrap();
    assert!(tree.nodes.iter().any(|(_, node)| {
        node.label() == Some("Technical details") || node.value() == Some("Technical details")
    }));
    assert!(!visible_labels
        .iter()
        .any(|label| label.starts_with("Action: local_ai_")));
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
    assert!(
        labels(&expanded).contains(&"Action: local_ai_work"),
        "{:?}",
        labels(&expanded)
    );
}

#[test]
fn overview_uses_both_prices_of_selected_profile_and_keeps_channel_signs() {
    let mut data = observed();
    let obs = &mut data["observability"];
    obs["active_pricing_profile"] = json!("active");
    obs["pricing_profiles"] =
        json!({"active": {"name": "Active profile"}, "selected": {"name": "Selected profile"}});
    obs["estimated_savings_usd"] = json!(999.0);
    obs["estimated_savings_pricing_mode"] = json!("input_output");
    obs["estimated_savings_by_pricing_profile"] = json!({
        "active": {"strict_min_usd": 13.0, "realistic_usd": 19.0},
        "selected": {"strict_min_usd": -0.5, "realistic_usd": 1.25}
    });
    obs["net_cloud_token_delta_est"] = json!(-60);
    obs["realistic_net_cloud_token_delta_est"] = json!(90);
    obs["gross_input_cloud_tokens_avoided_est"] = json!(20);
    obs["agent_tool_response_tokens_est"] = json!(50);
    obs["gross_output_cloud_tokens_avoided_est"] = json!(80);
    obs["agent_tool_request_tokens_est"] = json!(15);
    let mut app = app(data);
    app.selected_pricing_profile = "selected".into();
    let output = frame(
        &mut app,
        &context(),
        egui::vec2(1200.0, 900.0),
        vec![],
        false,
    );
    let labels = labels(&output);
    for expected in [
        "-$0.5000 / +$1.2500",
        "-60 / +90",
        "Input tokens: -30",
        "Output tokens: +65",
    ] {
        assert!(labels.contains(&expected), "{expected}: {labels:?}");
    }
    assert!(!labels.iter().any(|label| label.contains("999")));
}

#[test]
fn global_home_distinguishes_disabled_missing_warming_and_stale_data() {
    for (value, expected) in [
        (
            json!({"success":true,"hub_online":true}),
            "Project inventory not reported",
        ),
        (
            json!({"success":true,"hub_online":true,"snapshot_warming":true,"preprocessing":{"success":true,"projects":[]}}),
            "Overview warming · Counts have not been reported yet.",
        ),
        (
            json!({"success":true,"hub_online":true,"observability":{"enabled":false}}),
            "Request telemetry disabled",
        ),
        (
            json!({"success":true,"hub_online":true,"preprocessing":{"success":true,"enabled":false,"projects":[{"root":"/repo","status":"ready","root_available":true}]}}),
            "Indexing disabled",
        ),
        (
            json!({"success":true,"hub_online":true,"observability":{"enabled":true,"mode":"minimal","requests_total":0}}),
            "Detailed request history unavailable",
        ),
    ] {
        let mut app = app(value);
        let ctx = context();
        let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
        let text = labels(&output);
        assert!(text.contains(&expected), "Missing {expected}: {text:?}");
        assert!(!text.contains(&"No registered projects yet"));
        assert!(
            app.operations.is_empty(),
            "Rendering must not schedule extra reads"
        );
    }
    let mut value = observed();
    value["snapshot_stale"] = json!(true);
    value["observability"]["summary_cache_stale"] = json!(true);
    let mut app = app(value);
    let ctx = context();
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let text = labels(&output);
    assert!(text
        .contains(&"Last reported · Some observations are stale. Refresh before acting on them."));
    assert!(text.contains(&"Last reported · Request history is stale."));
    assert!(text.contains(&"Outcome unknown · HTTP 503"));
    assert!(text.contains(&"Failed · HTTP 200"));

    app.service = Some(false);
    let output = frame(&mut app, &ctx, egui::vec2(1200.0, 1800.0), vec![], false);
    let text = labels(&output);
    assert!(text.contains(&"Offline") && text.contains(&"Start Hub"));
    assert!(text.contains(
        &"Last reported · Showing cached observations. Refresh after the Hub reconnects."
    ));
    assert!(!text.contains(&"Online") && !text.contains(&"View all requests"));
    assert!(app.operations.is_empty());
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
    click(&mut app, &ctx, "View all requests", 0);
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
fn global_home_primary_action_opens_project_picker_without_fetching() {
    let mut app = app(observed());
    let ctx = context();

    click(&mut app, &ctx, "Choose project", 0);

    assert_eq!(app.current(), "Overview");
    assert!(app.repo.is_empty());
    assert!(app.shell.project_open);
    assert!(app.operations.is_empty());
}

#[test]
fn global_home_keeps_project_context_and_primary_action_in_compact_view() {
    let size = egui::vec2(390.0, 760.0);
    for (locale, title, action) in [
        (settings::Locale::English, "All projects", "Choose project"),
        (
            settings::Locale::Czech,
            "Všechny projekty",
            "Vybrat projekt",
        ),
    ] {
        let mut app = app(observed());
        app.locale = locale;
        let ctx = context();
        let _ = frame(&mut app, &ctx, size, vec![], false);
        let output = frame(&mut app, &ctx, size, vec![], false);
        let update = output.platform_output.accesskit_update.unwrap();
        let bounds = |label| {
            update
                .nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing Home control: {label}"))
        };
        let title = bounds(title);
        let action = bounds(action);
        assert!(title.y1 <= action.y0);
        assert!(action.x0 >= 0.0 && action.x1 <= f64::from(size.x));
        assert!(action.y0 >= 0.0 && action.y1 <= f64::from(size.y));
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
    let size = egui::vec2(1200.0, 1800.0);

    let output = frame(&mut app, &ctx, size, vec![], false);
    let text = labels(&output);
    assert!(text.contains(&"Next projects"), "{text:?}");
    assert!(text.contains(&"Page 1 of 2"), "{text:?}");
    assert!(text.contains(&"Browse projects"));
    assert!(text.contains(&"Open project · /archive/atlas-b"));
    assert!(text.contains(&"Open project · /projects/atlas-a"));
    assert!(text.contains(&"Open project · /worktrees/atlas-c"));
    assert!(text.contains(&"Worktree"));
    assert!(text.contains(&"Open project · /local/ember"));
    assert!(text.contains(&"Folder last reported missing"));
    assert!(!text.contains(&"Folder unavailable"));
    assert!(text.contains(&"Indexing disabled"));
    assert!(text
        .contains(&"Last reported · Some observations are stale. Refresh before acting on them."));
    assert!(output
        .platform_output
        .accesskit_update
        .as_ref()
        .unwrap()
        .nodes
        .iter()
        .any(|(_, node)| {
            node.label() == Some("Open project · /local/unavailable · Folder was last reported missing. Refresh projects to check again.")
                && node.is_disabled()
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
fn global_project_drilldown_keeps_duplicate_names_distinct_and_preserves_drafts() {
    let mut app = app(observed());
    let ctx = context();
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
    click(&mut app, &ctx, "Open project · /archive/atlas-b", 0);
    assert!(app.repo.is_empty());
    assert!(app.drafts.pending.is_some());
    assert_eq!(app.parked_plan_drafts[0].edited["title"], "Keep this draft");
    assert!(app.operations.is_empty());
}

#[test]
fn recent_request_link_preserves_full_identity_and_clears_unrelated_trace_filters() {
    let mut app = app(observed());
    app.trace_request_id = "previous-request".into();
    app.trace_kind = "unrelated-kind".into();
    app.trace_query = "unrelated-query".into();
    let ctx = context();
    click(
        &mut app,
        &ctx,
        "Find request trace · request-common-prefix-bbbbbbbb",
        0,
    );
    assert_eq!(app.current(), "Trace index");
    assert_eq!(app.trace_request_id, "request-common-prefix-bbbbbbbb");
    assert!(app.trace_kind.is_empty() && app.trace_query.is_empty());
    assert!(app.repo.is_empty());
}

#[test]
fn aggregate_primary_action_and_counts_fit_both_native_window_sizes_without_fetches() {
    for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
        let mut app = app(observed());
        let ctx = context();
        let _ = frame(&mut app, &ctx, size, vec![], true);
        let output = frame(&mut app, &ctx, size, vec![], true);
        for expected in [
            "Choose project",
            "View all requests",
            "Browse projects",
            "Active now",
            "Running Hub jobs",
            "Queued Hub jobs",
        ] {
            let bounds = output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(expected)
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
            output.shapes.iter().any(|clipped| match &clipped.shape {
                egui::Shape::Text(text) if text.galley.text() == "Choose project" => clipped
                    .clip_rect
                    .contains_rect(egui::Rect::from_min_size(text.pos, text.galley.size())),
                _ => false,
            }),
            "Primary action must be painted inside its actual clip"
        );
        assert!(app.operations.is_empty());
        assert!(app.pending.is_none());
    }
}
