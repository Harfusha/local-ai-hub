use super::*;

fn observed(project: Value) -> Value {
    json!({"success":true, "enabled":true, "paused":false, "projects":[project]})
}

fn app(snapshot: Value) -> Desktop {
    let mut app = Desktop::new();
    app.auto_probe = false;
    app.install.root = "/nonexistent-archive-ui-test-installation".into();
    (app.page, app.view) = view_destination("Project and diagnostics archives").unwrap();
    app.repo = "/repo".into();
    app.snapshot_view = app.current().into();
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
    width: f32,
    events: Vec<egui::Event>,
) -> egui::FullOutput {
    crate::run_ui_frame(
        ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(width, 1600.0),
            )),
            events,
            ..Default::default()
        },
        |ui| app.transfers(ui, ctx),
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

#[test]
fn export_readiness_requires_a_successful_exact_project_observation() {
    let complete = observed(json!({"root":"/repo", "status":"complete"}));
    assert_eq!(
        export_index("", Some(&complete)).state,
        ExportIndexState::NoProject
    );
    assert_eq!(export_index("/repo", None).state, ExportIndexState::Unknown);
    assert_eq!(
        export_index("/repo", Some(&complete)).state,
        ExportIndexState::Complete
    );
    assert_eq!(
        export_index("/repo/", Some(&complete)).state,
        ExportIndexState::Complete
    );
    for invalid in [
        json!({"projects":[{"root":"/repo", "status":"complete"}]}),
        json!({"success":false, "projects":[{"root":"/repo", "status":"complete"}]}),
        json!({"success":true, "outcome_unknown":true, "projects":[{"root":"/repo", "status":"complete"}]}),
        json!({"success":true}),
        observed(json!({"root":"/repo-other", "status":"complete", "git_common_dir":"/repo/.git"})),
        json!({"success":true, "projects":[{"root":"/repo", "status":"complete"}, {"root":"/repo", "status":"running"}]}),
    ] {
        let index = export_index("/repo", Some(&invalid));
        assert_eq!(index.state, ExportIndexState::Unknown, "{invalid}");
        assert!(index.project.is_none());
    }
    assert_eq!(
        export_index("/repo", Some(&json!({"success":true,"projects":[]}))).state,
        ExportIndexState::Unregistered
    );
}

#[test]
fn export_readiness_uses_resolved_paths_only_for_the_observed_selected_root() {
    let mut snapshot = observed(json!({"root":"/canonical/project", "status":"complete"}));
    snapshot["desktop_project_scope"] = json!({
        "selected_root":"~/project-link", "resolved_root":"/canonical/project",
    });
    assert_eq!(
        export_index("~/project-link", Some(&snapshot)).state,
        ExportIndexState::Complete
    );
    assert_eq!(
        export_index("/canonical/project", Some(&snapshot)).state,
        ExportIndexState::Unknown
    );
    assert_eq!(
        export_index("~/another-project", Some(&snapshot)).state,
        ExportIndexState::Unknown
    );
    snapshot["desktop_project_scope"]["resolved_root"] = json!("/canonical/project-other");
    assert_eq!(
        export_index("~/project-link", Some(&snapshot)).state,
        ExportIndexState::Unknown
    );
    snapshot["desktop_project_scope"]["resolved_root"] = Value::Null;
    assert_eq!(
        export_index("~/project-link", Some(&snapshot)).state,
        ExportIndexState::Unknown
    );
}

