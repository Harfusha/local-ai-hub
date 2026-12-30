use super::*;

fn observed(project: Value) -> Value {
    json!({"success":true, "enabled":true, "paused":false, "projects":[project]})
}

fn app(snapshot: Value) -> Desktop {
    let mut app = Desktop::ready_for_test();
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
    let mode_id = transfer_mode_id(app.scope_id);
    if ctx.data(|data| data.get_temp::<usize>(mode_id)).is_none() {
        ctx.data_mut(|data| data.insert_temp(mode_id, TransferMode::Export.index()));
    }
    let mode = ctx
        .data(|data| data.get_temp::<usize>(mode_id))
        .map(TransferMode::from_index)
        .unwrap_or_default();
    if let Some(path_id) = transfer_path_id(app.scope_id, mode) {
        if ctx.data(|data| data.get_temp::<String>(path_id)).is_none() {
            ctx.data_mut(|data| data.insert_temp(path_id, app.archive_path.clone()));
        }
    }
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

fn frame_with_draft_dialogs(
    app: &mut Desktop,
    ctx: &egui::Context,
    width: f32,
    events: Vec<egui::Event>,
) -> egui::FullOutput {
    let mode_id = transfer_mode_id(app.scope_id);
    let mode = ctx
        .data(|data| data.get_temp::<usize>(mode_id))
        .map(TransferMode::from_index)
        .unwrap_or_default();
    if let Some(path_id) = transfer_path_id(app.scope_id, mode) {
        if ctx.data(|data| data.get_temp::<String>(path_id)).is_none() {
            ctx.data_mut(|data| data.insert_temp(path_id, app.archive_path.clone()));
        }
    }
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
        |ui| {
            app.transfers(ui, ctx);
            app.draft_dialogs(ctx);
        },
    )
}

fn seed_transfer(
    ctx: &egui::Context,
    scope_id: u64,
    mode: TransferMode,
    export_path: &str,
    restore_path: &str,
) {
    ctx.data_mut(|data| {
        data.insert_temp(transfer_mode_id(scope_id), mode.index());
        data.insert_temp(
            transfer_path_id(scope_id, TransferMode::Export).unwrap(),
            export_path.to_owned(),
        );
        data.insert_temp(
            transfer_path_id(scope_id, TransferMode::Restore).unwrap(),
            restore_path.to_owned(),
        );
    });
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
fn export_project_overview_labels_every_count_and_preserves_unknown() {
    use crate::settings::Locale;
    for (width, locale, metrics) in [
        (390.0, Locale::English, ["File references", "0", "Processed search files", "7", "File cards", "Not reported"]),
        (900.0, Locale::Czech, ["Odkazy na soubory", "Odkazy na soubory · 0", "Zpracovan\u{e9} soubory pro vyhled\u{e1}v\u{e1}n\u{ed}", "Zpracované soubory pro vyhledávání · 7", "Karty soubor\u{16f}", "Karty souborů · Neuvedeno"]),
    ] {
        let ctx = context();
        let projects = [json!({"root":"/repo","project":"Example","status":"ready","files":0,"rag_files":7})];
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(width, 420.0))),
                ..Default::default()
            },
            |ui| {
                assert!(render_export_project_overview(ui, &projects, "/repo", true, locale).is_none());
            },
        );
        let visible = labels(&output);
        for metric in metrics {
            assert!(visible.contains(&metric), "missing {metric:?}: {visible:?}");
        }
    }
}

#[test]
fn export_project_overview_wide_rows_label_all_counts_in_english_and_czech() {
    use crate::settings::Locale;

    let projects = [json!({
        "root":"/workspace/alpha/Shared", "status":"ready",
        "files":2, "rag_files":7, "file_cards":3
    })];
    for (locale, expected) in [
        (
            Locale::English,
            [
                "File references · 2",
                "Processed search files · 7",
                "File cards · 3",
            ],
        ),
        (
            Locale::Czech,
            [
                "Odkazy na soubory · 2",
                "Zpracované soubory pro vyhledávání · 7",
                "Karty souborů · 3",
            ],
        ),
    ] {
        let ctx = context();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 240.0),
                )),
                ..Default::default()
            },
            |ui| {
                assert!(render_export_project_overview(
                    ui,
                    &projects,
                    "/workspace/alpha/Shared",
                    true,
                    locale,
                )
                .is_none());
            },
        );
        let visible = labels(&output);
        for label in expected {
            assert!(visible.contains(&label), "missing {label:?}: {visible:?}");
        }
    }
}

