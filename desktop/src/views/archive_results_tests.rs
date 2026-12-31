use super::*;
use super::import_indexing_message;

fn app(label: &str, receipt: Value) -> Desktop {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.install.root = "/nonexistent-archive-receipt-test-installation".into();
    (app.page, app.view) = view_destination("Project and diagnostics archives").unwrap();
    app.repo = "/current-draft-project".into();
    app.archive_path = "/current-draft.zip".into();
    app.snapshot_view = label.into();
    app.snapshot = Some(receipt);
    app
}

fn app_with_running_archive(
    label: &str,
    progress: Option<TransferProgress>,
) -> Desktop {
    let mut app = app(label, json!({}));
    let (_sender, receiver) = mpsc::channel();
    app.operations.push(RunningOperation {
        request_id: 77,
        scope_id: app.scope_id,
        key: "mutation:bundle_export:null".into(),
        conflict_scope: String::new(),
        label: "Export project".into(),
        mutating: true,
        lifecycle_restart: false,
        receiver,
    });
    if let Some(progress) = progress {
        app.transfer_progress.lock().unwrap().insert(77, progress);
    }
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
        |ui| {
            assert!(app.render_archive_result(ui, ctx));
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

fn click(app: &mut Desktop, ctx: &egui::Context, label: &str) -> egui::FullOutput {
    let _ = frame(app, ctx, 800.0, vec![]);
    let output = frame(app, ctx, 800.0, vec![]);
    let bounds = output
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .into_iter()
        .find_map(|(_, node)| {
            (node.label() == Some(label))
                .then(|| node.bounds())
                .flatten()
        })
        .unwrap_or_else(|| panic!("Missing {label}"));
    let pos = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    let mut output = None;
    for pressed in [true, false] {
        output = Some(frame(
            app,
            ctx,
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
        ));
    }
    output.unwrap()
}

#[test]
fn archive_outcomes_preserve_partial_failed_unknown_and_scope_conflicts() {
    for (receipt, expected) in [
        (
            json!({"success":true,"status":"complete"}),
            ArchiveOutcome::Complete,
        ),
        (
            json!({"success":false,"status":"incomplete","recovery_pending":true}),
            ArchiveOutcome::Incomplete,
        ),
        (
            json!({"success":false,"status":"cancelled"}),
            ArchiveOutcome::Cancelled,
        ),
        (
            json!({"success":false,"status":"canceled"}),
            ArchiveOutcome::Cancelled,
        ),
        (
            json!({"success":false,"cancelled":true}),
            ArchiveOutcome::Cancelled,
        ),
        (
            json!({"success":false,"status":"not_started"}),
            ArchiveOutcome::NotStarted,
        ),
        (
            json!({"success":false,"error":"invalid bundle"}),
            ArchiveOutcome::Failed,
        ),
        (
            json!({"success":true,"outcome_unknown":true}),
            ArchiveOutcome::Unknown,
        ),
        (
            json!({"success":true,"status":"staging"}),
            ArchiveOutcome::Unknown,
        ),
        (json!({"files_imported":25}), ArchiveOutcome::Unknown),
        (
            json!({"success":true,"desktop_transfer":{"operation":"diagnostics_export"}}),
            ArchiveOutcome::Unknown,
        ),
        (
            json!({"success":true,"desktop_transfer":{"http_status":500}}),
            ArchiveOutcome::Unknown,
        ),
        (
            json!({"success":true,"root":"/unexpected","desktop_transfer":{"root":"/reviewed"}}),
            ArchiveOutcome::Unknown,
        ),
    ] {
        assert_eq!(
            receipt_outcome(ArchiveKind::Import, &receipt),
            expected,
            "{receipt}"
        );
    }
    assert_eq!(
        receipt_outcome(ArchiveKind::Export, &json!({"success":true})),
        ArchiveOutcome::Unknown
    );
    assert_eq!(
        receipt_outcome(
            ArchiveKind::Export,
            &json!({"success":true,"file":"/saved.zip"})
        ),
        ArchiveOutcome::Complete
    );
    for receipt in [
        json!({"success":true,"file":"/saved.zip","desktop_transfer":{"file":"/other.zip"}}),
        json!({"success":true,"file":"/saved.zip","bytes":0}),
        json!({"success":true,"file":"/saved.zip","desktop_transfer":{"bytes":0}}),
        json!({"success":true,"file":"/saved.zip","bytes":12,"desktop_transfer":{"bytes":13}}),
    ] {
        assert_eq!(receipt_outcome(ArchiveKind::Export, &receipt), ArchiveOutcome::Unknown, "{receipt}");
    }
    assert_eq!(
        receipt_outcome(
            ArchiveKind::Export,
            &json!({"success":true,"file":"/saved.zip","bytes":12,"desktop_transfer":{"file":"/saved.zip","bytes":12}})
        ),
        ArchiveOutcome::Complete
    );
    assert_eq!(
        receipt_outcome(ArchiveKind::Import, &json!({"success":true,"status":"complete","root":"/reviewed"})),
        ArchiveOutcome::Complete
    );
    assert_eq!(archive_size(None), "Not reported");
    assert_eq!(archive_size(Some(0)), "0 bytes");
}

#[test]
fn archive_sizes_localize_czech_decimal_and_exact_byte_count() {
    use crate::settings::Locale;

    let cases = [
        (0, "0 bytes", "0 bajtů"),
        (1, "1 bytes", "1 bajt"),
        (2, "2 bytes", "2 bajty"),
        (3, "3 bytes", "3 bajty"),
        (4, "4 bytes", "4 bajty"),
        (5, "5 bytes", "5 bajtů"),
        (21, "21 bytes", "21 bajtů"),
        (1023, "1023 bytes", "1023 bajtů"),
        (1024, "1.0 KiB · 1024 bytes", "1,0 KiB · 1024 bajtů"),
        (1536, "1.5 KiB · 1536 bytes", "1,5 KiB · 1536 bajtů"),
        (1572864, "1.50 MiB · 1572864 bytes", "1,50 MiB · 1572864 bajtů"),
        (1610612736, "1.50 GiB · 1610612736 bytes", "1,50 GiB · 1610612736 bajtů"),
        (u64::MAX, "17179869184.00 GiB · 18446744073709551615 bytes", "17179869184,00 GiB · 18446744073709551615 bajtů"),
    ];
    for (bytes, english, czech) in cases {
        assert_eq!(archive_size_locale(Some(bytes), Locale::English), english);
        assert_eq!(archive_size_locale(Some(bytes), Locale::Czech), czech);
    }
    for locale in [Locale::English, Locale::Czech] {
        assert_eq!(archive_size_locale(None, locale), translations::text(locale, "Not reported"));
    }
}

#[test]
fn czech_import_receipt_displays_localized_archive_size_at_both_widths() {
    for width in [420.0, 920.0] {
        let mut app = app(
            "Import project",
            json!({
                "success":true, "status":"complete", "root":"/reviewed-project",
                "files_imported":12,
                "desktop_transfer":{"operation":"bundle_import","root":"/reviewed-project","file":"/observed-source.zip","bytes":1536,"http_status":200},
            }),
        );
        app.locale = crate::settings::Locale::Czech;
        let output = frame(&mut app, &context(), width, vec![]);
        let text = labels(&output);
        assert!(text.iter().any(|label| label.contains("1,5 KiB · 1536 bajtů")), "{text:?}");
        assert!(!text.iter().any(|label| label.contains("1536 bytes")), "{text:?}");
    }
}

#[test]
fn hub_reported_cancellation_is_labeled_as_a_receipt_not_an_available_action() {
    for (locale, title, next_step) in [
        (
            crate::settings::Locale::English,
            "Hub-reported cancellation",
            "Check the source and destination, including any partial result, before trying again.",
        ),
        (
            crate::settings::Locale::Czech,
            "Hub hlásí zrušení",
            "Před opakováním zkontrolujte zdroj, cíl i případný částečný výsledek.",
        ),
    ] {
        let mut app = app(
            "Import project",
            json!({"success":false,"status":"cancelled","desktop_transfer":{"operation":"bundle_import","root":"/reviewed","file":"/source.zip"}}),
        );
        app.locale = locale;
        let output = frame(&mut app, &context(), 420.0, vec![]);
        let labels = labels(&output);
        assert!(labels.contains(&title), "{labels:?}");
        assert!(labels.iter().any(|label| label.contains(next_step)), "{labels:?}");
        assert!(labels.contains(&"/reviewed"));
        assert!(labels.contains(&"/source.zip"));
    }
}

#[test]
fn import_receipt_uses_observed_paths_counts_and_cleanup_warning_at_both_widths() {
    for width in [420.0, 920.0] {
        let mut app = app(
            "Import project",
            json!({
                "success":true, "status":"complete", "root":"/reviewed-project",
                "files_imported":12, "cards_imported":0, "cleanup_pending":true,
                "desktop_transfer":{"operation":"bundle_import","root":"/reviewed-project","file":"/observed-source.zip","bytes":2048,"http_status":200},
            }),
        );
        let output = frame(&mut app, &context(), width, vec![]);
        let text = labels(&output);
        for expected in [
            "Import completed",
            "Cleanup pending",
            "Verify indexing in Projects",
            "/reviewed-project",
            "/observed-source.zip",
            "12",
            "0",
            "Not reported",
        ] {
            assert!(text.contains(&expected), "Missing {expected}: {text:?}");
        }
        assert!(!text.contains(&"/current-draft-project"));
        assert!(!text.contains(&"/current-draft.zip"));
        assert!(text.iter().any(|text| text.contains("2048 bytes")));
        assert!(text
            .iter()
            .any(|label| label.contains("Indexing status is unknown")));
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
                        "Outside width {width}: {:?}",
                        node.label()
                    );
                }
            }
        }
    }
}