#[test]
fn export_readiness_preserves_partial_failed_missing_and_stale_states() {
    for (project, expected) in [
        (json!({"root":"/repo"}), ExportIndexState::Unknown),
        (
            json!({"root":"/repo", "status":"future-state", "phase":"complete"}),
            ExportIndexState::Unknown,
        ),
        (
            json!({"root":"/repo", "status":"running", "overall_progress_pct":100}),
            ExportIndexState::Partial,
        ),
        (
            json!({"root":"/repo", "status":"paused"}),
            ExportIndexState::Partial,
        ),
        (
            json!({"root":"/repo", "status":"degraded"}),
            ExportIndexState::Partial,
        ),
        (
            json!({"root":"/repo", "status":"unavailable"}),
            ExportIndexState::Unknown,
        ),
        (
            json!({"root":"/repo", "status":"waiting"}),
            ExportIndexState::Partial,
        ),
        (
            json!({"root":"/repo", "status":"error", "phase":"complete"}),
            ExportIndexState::NeedsAttention,
        ),
        (
            json!({"root":"/repo", "status":"complete", "root_available":false}),
            ExportIndexState::MissingFolder,
        ),
        (
            json!({"root":"/repo", "status":"complete", "stale":true}),
            ExportIndexState::Stale,
        ),
    ] {
        assert_eq!(
            export_index("/repo", Some(&observed(project))).state,
            expected
        );
    }
    let stale = json!({"success":true, "snapshot_stale":true, "projects":[{"root":"/repo","status":"complete","files":15}]});
    let index = export_index("/repo", Some(&stale));
    assert_eq!(index.state, ExportIndexState::Stale);
    assert_eq!(
        export_count(
            index.project.unwrap(),
            "files",
            crate::settings::Locale::English
        ),
        "15"
    );
    assert_eq!(
        export_index(
            "/repo",
            Some(&json!({"success":true,"snapshot_stale":true,"projects":[]}))
        )
        .state,
        ExportIndexState::Stale
    );
}

#[test]
fn export_progress_and_counts_keep_missing_measurements_distinct_from_zero() {
    assert_eq!(
        export_count(&json!({}), "files", crate::settings::Locale::English),
        "Not reported"
    );
    assert_eq!(
        export_count(
            &json!({"files":0}),
            "files",
            crate::settings::Locale::English
        ),
        "0"
    );
    for count in [json!(-1), json!(1.5), json!("12"), Value::Null] {
        assert_eq!(
            export_count(
                &json!({"files":count}),
                "files",
                crate::settings::Locale::English
            ),
            "Not reported"
        );
    }
    assert_eq!(export_progress(&json!({"overall_progress_pct":100})), None);
    assert_eq!(
        export_progress(&json!({"phase_progress_measured":false,"overall_progress_pct":100})),
        None
    );
    assert_eq!(
        export_progress(&json!({"phase_progress_measured":true,"overall_progress_pct":0})),
        Some(0.0)
    );
    assert_eq!(
        export_progress(&json!({"phase_progress_measured":true,"overall_progress_pct":101})),
        None
    );
}

#[test]
fn export_workspace_shows_observed_contents_with_bounded_actions_at_both_widths() {
    for width in [420.0, 920.0] {
        let mut app = app(observed(
            json!({"root":"/repo", "status":"running", "files":12,
            "file_cards":0, "rag_files":8, "rag_chunks":44,
            "phase_progress_measured":true, "overall_progress_pct":63}),
        ));
        app.archive_path = "/tmp/project.zip".into();
        let output = frame(&mut app, &context(), width, vec![]);
        let text = labels(&output);
        for label in [
            "Partial index",
            "File references",
            "File cards",
            "Processed search files",
            "Search chunks",
            "12",
            "0",
            "8",
            "44",
        ] {
            assert!(
                text.contains(&label),
                "Missing {label} at {width}: {text:?}"
            );
        }
        assert!(text.iter().any(|value| value.contains("63%")));
        assert!(!text.contains(&"Indexing complete"));
        for (_, node) in &output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
        {
            if node.role() == egui::accesskit::Role::Button {
                if let Some(bounds) = node.bounds() {
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "Button {:?} outside width {width}: {bounds:?}",
                        node.label()
                    );
                }
            }
        }
    }
}