#[test]
fn export_project_overview_aligns_shared_desktop_columns_and_full_project_identity() {
    let ctx = context();
    let projects = [
        json!({
            "root":"/workspace/alpha/Shared", "status":"ready",
            "files":2, "rag_files":7, "file_cards":3
        }),
        json!({
            "root":"/workspace/beta/Shared", "status":"paused",
            "files":4, "rag_files":5, "file_cards":6
        }),
    ];
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 420.0),
            )),
            ..Default::default()
        },
        |ui| {
            assert!(
                render_export_project_overview(ui, &projects, "/workspace/alpha/Shared", true, crate::settings::Locale::English)
                    .is_none()
            );
        },
    );
    let update = output.platform_output.accesskit_update.as_ref().unwrap();
    let bounds = |label: &str| {
        update
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing {label}"))
    };
    assert!(labels(&output).contains(&"Path"));
    assert!(labels(&output).contains(&"Index status"));
    for (name, root, action) in [
        (
            "alpha / Shared · /workspace/alpha/Shared",
            "/workspace/alpha/Shared",
            "Current project · /workspace/alpha/Shared",
        ),
        (
            "beta / Shared · /workspace/beta/Shared",
            "/workspace/beta/Shared",
            "Use for export · /workspace/beta/Shared",
        ),
    ] {
        let project = bounds(name);
        assert!(
            update.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(action)
                    && node.bounds().is_some_and(|rect| {
                        ((rect.y0 + rect.y1) / 2.0 - (project.y0 + project.y1) / 2.0).abs() <= 5.0
                    })
            }),
            "missing export action aligned with {root}"
        );
    }
    assert_eq!(labels(&output).iter().filter(|label| **label == "File references").count(), 1);
    let header = bounds("File references");
    for count in ["File references · 2", "File references · 4"] {
        let value = bounds(count);
        assert!((header.x0 - value.x0).abs() <= 3.0, "header/value column mismatch: {header:?}, {value:?}");
    }
}

#[test]
fn export_project_actions_have_distinct_exact_root_names_in_both_locales_and_layouts() {
    use crate::settings::Locale;
    let roots = ["/workspace/alpha/Shared", "/workspace/beta/Shared", "/workspace/žlutý/Shared"];
    let projects = roots.map(|root| json!({"root": root, "status": "ready"}));

    for width in [390.0, 1000.0] {
        for (locale, current, action) in [
            (Locale::English, "Current project", "Use for export"),
            (Locale::Czech, "Aktuální projekt", "Použít pro export"),
        ] {
            for can_select in [false, true] {
                let ctx = context();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO, egui::vec2(width, 1200.0),
                        )),
                        ..Default::default()
                    },
                    |ui| {
                        assert!(render_export_project_overview(
                            ui, &projects, roots[0], can_select, locale,
                        ).is_none());
                    },
                );
                let update = output.platform_output.accesskit_update.as_ref().unwrap();
                for (index, root) in roots.iter().enumerate() {
                    let expected = format!("{} · {}", if index == 0 { current } else { action }, root);
                    assert_eq!(
                        update.nodes.iter().filter(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(expected.as_str())
                        }).count(),
                        1,
                        "missing or ambiguous action {expected} at {width}",
                    );
                }
                assert!(!update.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && matches!(node.label(), Some(label) if label == current || label == action)
                }));
            }
        }
    }
}

#[test]
fn export_project_status_uses_compact_desktop_copy_and_preserves_full_accessible_state() {
    use crate::settings::Locale;
    for (state, locale, compact, full) in [
        ("paused", Locale::English, "Paused", "Indexing paused"),
        ("paused", Locale::Czech, "Pozastaveno", "Indexování je pozastavené"),
        ("waiting", Locale::English, "Waiting", "Waiting to index"),
        ("waiting", Locale::Czech, "Čeká", "Čeká na indexování"),
    ] {
        let ctx = context();
        let projects = [json!({"root":"/workspace/alpha/Shared", "status":state})];
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 240.0),
                )),
                ..Default::default()
            },
            |ui| {
                assert!(render_export_project_overview(
                    ui,
                    &projects,
                    "",
                    true,
                    locale,
                )
                .is_none());
            },
        );
        assert!(labels(&output).contains(&full));
        assert!(output.shapes.iter().any(|clipped| match &clipped.shape {
            egui::Shape::Text(text) => text.galley.text() == compact,
            _ => false,
        }), "missing compact status {compact:?}");
    }
}