#[test]
fn incomplete_import_shows_recovery_and_redacted_error_without_retry_action() {
    let mut app = app(
        "Import project",
        json!({
            "success":false,"status":"incomplete","recovery_pending":true,"import_id":"import-actual",
        "error":"Index restore failed",
            "desktop_transfer":{"operation":"bundle_import","root":"/reviewed","file":"/source.zip","bytes":132},
        }),
    );
    let output = frame(&mut app, &context(), 620.0, vec![]);
    let text = labels(&output);
    assert!(text.contains(&"Incomplete"));
    assert!(text
        .iter()
        .any(|value| value.contains("attempt recovery from the staged archive on startup")));
    assert!(text
        .iter()
        .any(|value| value.contains("this receipt does not confirm success")));
    assert!(text
        .iter()
        .any(|value| value.contains("Index restore failed")));
    assert!(text
        .iter()
        .all(|value| !value.contains("credential-fixture")));
    assert!(!text.contains(&"Import completed"));
    assert!(!text.contains(&"Retry"));
    assert!(!text.contains(&"0"));
    assert!(app.operations.is_empty());
    app.snapshot.as_mut().unwrap()["error"] =
        json!("Index restore failed: api_key=credential-fixture");
    let output = frame(&mut app, &context(), 620.0, vec![]);
    assert!(labels(&output)
        .iter()
        .all(|value| !value.contains("credential-fixture")));
}