#[test]
fn partial_index_export_stages_the_existing_exact_confirmation_without_a_transfer() {
    let mut app = app(observed(
        json!({"root":"/repo", "status":"running", "files":3}),
    ));
    app.archive_path = "/tmp/partial.zip".into();
    let ctx = context();
    let _ = frame(&mut app, &ctx, 800.0, vec![]);
    let output = frame(&mut app, &ctx, 800.0, vec![]);
    let bounds = output
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .into_iter()
        .find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button && node.label() == Some("Export project"))
                .then(|| node.bounds())
                .flatten()
        })
        .unwrap();
    let pos = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        frame(
            &mut app,
            &ctx,
            800.0,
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
    let pending = app
        .pending
        .as_ref()
        .expect("An explicit export review must be staged");
    assert_eq!(pending.payload["op"], "bundle_export");
    assert_eq!(pending.payload["args"]["root"], "/repo");
    assert_eq!(pending.payload["args"]["file"], "/tmp/partial.zip");
    assert!(app.operations.is_empty());
}

#[test]
fn another_workspace_or_export_receipt_does_not_claim_index_completeness() {
    for view in ["Projects", "Export project", "Overview"] {
        let mut app = app(observed(
            json!({"root":"/repo", "status":"complete", "files":123}),
        ));
        app.snapshot_view = view.into();
        let output = frame(&mut app, &context(), 800.0, vec![]);
        let text = labels(&output);
        assert!(text.contains(&"Index status unavailable"));
        assert!(!text.contains(&"Indexing complete"));
        assert!(!text.contains(&"123"));
    }
}

#[test]
fn export_receipt_keeps_only_recent_index_readiness_for_the_same_project() {
    let status = observed(json!({"root":"/repo", "status":"complete"}));
    for (view, root, age, service, readiness) in [
        ("Export project", "/repo", Duration::ZERO, true, true),
        ("Export project", "/other", Duration::ZERO, true, false),
        (
            "Export project",
            "/repo",
            inventory_prefetch::FRESH_FOR,
            true,
            false,
        ),
        ("Export project", "/repo", Duration::ZERO, false, false),
        ("Import project", "/repo", Duration::ZERO, true, false),
    ] {
        let receipt = json!({"success":true, "file":"/tmp/archive.zip"});
        let mut app = app(receipt.clone());
        app.snapshot_view = view.into();
        app.repo = root.into();
        app.service = Some(service);
        app.archive_index_observation = Some((Instant::now() - age, status.clone()));
        let output = frame(&mut app, &context(), 800.0, vec![]);
        assert_eq!(labels(&output).contains(&"Indexing complete"), readiness);
        assert_eq!(app.snapshot.as_ref(), Some(&receipt));
    }
}

#[test]
fn archive_actions_are_visible_before_readiness_in_compact_and_full_windows() {
    for (width, height) in [(800.0, 600.0), (1280.0, 800.0)] {
        let mut app = app(observed(
            json!({"root":"/repo", "status":"running", "files":240,
            "file_cards":180, "rag_files":190, "rag_chunks":1080,
            "phase_progress_measured":true, "overall_progress_pct":78,
            "active_detail":"Indexing current project files"}),
        ));
        app.archive_path = "/tmp/reviewed-project.zip".into();
        let ctx = context();
        let mut output = None;
        for _ in 0..3 {
            output = Some(crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, height),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            ));
        }
        let output = output.unwrap();
        let tree = output.platform_output.accesskit_update.unwrap();
        let readiness = tree.nodes.iter().find_map(|(_, node)| {
            (node.label() == Some("Project export readiness"))
                .then(|| node.bounds())
                .flatten()
        });
        for label in [
            "Export project",
            "Import project",
            "Export encrypted diagnostics",
        ] {
            let button = tree
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button && node.label() == Some(label))
                        .then_some(node)
                })
                .unwrap_or_else(|| panic!("Missing {label} at {width}×{height}"));
            let bounds = button.bounds().unwrap();
            assert!(!button.is_disabled(), "Disabled {label}");
            assert!(
                bounds.y0 > 0.0 && bounds.y1 <= f64::from(height) - 25.0,
                "{label} needs scrolling at {width}×{height}: {bounds:?}"
            );
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                "{label}: {bounds:?}"
            );
            if let Some(readiness) = readiness {
                assert!(bounds.y1 < readiness.y0, "{label} appears after readiness");
            }
        }
        assert!(app.operations.is_empty());
    }
}