#[test]
fn paused_export_readiness_does_not_claim_indexing_continues() {
    let snapshot = observed(json!({"root":"/repo", "status":"paused"}));
    let index = export_index("/repo", Some(&snapshot));
    let ctx = context();
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(720.0, 240.0),
            )),
            ..Default::default()
        },
        |ui| render_export_index(ui, &index, Some(&snapshot), crate::settings::Locale::English),
    );
    let visible = labels(&output);
    assert!(visible.contains(&"Indexing paused"));
    assert!(visible.contains(&"Export includes only index data currently available."));
    assert!(!visible.contains(&"Available index data can be exported while indexing continues."));
}

#[test]
fn canceling_registered_project_switch_keeps_draft_root_and_export_path() {
    let mut app = app(json!({"success": true}));
    let old_scope = app.scope_id;
    let export_path = "/tmp/preserved-export.zip";
    app.archive_path = export_path.into();
    app.snapshot_view = "Projects".into();
    app.snapshot = Some(json!({
        "success": true,
        "projects": [
            {"root":"/repo", "status":"ready", "files":4, "rag_files":3, "file_cards":2},
            {"root":"/other", "status":"ready", "files":8, "rag_files":7, "file_cards":6}
        ]
    }));
    app.inventory_loaded_at = Some(std::time::Instant::now());

    let plan = json!({
        "success": true,
        "file_revision": "rev1",
        "plan": {
            "id": "plan_work",
            "title": "Release",
            "description": "Prepare a release",
            "tasks": {
                "task_ui": {
                    "title": "Review the UI",
                    "description": "Keep the current edit",
                    "acceptance_criteria": ["Keep the draft"]
                }
            }
        }
    });
    let mut draft = crate::plan_draft::PlanDraft::from_response(&plan, "plan_work", "task_ui")
        .unwrap();
    draft.edited.insert("title".into(), json!("Keep my work"));
    app.plan_draft = Some(draft);

    let ctx = context();
    seed_transfer(
        &ctx,
        app.scope_id,
        TransferMode::Export,
        export_path,
        "/tmp/restore.zip",
    );
    ctx.data_mut(|data| {
        data.insert_temp(transfer_project_picker_id(app.scope_id), true);
    });

    let output = frame_with_draft_dialogs(&mut app, &ctx, 800.0, vec![]);
    let bounds = output
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .into_iter()
        .find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Use for export · /other"))
            .then(|| node.bounds())
            .flatten()
        })
        .expect("registered project choice should be available");
    let pos = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        frame_with_draft_dialogs(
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
    assert!(app.drafts.pending.is_some());
    assert_eq!(app.repo, "/repo");
    assert_eq!(app.scope_id, old_scope);

    frame_with_draft_dialogs(
        &mut app,
        &ctx,
        800.0,
        vec![egui::Event::Key {
            key: egui::Key::Escape,
            physical_key: Some(egui::Key::Escape),
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        }],
    );
    frame_with_draft_dialogs(&mut app, &ctx, 800.0, vec![]);

    assert!(app.drafts.pending.is_none());
    assert_eq!(app.repo, "/repo");
    assert_eq!(app.scope_id, old_scope);
    assert_eq!(app.plan_draft.as_ref().unwrap().edited["title"], "Keep my work");
    assert_eq!(app.archive_path, export_path);
    assert_eq!(
        ctx.data(|data| {
            data.get_temp::<String>(transfer_path_id(old_scope, TransferMode::Export).unwrap())
        })
        .as_deref(),
        Some(export_path)
    );
    assert!(ctx
        .data(|data| data.get_temp::<PendingExportPath>(transfer_pending_export_path_id()))
        .is_none());
    assert!(ctx
        .data(|data| {
            data.get_temp::<String>(
                transfer_path_id(old_scope.wrapping_add(1), TransferMode::Export).unwrap(),
            )
        })
        .is_none());
}