#[test]
fn completed_import_verification_opens_projects_without_replaying_import() {
    let mut app = app(
        "Import project",
        json!({
            "success":true,"status":"complete","root":"/reviewed",
            "desktop_transfer":{"operation":"bundle_import","root":"/reviewed","file":"/source.zip"}
        }),
    );
    let output = click(&mut app, &context(), "Verify indexing in Projects");
    assert_eq!(app.current(), "Projects");
    assert!(!app.operations.iter().any(|operation| operation.key.contains("bundle_import")));
    let output_labels = labels(&output);
    assert!(!output_labels.contains(&"Import project"));
}

#[test]
fn import_receipt_indexing_copy_uses_known_fields_and_fails_closed_when_missing() {
    for (receipt, expected) in [
        (json!({"indexing_status":"queued","reindex_required":true}), "Indexing is queued"),
        (json!({"indexing_status":"not_configured","reindex_required":false}), "Indexing is not configured"),
        (json!({"indexing_status":"complete","reindex_required":false}), "Hub reports indexing complete"),
        (json!({"reindex_required":true}), "Reindexing is required"),
        (json!({"reindex_required":false}), "Reindexing was not reported as required"),
        (json!({"indexing_status":"future_state"}), "Indexing status is unknown"),
        (json!({}), "Indexing status is unknown"),
    ] {
        let message = import_indexing_message(&receipt);
        assert!(message.contains(expected), "{receipt}: {message}");
        assert!(message.starts_with("Only included index data was restored."));
    }
}

#[test]
fn copying_an_archive_path_uses_the_receipt_not_edited_inputs() {
    let mut app = app(
        "Export project",
        json!({"success":true,"file":"/actual/saved.zip","bytes":1024,
        "desktop_transfer":{"operation":"bundle_export","root":"/actual/project"}}),
    );
    let output = click(&mut app, &context(), "Copy ZIP path");
    assert!(output.platform_output.commands.iter().any(|command| matches!(command, egui::OutputCommand::CopyText(text) if text == "/actual/saved.zip")));
    assert_eq!(app.archive_path, "/current-draft.zip");
    assert_eq!(app.repo, "/current-draft-project");
    assert!(app.operations.is_empty());
}

#[test]
fn diagnostics_password_is_revealed_once_per_saved_receipt_including_raw_mode() {
    for raw in [false, true] {
        let mut app = app(
            "Export encrypted diagnostics",
            json!({"success":true,"file":"/support.zip","bytes":128,"archive_password":"fixture-secret-password"}),
        );
        app.raw_view = raw;
        let ctx = context();
        let output = frame(&mut app, &ctx, 620.0, vec![]);
        let text = labels(&output);
        assert!(text.contains(&"This encrypted archive may contain sensitive traces, paths, tasks, and memories. Store it privately and share it only with trusted recipients."));
        assert!(text.contains(&"Reveal archive password"));
        assert!(!text.contains(&"fixture-secret-password"));
        assert!(!text.contains(&"Copy archive password"));
        let output = click(&mut app, &ctx, "Reveal archive password");
        assert!(labels(&output).contains(&"fixture-secret-password"));
        let output = click(&mut app, &ctx, "Copy archive password");
        assert!(output.platform_output.commands.iter().any(|command| matches!(command, egui::OutputCommand::CopyText(text) if text == "fixture-secret-password")));
        let output = click(&mut app, &ctx, "Hide and discard archive password");
        assert!(!labels(&output).contains(&"fixture-secret-password"));
        assert!(!labels(&output).contains(&"Copy archive password"));
        assert!(app
            .snapshot
            .as_ref()
            .unwrap()
            .get("archive_password")
            .is_none());

        app.raw_view = !raw;
        let output = frame(&mut app, &ctx, 620.0, vec![]);
        let text = labels(&output);
        assert!(!text.contains(&"Reveal archive password"));
        assert!(!text.contains(&"Copy archive password"));
        assert!(!text.contains(&"fixture-secret-password"));
        assert!(!output
            .platform_output
            .commands
            .iter()
            .any(|command| matches!(command, egui::OutputCommand::CopyText(_))));

        app.snapshot = Some(
            json!({"success":true,"file":"/new-support.zip","bytes":256,"archive_password":"new-fixture-secret"}),
        );
        let output = frame(&mut app, &ctx, 620.0, vec![]);
        assert!(labels(&output).contains(&"Reveal archive password"));
        assert!(!labels(&output).contains(&"new-fixture-secret"));
        let output = click(&mut app, &ctx, "Reveal archive password");
        assert!(labels(&output).contains(&"new-fixture-secret"));
        assert!(!labels(&output).contains(&"fixture-secret-password"));
        assert!(app.operations.is_empty());
    }
}

#[test]
fn diagnostics_sensitivity_warning_is_accessible_in_czech() {
    let mut app = app(
        "Export encrypted diagnostics",
        json!({"success":true,"file":"/support.zip","bytes":128}),
    );
    app.locale = crate::settings::Locale::Czech;

    let ctx = context();
    let output = frame(&mut app, &ctx, 620.0, vec![]);
    let text = labels(&output);

    assert!(text.contains(&"Tento šifrovaný archiv může obsahovat citlivé stopy, cesty, úkoly a vzpomínky. Uchovávejte ho v soukromí a sdílejte jen s důvěryhodnými příjemci."));
}

#[test]
fn diagnostics_password_is_removed_before_background_result_retention() {
    let mut app = Desktop::ready_for_test();
    let completed = Completed {
        request_id: 71,
        scope_id: app.scope_id,
        view_id: app.view_id,
        label: "Export encrypted diagnostics".into(),
        result: Ok(json!({"success":true,"archive_password":"private-fixture-password"})),
        probe: false,
        live: false,
    };

    app.retain_background_result(completed);

    let saved = app
        .background_results
        .get(&71)
        .and_then(|result| result.result.as_ref().ok())
        .expect("background receipt should be retained");
    assert!(saved.get("archive_password").is_none());
}