#[test]
fn export_restore_and_maintenance_steps_have_english_and_czech_labels() {
    for (english, czech) in [
        ("Export", "Export"),
        ("Restore", "Obnova"),
        ("Maintenance", "Údržba"),
        ("Open maintenance", "Otevřít údržbu"),
        ("Export destination", "Cíl exportu"),
        ("Archive to restore", "Archiv k obnově"),
        (
            "Create a new archive at the selected ZIP path. Existing files are never overwritten.",
            "Vytvořte nový archiv na vybrané cestě ZIP. Existující soubory se nikdy nepřepisují.",
        ),
        (
            "Restore the selected archive into the selected project after reviewing the exact destination.",
            "Po kontrole přesného cíle obnovte vybraný archiv do zvoleného projektu.",
        ),
        (
            "ZIP restores saved index data (file references, cards, search records), not source files. Keep source files in the target folder.",
            "ZIP obnoví uložená indexovaná data (odkazy na soubory, karty a záznamy hledání), nikoli zdrojové soubory. Zdrojové soubory ponechte v cílové složce.",
        ),
        (
            "Picker cancelled. Previous path kept; no transfer started.",
            "Výběr zrušen. Předchozí cesta zůstala; přenos nebyl spuštěn.",
        ),
        (
            "You can cancel on the review screen before sending. Once import starts, it cannot be stopped here.",
            "Přenos můžete zrušit na obrazovce kontroly před odesláním. Po spuštění importu jej zde nelze zastavit.",
        ),
        (
            "You can cancel on the review screen before sending. Once export starts, it cannot be stopped here. The ZIP is published only after transfer and validation complete.",
            "Přenos můžete zrušit na obrazovce kontroly před odesláním. Po spuštění exportu jej zde nelze zastavit. ZIP se zveřejní až po dokončení přenosu a ověření.",
        ),
    ] {
        assert_eq!(
            translations::text(crate::settings::Locale::English, english),
            english
        );
        assert_eq!(
            translations::text(crate::settings::Locale::Czech, english),
            czech
        );
    }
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
fn export_confirmation_reports_partial_and_unverified_index_readiness_for_exact_root() {
    let app = app(observed(json!({"root":"/repo", "status":"running"})));
    let (partial, limited) = app.export_confirmation_notice("/repo");
    assert!(limited);
    assert!(partial.contains("Indexing is partial"));
    assert!(partial.contains("separate code symbols"));

    let (other_root, unverified) = app.export_confirmation_notice("/sibling");
    assert!(unverified);
    assert!(other_root.contains("unverified for this project"));
    assert!(!other_root.contains("Indexing is partial"));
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
    for (view, root, age, service, mode, readiness) in [
        ("Export project", "/repo", Duration::ZERO, true, TransferMode::Export, true),
        ("Export project", "/other", Duration::ZERO, true, TransferMode::Export, false),
        (
            "Export project",
            "/repo",
            inventory_prefetch::FRESH_FOR,
            true,
            TransferMode::Export,
            false,
        ),
        ("Export project", "/repo", Duration::ZERO, false, TransferMode::Export, false),
        ("Export project", "/repo", Duration::ZERO, true, TransferMode::Restore, false),
    ] {
        let receipt = json!({"success":true, "file":"/tmp/archive.zip"});
        let mut app = app(receipt.clone());
        app.snapshot_view = view.into();
        app.repo = root.into();
        app.service = Some(service);
        app.archive_index_observation = Some((Instant::now() - age, status.clone()));
        let ctx = context();
        seed_transfer(&ctx, app.scope_id, mode, "/tmp/out.zip", "/tmp/in.zip");
        let output = frame(&mut app, &ctx, 800.0, vec![]);
        assert_eq!(labels(&output).contains(&"Indexing complete"), readiness);
        assert_eq!(app.snapshot.as_ref(), Some(&receipt));
    }
}

#[test]
fn transfer_modes_show_only_their_own_actions() {
    for (mode, present, absent, readiness) in [
        (
            TransferMode::Export,
            ["Export project", "Export encrypted diagnostics"],
            ["Import project", "Open maintenance"],
            true,
        ),
        (
            TransferMode::Restore,
            ["Import project", "ZIP restores saved index data (file references, cards, search records), not source files. Keep source files in the target folder."],
            ["Export project", "Open maintenance"],
            false,
        ),
        (
            TransferMode::Maintenance,
            ["Open maintenance", "Maintenance"],
            ["Import project", "Export project"],
            false,
        ),
    ] {
        let mut app = app(observed(json!({"root":"/repo", "status":"running"})));
        let ctx = context();
        seed_transfer(&ctx, app.scope_id, mode, "/tmp/export.zip", "/tmp/restore.zip");
        let output = frame(&mut app, &ctx, 800.0, vec![]);
        let labels = labels(&output);
        for label in present {
            assert!(labels.contains(&label), "{mode:?} should show {label}");
        }
        for label in absent {
            assert!(!labels.contains(&label), "{mode:?} should hide {label}");
        }
        assert_eq!(labels.contains(&"Project export readiness"), readiness);
        if mode == TransferMode::Restore {
            assert!(labels.iter().any(|label| label.contains("Once import starts, it cannot be stopped here.")));
        }
    }
}

#[test]
fn picker_cancellation_feedback_persists_and_clears_on_edit_or_tab_change() {
    let mut app = app(json!({"success":true}));
    let ctx = context();
    seed_transfer(&ctx, app.scope_id, TransferMode::Restore, "/tmp/out.zip", "");
    let path_id = transfer_path_id(app.scope_id, TransferMode::Restore).unwrap();
    let status_id = transfer_picker_cancelled_id(path_id);
    update_transfer_picker_cancelled(&ctx, status_id, true, true, false);

    for _ in 0..2 {
        let output = frame(&mut app, &ctx, 420.0, vec![]);
        let visible = labels(&output);
        assert!(visible.contains(&"Picker cancelled. Previous path kept; no transfer started."));
        assert!(!visible.contains(&"Choose an existing ZIP file to continue."));
    }

    update_transfer_picker_cancelled(&ctx, status_id, false, false, true);
    let output = frame(&mut app, &ctx, 420.0, vec![]);
    let visible = labels(&output);
    assert!(!visible.contains(&"Picker cancelled. Previous path kept; no transfer started."));
    assert!(visible.contains(&"Choose an existing ZIP file to continue."));

    update_transfer_picker_cancelled(&ctx, status_id, true, true, false);
    clear_transfer_picker_cancelled(&ctx, app.scope_id);
    let output = frame(&mut app, &ctx, 420.0, vec![]);
    assert!(!labels(&output).contains(&"Picker cancelled. Previous path kept; no transfer started."));
}

#[test]
fn export_and_restore_keep_separate_project_scoped_paths() {
    let mut app = app(json!({"success":true}));
    let ctx = context();
    seed_transfer(&ctx, app.scope_id, TransferMode::Export, "/tmp/export.zip", "/tmp/restore.zip");

    frame(&mut app, &ctx, 800.0, vec![]);
    assert_eq!(app.archive_path, "/tmp/export.zip");

    ctx.data_mut(|data| data.insert_temp(transfer_mode_id(app.scope_id), TransferMode::Restore.index()));
    let restore = frame(&mut app, &ctx, 800.0, vec![]);
    assert_eq!(app.archive_path, "/tmp/restore.zip");
    let restore_labels = labels(&restore);
    assert!(restore_labels.contains(&"Archive to restore"));
    assert!(!restore_labels.contains(&"Export destination"));

    ctx.data_mut(|data| data.insert_temp(transfer_mode_id(app.scope_id), TransferMode::Export.index()));
    frame(&mut app, &ctx, 800.0, vec![]);
    assert_eq!(app.archive_path, "/tmp/export.zip");
}

#[test]
fn restore_shows_exact_target_once_and_uses_workspace_switcher_at_both_widths() {
    for (locale, target_label, project_label) in [
        (
            crate::settings::Locale::English,
            "Restore target: /workspace/alpha/Shared",
            "Project: alpha / Shared",
        ),
        (
            crate::settings::Locale::Czech,
            "Cíl obnovy: /workspace/alpha/Shared",
            "Projekt: alpha / Shared",
        ),
    ] {
        for width in [420.0, 920.0] {
            let mut app = app(json!({"success":true}));
            app.locale = locale;
            app.repo = "/workspace/alpha/Shared".into();
            let ctx = context();
            seed_transfer(
                &ctx,
                app.scope_id,
                TransferMode::Restore,
                "/tmp/export.zip",
                "/tmp/restore.zip",
            );

            let output = frame(&mut app, &ctx, width, vec![]);
            let labels = labels(&output);
            assert!(labels.contains(&target_label), "missing exact target at {width}: {labels:?}");
            assert!(labels.contains(&match locale {
                crate::settings::Locale::English => "Change project…",
                crate::settings::Locale::Czech => "Změnit projekt…",
            }), "missing project switch at {width}: {labels:?}");
            assert!(
                !labels.contains(&project_label),
                "duplicate project identity at {width}: {labels:?}"
            );
        }
    }
}