#[test]
fn leaving_the_archive_receipt_discards_a_revealed_password() {
    for navigate in [false, true] {
        let mut app = app(
            "Export encrypted diagnostics",
            json!({"success":true,"file":"/support.zip","bytes":128,"archive_password":"fixture-secret-password"}),
        );
        let ctx = context();
        let output = click(&mut app, &ctx, "Reveal archive password");
        assert!(labels(&output).contains(&"fixture-secret-password"));

        if navigate {
            let archive = (app.page, app.view);
            let overview = view_destination("Overview").unwrap();
            assert!(app.navigate(overview.0, overview.1));
            assert!(app.navigate(archive.0, archive.1));
        } else {
            click(&mut app, &ctx, "Back to archive actions");
        }
        assert!(app
            .snapshot
            .as_ref()
            .unwrap()
            .get("archive_password")
            .is_none());
        let output = frame(&mut app, &ctx, 620.0, vec![]);
        assert!(!labels(&output).contains(&"Reveal archive password"));
        assert!(!labels(&output).contains(&"Copy archive password"));
        assert!(!labels(&output).contains(&"fixture-secret-password"));
    }
}

#[test]
fn archive_progress_and_history_show_status_without_paths_or_passwords() {
    let mut app = app(
        "Export encrypted diagnostics",
        json!({"success":true,"file":"/previous.zip","bytes":128,"archive_password":"closed-password"}),
    );
    app.reveal_trace = true;
    app.background_results.insert(1, Completed {
        request_id: 1,
        scope_id: app.scope_id,
        view_id: app.view_id,
        label: "Export encrypted diagnostics".into(),
        result: Ok(json!({"success":true,"file":"/history.zip","bytes":128,"archive_password":"history-password"})),
        probe: false,
        live: false,
    });
    let (_sender, receiver) = mpsc::channel();
    app.operations.push(RunningOperation {
        request_id: 2,
        scope_id: app.scope_id,
        key: "mutation:diagnostics_export:null".into(),
        conflict_scope: String::new(),
        label: "Exportovat šifrovanou diagnostiku".into(),
        mutating: true,
        lifecycle_restart: false,
        receiver,
    });
    app.transfer_progress.lock().unwrap().insert(
        2,
        TransferProgress {
            direction: "download",
            completed: 64,
            total: 128,
        },
    );
    let output = frame(&mut app, &context(), 390.0, vec![]);
    let text = labels(&output);
    assert!(text.contains(&"Transfer in progress."));
    assert!(text
        .iter()
        .any(|label| label.contains("cannot be stopped from this window")));
    assert!(text.iter().any(|label| label.contains("64 / 128 B")));
    assert!(text.contains(&"Recent background transfers"));
    assert!(text.contains(&"Archive saved"));
    assert!(!text
        .iter()
        .any(|label| label.contains("password") || label.contains(".zip")));
    assert!(app
        .snapshot
        .as_ref()
        .unwrap()
        .get("archive_password")
        .is_none());
}

#[test]
fn archive_transfer_without_reported_progress_does_not_invent_a_phase_or_success() {
    let mut app = app_with_running_archive("Export project", None);
    let output = frame(&mut app, &context(), 600.0, vec![]);
    let text = labels(&output);
    assert!(text.contains(&"Waiting for transfer details."));
    assert!(text
        .iter()
        .any(|label| label.contains("cannot be stopped from this window")));
    assert!(!text.contains(&"Transfer in progress."));
    assert!(!text.contains(&"Archive saved"));
}

#[test]
fn completed_transfer_bytes_wait_for_confirmation_without_claiming_saved_result() {
    let mut app = app_with_running_archive(
        "Export project",
        Some(TransferProgress {
            direction: "upload",
            completed: 128,
            total: 128,
        }),
    );
    let output = frame(&mut app, &context(), 600.0, vec![]);
    let text = labels(&output);
    assert!(text.contains(&"Transfer finished. Waiting for confirmation."));
    assert!(text.iter().any(|label| label.contains("128 / 128 B")));
    assert!(!text.contains(&"Archive saved"));
}

#[test]
fn conflicting_transfer_counts_are_not_rendered_as_complete() {
    let mut app = app_with_running_archive(
        "Export project",
        Some(TransferProgress {
            direction: "download",
            completed: 129,
            total: 128,
        }),
    );
    let output = frame(&mut app, &context(), 600.0, vec![]);
    let text = labels(&output);
    assert!(text.contains(&"Transfer byte counts do not match. Waiting for the result."));
    assert!(text.iter().any(|label| label.contains("129 B")));
    assert!(!text.iter().any(|label| label.contains("129 / 128 B")));
    assert!(!text.contains(&"Archive saved"));
}

#[test]
fn malformed_diagnostic_results_are_handled_without_falling_through_to_raw_data() {
    for receipt in [
        json!({"success":true,"archive_password":"malformed-receipt-secret"}),
        json!({"success":true,"file":"/support.zip","bytes":0,"archive_password":"malformed-receipt-secret"}),
        json!({"success":true,"file":"/support.zip","bytes":128,"outcome_unknown":true,"archive_password":"malformed-receipt-secret"}),
        json!({"success":true,"file":"/support.zip","bytes":128,"desktop_transfer":{"file":"/other.zip","bytes":128},"archive_password":"malformed-receipt-secret"}),
        json!({"success":true,"file":"/support.zip","bytes":128,"desktop_transfer":{"bytes":64},"archive_password":"malformed-receipt-secret"}),
        json!({"success":true,"file":"/support.zip","bytes":128,"desktop_transfer":{"bytes":0},"archive_password":"malformed-receipt-secret"}),
        json!({"success":false,"archive_password":{"nested":"malformed-receipt-secret"}}),
        json!([{"archive_password":"malformed-receipt-secret"}]),
    ] {
        let mut app = app("Export encrypted diagnostics", receipt);
        app.raw_view = true;
        let output = frame(&mut app, &context(), 620.0, vec![]);
        let text = labels(&output);
        assert!(text
            .iter()
            .all(|value| !value.contains("malformed-receipt-secret")));
        assert!(!text.contains(&"Archive saved"));
        assert!(!text.contains(&"Reveal archive password"));
        assert!(!text.contains(&"Copy archive password"));
    }
}

#[test]
fn receipt_renderer_keeps_unrelated_and_explicit_raw_project_results_unchanged() {
    for (label, raw) in [
        ("Project and diagnostics archives", false),
        ("Overview", false),
        ("Export project", true),
    ] {
        let mut app = app(label, json!({"success":true,"file":"/saved.zip"}));
        app.raw_view = raw;
        let ctx = context();
        crate::run_ui_frame(&ctx, Default::default(), |ui| {
            assert!(!app.render_archive_result(ui, &ctx))
        });
    }
}

#[test]
fn back_to_actions_preserves_inputs_and_does_not_repeat_the_transfer() {
    let mut app = app(
        "Export project",
        json!({"success":true,"file":"/saved.zip","bytes":40}),
    );
    let ctx = context();
    let key = egui::Id::unique(("workspace_panel", app.scope_id, app.current()));
    ctx.data_mut(|data| data.insert_temp(key, false));
    click(&mut app, &ctx, "Back to archive actions");
    assert_eq!(ctx.data_mut(|data| data.get_temp::<bool>(key)), Some(true));
    assert_eq!(app.archive_path, "/current-draft.zip");
    assert!(app.pending.is_none());
    assert!(app.operations.is_empty());
}

#[test]
fn archive_receipt_is_rendered_in_the_actual_results_window() {
    let mut app = app(
        "Import project",
        json!({"success":false,"status":"incomplete","recovery_pending":true,
        "error":"RAG phase failed","desktop_transfer":{"operation":"bundle_import","file":"/source.zip","root":"/reviewed","bytes":132}}),
    );
    let ctx = context();
    ctx.data_mut(|data| {
        data.insert_temp(
            egui::Id::unique(("workspace_panel", app.scope_id, app.current())),
            false,
        )
    });
    let output = crate::run_ui_frame(
        &ctx,
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 720.0),
            )),
            ..Default::default()
        },
        |ui| app.render_ui(ui),
    );
    let text = labels(&output);
    assert!(text.contains(&"Back to archive actions"));
    assert!(text.contains(&"Incomplete"));
    assert!(text.contains(&"/source.zip"));
}
