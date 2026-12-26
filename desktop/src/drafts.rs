//! Session-only drafts and explicit transitions that would discard them.
#[path = "i18n/drafts.rs"]
mod translations;

use super::*;
use std::collections::BTreeSet;

#[derive(Clone, Default)]
pub(super) struct NewPlanItem {
    pub title: String,
    pub description: String,
    pub criteria: String,
    pub pending_id: String,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app() -> Desktop {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.installation_open = false;
        app.repo = "/repo".into();
        app.install.root = PathBuf::from("/nonexistent-draft-test-installation");
        app
    }

    #[test]
    fn empty_draft_titles_use_locale_fallbacks_and_preserve_user_titles() {
        for (fallback, czech) in [
            ("Untitled plan item", "Nepojmenovaná položka plánu"),
            ("New task", "Nový úkol"),
            ("Knowledge record", "Záznam znalostí"),
            ("New task in a plan", "Nový úkol v plánu"),
        ] {
            assert_eq!(
                title(crate::settings::Locale::English, "", fallback),
                fallback
            );
            assert_eq!(title(crate::settings::Locale::Czech, "", fallback), czech);
        }
        assert_eq!(
            title(crate::settings::Locale::Czech, "  User title  ", "New task"),
            "User title"
        );
    }

    fn dirty_plan(app: &mut Desktop) {
        let (page, view) = view_destination("Plans").unwrap();
        app.navigate(page, view);
        app.entity = "plan_work".into();
        app.plan_task = "task_ui".into();
        app.revision = "rev1".into();
        let value = json!({"success":true,"file_revision":"rev1","plan":{
            "id":"plan_work","title":"Release","description":"Deliver a useful workspace",
            "tasks":{"task_ui":{"title":"Old title","description":"Review the app","acceptance_criteria":["Useful UI"]}}}});
        let mut draft = PlanDraft::from_response(&value, "plan_work", "task_ui").unwrap();
        draft.edited.insert("title".into(), json!("Keep my work"));
        app.plan_draft = Some(draft);
    }

    fn task(revision: u64) -> Value {
        json!({"task_id":"task_exact","status":"planned","context":{"session_id":""},
            "contract":{"goal":"Review the UI","description":"Keep exact text",
                "acceptance_criteria":["One\ntwo","three"],"non_goals":[],"constraints":[],
                "scope":"task","risk_profile":"normal","slo_profile":{}},
            "checkpoint":{"state_data":{"contract_revision":revision}}})
    }

    fn select_view(app: &mut Desktop, view: &str) {
        let (page, index) = view_destination(view).unwrap();
        assert!(app.navigate(page, index));
    }

    #[test]
    fn memory_record_is_a_private_generic_workspace_draft() {
        for (locale, title, detail) in [
            (
                crate::settings::Locale::English,
                "Memory record",
                "Memory record changes",
            ),
            (
                crate::settings::Locale::Czech,
                "Záznam paměti",
                "Změny záznamu paměti",
            ),
        ] {
            let mut app = app();
            app.locale = locale;
            select_view(&mut app, "Memory");
            app.memory_key = "private-key".into();
            app.memory_value = "private value".into();
            app.reason = "private quarantine reason".into();
            let entries = app.draft_inventory();
            assert_eq!(entries.len(), 1);
            assert_eq!(entries[0].title, title);
            assert_eq!(localized_draft_detail(locale, &entries[0].detail), detail);
            assert!(!entries[0].title.contains("private-key"));
            assert!(!entries[0].detail.contains("private value"));
            assert!(!entries[0].detail.contains("private quarantine reason"));
        }
    }

    #[test]
    fn memory_quarantine_reason_is_scoped_to_memory_not_shared_reason_field() {
        let mut app = app();
        select_view(&mut app, "Memory");
        app.reason = "private quarantine reason".into();
        assert!(app.memory_record_dirty());
        select_view(&mut app, "Settings");
        app.reason = "unrelated settings reason".into();
        assert!(app.memory_record_dirty());
        assert_eq!(app.draft_inventory().len(), 1);

        app.view_cache.clear();
        app.reason = "unrelated reason".into();
        assert!(!app.memory_record_dirty());
    }

    #[test]
    fn resuming_memory_draft_opens_its_matching_panel_without_changing_content() {
        let ctx = egui::Context::default();
        let mut create = app();
        create.memory_key = "keep-key".into();
        create.memory_value = "keep-value".into();
        let entry = create.draft_inventory().pop().unwrap();
        assert!(create.resume_draft(&ctx, &entry));
        assert_eq!(create.memory_panel_key(&ctx), "create");
        assert!(!create.shell.open_plan_editor);
        assert_eq!(create.memory_key, "keep-key");
        assert_eq!(create.memory_value, "keep-value");

        let mut quarantine = app();
        select_view(&mut quarantine, "Memory");
        quarantine.reason = "keep reason".into();
        let entry = quarantine.draft_inventory().pop().unwrap();
        assert!(quarantine.resume_draft(&ctx, &entry));
        assert_eq!(quarantine.memory_panel_key(&ctx), "manage");
        assert!(!quarantine.shell.open_plan_editor);
        assert_eq!(quarantine.reason, "keep reason");
    }

    #[test]
    fn memory_write_clears_only_the_exact_successful_submission_in_same_scope() {
        let mut app = app();
        select_view(&mut app, "Memory");
        app.memory_key = "key".into();
        app.memory_value = "original".into();
        let payload = request("memory_record", app.memory_args("memory_record"));
        app.remember_draft_submission(41, &payload);
        app.memory_value = "edited after submit".into();
        app.finish_draft_submission(41, &json!({"success":true}));
        assert_eq!(app.memory_key, "key");
        assert_eq!(app.memory_value, "edited after submit");

        app.memory_value = "saved".into();
        let payload = request("memory_record", app.memory_args("memory_record"));
        app.remember_draft_submission(42, &payload);
        app.finish_draft_submission(42, &json!({"success":false}));
        assert_eq!(app.memory_key, "key");
        assert_eq!(app.memory_value, "saved");

        let payload = request("memory_record", app.memory_args("memory_record"));
        app.remember_draft_submission(43, &payload);
        app.memory_scope = "global".into();
        app.finish_draft_submission(43, &json!({"success":true}));
        assert_eq!(app.memory_key, "key");
        assert_eq!(app.memory_value, "saved");

        app.memory_scope = "repository".into();
        let payload = request("memory_record", app.memory_args("memory_record"));
        app.remember_draft_submission(44, &payload);
        app.finish_draft_submission(44, &json!({"success":true,"outcome_unknown":true}));
        assert_eq!(app.memory_key, "key");
        assert_eq!(app.memory_value, "saved");

        let payload = request("memory_record", app.memory_args("memory_record"));
        app.remember_draft_submission(45, &payload);
        app.finish_draft_submission(45, &json!({"success":true}));
        assert!(app.memory_key.is_empty());
        assert!(app.memory_value.is_empty());
    }

    #[test]
    fn memory_quarantine_clears_only_same_scope_submitted_reason_after_success() {
        let mut app = app();
        select_view(&mut app, "Memory");
        app.memory_scope = "session".into();
        app.memory_scope_id = "session_1".into();
        app.memory_record_id = "record_1".into();
        app.reason = "submitted reason".into();
        let payload = request("memory_quarantine", app.memory_args("memory_quarantine"));
        app.remember_draft_submission(51, &payload);
        app.reason = "newer reason".into();
        app.finish_draft_submission(51, &json!({"success":true}));
        assert_eq!(app.reason, "newer reason");

        app.reason = "submitted reason".into();
        let payload = request("memory_quarantine", app.memory_args("memory_quarantine"));
        app.remember_draft_submission(52, &payload);
        app.finish_draft_submission(52, &json!({"success":false}));
        assert_eq!(app.reason, "submitted reason");

        let payload = request("memory_quarantine", app.memory_args("memory_quarantine"));
        app.remember_draft_submission(53, &payload);
        app.finish_draft_submission(53, &json!({"success":true}));
        assert!(app.reason.is_empty());
    }

    #[test]
    fn scope_reset_restores_safe_memory_defaults() {
        let mut app = app();
        app.memory_scope = "global".into();
        app.memory_kind = "decision".into();
        app.memory_limit = 25;
        app.reset_scope();
        assert_eq!(app.memory_scope, "repository");
        assert_eq!(app.memory_kind, "fact");
        assert_eq!(app.memory_limit, 100);
        assert!(app.memory_scope_id.is_empty());
        assert!(app.memory_record_id.is_empty());
        assert!(app.memory_key.is_empty());
        assert!(app.memory_value.is_empty());
    }

    #[test]
    fn confirmed_project_switch_lists_memory_draft_generically_then_discards_it() {
        let mut app = app();
        app.installation_open = false;
        select_view(&mut app, "Memory");
        app.memory_scope = "global".into();
        app.memory_kind = "decision".into();
        app.memory_key = "private-key".into();
        app.memory_value = "private-value".into();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut host_value = String::new();
        fn prime_context(ctx: &egui::Context, host_value: &mut String) -> egui::FullOutput {
            crate::run_ui_frame(
                ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    focused: true,
                    ..Default::default()
                },
                |ui| {
                    ui.add(egui::TextEdit::singleline(host_value).id_salt("draft_dialog_host"));
                },
            )
        }
        fn visible_app_frame(
            app: &mut Desktop,
            ctx: &egui::Context,
            events: Vec<egui::Event>,
        ) -> egui::FullOutput {
            crate::run_ui_frame(
                ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    focused: true,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        }
        fn collect_painted_text(shape: &egui::epaint::Shape, text: &mut Vec<String>) {
            match shape {
                egui::epaint::Shape::Text(shape) => text.push(shape.galley.text().to_owned()),
                egui::epaint::Shape::Vec(shapes) => {
                    for shape in shapes {
                        collect_painted_text(shape, text);
                    }
                }
                _ => {}
            }
        }
        let _ = prime_context(&ctx, &mut host_value);
        assert!(app.pending.is_none(), "test must be idle before the project-switch action");
        assert!(app.drafts.pending.is_none());

        app.request_workspace_transition(
            &ctx,
            Transition::Project {
                root: "/other".into(),
                destination: None,
            },
        );
        assert_eq!(app.draft_inventory().len(), 1);
        let pending_scope = app
            .drafts
            .pending
            .as_ref()
            .map(|pending| pending.scope_id);
        assert_eq!(
            pending_scope,
            Some(app.scope_id),
            "project-switch request did not create same-scope confirmation; in-flight operation: {:?}",
            app.pending.as_ref().map(|pending| &pending.label)
        );
        // egui 0.37 uses the first Modal Area frame to measure its content and
        // intentionally hides that sizing pass. The repaint that follows is
        // the first frame where its text and controls are visible.
        let _sizing_frame = visible_app_frame(&mut app, &ctx, vec![]);
        let output = visible_app_frame(&mut app, &ctx, vec![]);
        let expected_heading = translations::text(app.locale, "Keep your unsaved work?");
        let mut painted_text = Vec::new();
        for clipped in &output.shapes {
            collect_painted_text(&clipped.shape, &mut painted_text);
        }
        let center_layer = ctx.layer_id_at(egui::pos2(400.0, 250.0));
        let center_layer_report = center_layer.map(|layer| {
            (
                layer.short_debug_format(),
                ctx.memory(|memory| memory.area_rect(layer.id)),
            )
        });
        let safe_text = |text: &String| {
            text.replace("private-key", "[redacted key]")
                .replace("private-value", "[redacted value]")
        };
        let diagnostic_painted_text = painted_text.iter().map(safe_text).collect::<Vec<_>>();
        assert!(
            painted_text.iter().any(|text| text.contains(expected_heading)),
            "same-scope confirmation remained pending but heading was not painted; center layer/bounds: {center_layer_report:?}; painted text: {diagnostic_painted_text:?}"
        );
        assert_eq!(
            app.drafts.pending.as_ref().map(|pending| pending.scope_id),
            Some(app.scope_id),
            "confirmation was cleared during the visible app frame"
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let actual_labels = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label())
            .collect::<Vec<_>>();
        let actual_values = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value())
            .collect::<Vec<_>>();
        let draft_texts = actual_labels
            .iter()
            .chain(actual_values.iter())
            .copied()
            .collect::<Vec<_>>();
        let expected_title = translations::text(app.locale, "Memory record");
        let entries = app.draft_inventory();
        let expected_detail = localized_draft_detail(app.locale, &entries[0].detail);
        let safe_diagnostic = |text: &&str| {
            text.replace("private-key", "[redacted key]")
                .replace("private-value", "[redacted value]")
        };
        let diagnostic_labels = actual_labels.iter().map(safe_diagnostic).collect::<Vec<_>>();
        let diagnostic_values = actual_values.iter().map(safe_diagnostic).collect::<Vec<_>>();
        assert!(
            draft_texts
                .iter()
                .any(|text| text.contains(expected_heading)),
            "heading was painted but not exposed through AccessKit; labels: {diagnostic_labels:?}; values: {diagnostic_values:?}; center layer/bounds: {center_layer_report:?}"
        );
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(translations::text(app.locale, "Discard and switch"))
            }),
            "confirmation button not exposed; labels: {diagnostic_labels:?}; values: {diagnostic_values:?}; painted shapes: {}",
            output.shapes.len()
        );
        assert!(
            draft_texts.iter().any(|text| text.contains(expected_title)),
            "expected draft title {expected_title:?}; actual labels: {diagnostic_labels:?}; actual values: {diagnostic_values:?}"
        );
        assert!(
            draft_texts.iter().any(|text| text.contains(&expected_detail)),
            "expected draft detail {expected_detail:?}; actual labels: {diagnostic_labels:?}; actual values: {diagnostic_values:?}"
        );
        assert!(!draft_texts.iter().any(|text| {
            text.contains("private-key") || text.contains("private-value")
        }));

        let _ = visible_app_frame(&mut app, &ctx, vec![]);
        let button_frame = visible_app_frame(&mut app, &ctx, vec![]);
        let bounds = button_frame
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Discard and switch")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("visible confirmation button has bounds");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = visible_app_frame(
                &mut app,
                &ctx,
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
        assert_eq!(app.repo, "/other");
        assert_eq!(app.memory_scope, "repository");
        assert_eq!(app.memory_kind, "fact");
        assert_eq!(app.memory_limit, 100);
        assert!(app.memory_key.is_empty());
        assert!(app.memory_value.is_empty());
    }

    fn frame(app: &mut Desktop, ctx: &egui::Context, events: Vec<egui::Event>) -> egui::FullOutput {
        crate::run_ui_frame(
            ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 500.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        )
    }

    fn click(app: &mut Desktop, ctx: &egui::Context, label: &str) {
        let _ = frame(app, ctx, vec![]);
        let out = frame(app, ctx, vec![]);
        let bounds = out
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("button {label} not rendered"));
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                app,
                ctx,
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
    }

    #[test]
    fn project_switch_preserves_draft_until_explicit_choice_and_escape_keeps_work() {
        let mut app = app();
        app.installation_open = false;
        dirty_plan(&mut app);
        let old_scope = app.scope_id;
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        app.request_workspace_transition(
            &ctx,
            Transition::Project {
                root: "/other".into(),
                destination: None,
            },
        );
        assert_eq!(app.repo, "/repo");
        assert!(!app.can_navigate());
        assert_eq!(app.draft_inventory().len(), 1);
        let _ = frame(
            &mut app,
            &ctx,
            vec![egui::Event::Key {
                key: egui::Key::Escape,
                physical_key: Some(egui::Key::Escape),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert!(app.drafts.pending.is_none());
        assert_eq!(app.scope_id, old_scope);
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Keep my work"
        );
        app.request_workspace_transition(
            &ctx,
            Transition::Project {
                root: "/other".into(),
                destination: None,
            },
        );
        click(&mut app, &ctx, "Discard and switch");
        assert_eq!(app.repo, "/other");
        assert_ne!(app.scope_id, old_scope);
        assert!(app.draft_inventory().is_empty());
        assert!(app.plan_draft.is_none());
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Plans");
    }

    #[test]
    fn closing_unsaved_work_dialog_returns_keyboard_focus_to_editor() {
        let mut app = app();
        dirty_plan(&mut app);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut editor_value = "Keep editing".to_owned();
        fn dialog_frame(
            app: &mut Desktop,
            ctx: &egui::Context,
            editor_value: &mut String,
            events: Vec<egui::Event>,
        ) -> (egui::Id, egui::FullOutput) {
            let mut editor_id = None;
            let output = crate::run_ui_frame(
                ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    editor_id = Some(
                        ui.add(
                            egui::TextEdit::singleline(editor_value).id_salt("focus_return_editor"),
                        )
                        .id,
                    );
                    app.draft_dialogs(ui.ctx());
                },
            );
            (editor_id.unwrap(), output)
        }
        fn click_dialog_button(
            app: &mut Desktop,
            ctx: &egui::Context,
            editor_value: &mut String,
            label: &str,
        ) {
            let output = dialog_frame(app, ctx, editor_value, vec![]).1;
            let bounds = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("button {label} not rendered"));
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = dialog_frame(
                    app,
                    ctx,
                    editor_value,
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
        }

        let editor_id = dialog_frame(&mut app, &ctx, &mut editor_value, vec![]).0;
        ctx.memory_mut(|memory| memory.request_focus(editor_id));
        app.request_workspace_transition(
            &ctx,
            Transition::Project {
                root: "/other".into(),
                destination: None,
            },
        );
        let _ = dialog_frame(&mut app, &ctx, &mut editor_value, vec![]);
        let _ = dialog_frame(
            &mut app,
            &ctx,
            &mut editor_value,
            vec![egui::Event::Key {
                key: egui::Key::Escape,
                physical_key: Some(egui::Key::Escape),
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        let _ = dialog_frame(&mut app, &ctx, &mut editor_value, vec![]);
        let _ = dialog_frame(&mut app, &ctx, &mut editor_value, vec![]);

        assert!(app.drafts.pending.is_none());
        assert_eq!(ctx.memory(|memory| memory.focused()), Some(editor_id));

        ctx.memory_mut(|memory| memory.request_focus(editor_id));
        app.request_workspace_transition(
            &ctx,
            Transition::Project {
                root: "/another-project".into(),
                destination: None,
            },
        );
        let _ = dialog_frame(&mut app, &ctx, &mut editor_value, vec![]);
        click_dialog_button(&mut app, &ctx, &mut editor_value, "Keep working");
        let _ = dialog_frame(&mut app, &ctx, &mut editor_value, vec![]);
        let _ = dialog_frame(&mut app, &ctx, &mut editor_value, vec![]);

        assert!(app.drafts.pending.is_none());
        assert_eq!(ctx.memory(|memory| memory.focused()), Some(editor_id));
    }

    #[test]
    fn close_is_cancelled_for_dirty_work_and_clean_close_keeps_hub_lifecycle_untouched() {
        let mut app = app();
        dirty_plan(&mut app);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut input = egui::RawInput::default();
        input
            .viewports
            .get_mut(&egui::ViewportId::ROOT)
            .unwrap()
            .events
            .push(egui::ViewportEvent::Close);
        let out = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        assert!(out.viewport_output[&egui::ViewportId::ROOT]
            .commands
            .contains(&egui::ViewportCommand::CancelClose));
        assert!(app.drafts.pending.is_none());
        assert!(app.drafts.tray_unavailable_close_warning);
        assert!(app.operations.is_empty());
        click(&mut app, &ctx, "Exit desktop");
        assert!(app.drafts.pending.is_some());
        assert!(app.operations.is_empty());
        click(&mut app, &ctx, "Keep working");
        assert!(app.drafts.pending.is_none());
        app.plan_draft.as_mut().unwrap().edited = app.plan_draft.as_ref().unwrap().original.clone();
        let mut input = egui::RawInput::default();
        input
            .viewports
            .get_mut(&egui::ViewportId::ROOT)
            .unwrap()
            .events
            .push(egui::ViewportEvent::Close);
        let out = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        assert!(out.viewport_output[&egui::ViewportId::ROOT]
            .commands
            .contains(&egui::ViewportCommand::CancelClose));
        assert!(app.drafts.tray_unavailable_close_warning);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn unavailable_tray_close_keeps_unsaved_drafts_and_surfaces_warning() {
        let mut app = app();
        dirty_plan(&mut app);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut input = egui::RawInput::default();
        input
            .viewports
            .get_mut(&egui::ViewportId::ROOT)
            .unwrap()
            .events
            .push(egui::ViewportEvent::Close);

        let out = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));

        assert!(out.viewport_output[&egui::ViewportId::ROOT]
            .commands
            .contains(&egui::ViewportCommand::CancelClose));
        assert!(app.drafts.tray_unavailable_close_warning);
        assert_eq!(app.draft_inventory().len(), 1);
        assert!(app.drafts.pending.is_none());
        assert!(app.operations.is_empty());
    }

    #[test]
    fn viewport_without_a_close_request_does_not_show_tray_warning() {
        let mut app = app();
        let ctx = egui::Context::default();

        app.protect_window_close(&ctx);

        assert!(!app.drafts.tray_unavailable_close_warning);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn explicit_exit_after_tray_failure_still_uses_draft_guard() {
        let mut app = app();
        app.drafts.tray_unavailable_close_warning = true;
        dirty_plan(&mut app);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();

        app.request_workspace_transition(&ctx, Transition::Close);

        assert!(!app.drafts.allow_close);
        assert!(app.drafts.pending.is_some());
        assert!(app.drafts.tray_unavailable_close_warning);
    }

    #[test]
    fn clean_tray_exit_does_not_restore_window_but_open_still_does() {
        let mut desktop = app();
        let ctx = egui::Context::default();
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |_| {
            desktop.handle_tray_command(&ctx, crate::tray::TrayCommand::Open);
        });
        let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
        assert!(commands.contains(&egui::ViewportCommand::Visible(true)));
        assert!(commands.contains(&egui::ViewportCommand::Minimized(false)));
        assert!(commands.contains(&egui::ViewportCommand::Focus));
        assert!(!commands.contains(&egui::ViewportCommand::Close));

        let mut desktop = app();
        desktop.hide_on_first_paint = true;
        let ctx = egui::Context::default();
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |_| {
            desktop.handle_tray_command(&ctx, crate::tray::TrayCommand::ExitDesktop);
        });
        let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
        assert!(commands.contains(&egui::ViewportCommand::Close));
        assert!(!commands.contains(&egui::ViewportCommand::Visible(true)));
        assert!(!commands.contains(&egui::ViewportCommand::Minimized(false)));
        assert!(!commands.contains(&egui::ViewportCommand::Focus));
        assert!(desktop.drafts.allow_close && desktop.hide_on_first_paint);
        assert!(desktop.operations.is_empty());
    }

    #[test]
    fn tray_exit_is_not_blocked_by_a_pending_hub_request() {
        let mut app = app();
        app.drafts.tray_unavailable_close_warning = true;
        app.pending = Some(Pending {
            label: "Running request".into(),
            payload: json!({"op":"status"}),
        });
        let ctx = egui::Context::default();
        ctx.enable_accesskit();

        let out = crate::run_ui_frame(&ctx, egui::RawInput::default(), |_| {
            app.handle_tray_command(&ctx, crate::tray::TrayCommand::ExitDesktop);
        });

        assert!(
            app.pending.is_some(),
            "exit must not cancel the Hub request"
        );
        assert!(app.drafts.allow_close);
        assert!(!app.drafts.tray_unavailable_close_warning);
        assert!(out.viewport_output[&egui::ViewportId::ROOT]
            .commands
            .contains(&egui::ViewportCommand::Close));
        assert!(!out.viewport_output[&egui::ViewportId::ROOT]
            .commands
            .contains(&egui::ViewportCommand::Focus));
    }

    #[test]
    fn tray_exit_still_prompts_before_discarding_drafts_during_a_pending_request() {
        let mut app = app();
        dirty_plan(&mut app);
        app.pending = Some(Pending {
            label: "Running request".into(),
            payload: json!({"op":"status"}),
        });
        let ctx = egui::Context::default();
        ctx.enable_accesskit();

        let out = crate::run_ui_frame(&ctx, egui::RawInput::default(), |_| {
            app.handle_tray_command(&ctx, crate::tray::TrayCommand::ExitDesktop);
        });
        let commands = &out.viewport_output[&egui::ViewportId::ROOT].commands;
        assert!(commands.contains(&egui::ViewportCommand::Visible(true)));
        assert!(commands.contains(&egui::ViewportCommand::Minimized(false)));
        assert!(commands.contains(&egui::ViewportCommand::Focus));
        assert!(!commands.contains(&egui::ViewportCommand::Close));

        assert!(app.drafts.pending.is_some());
        assert_eq!(app.draft_inventory().len(), 1);
        click(&mut app, &ctx, "Keep working");
        assert!(app.drafts.pending.is_none());
        assert_eq!(app.draft_inventory().len(), 1);
        assert!(app.pending.is_some());
    }

    #[test]
    fn installation_change_and_review_drafts_do_not_discard_or_dispatch() {
        let mut app = app();
        dirty_plan(&mut app);
        app.installation_open = true;
        let original = app.install.root.clone();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        app.request_workspace_transition(
            &ctx,
            Transition::Installation {
                root: "/new-hub".into(),
                python: "python".into(),
                config: String::new(),
            },
        );
        assert_eq!(app.install.root, original);
        click(&mut app, &ctx, "Review drafts");
        assert!(app.shell.drafts_open);
        assert!(app.drafts.pending.is_none());
        assert!(!app.installation_open);
        assert_eq!(app.install.root, original);
        assert!(app.operations.is_empty());
        assert_eq!(app.draft_inventory().len(), 1);
    }

    #[test]
    fn dirty_cached_views_survive_eviction_and_stale_draft_links_cannot_cross_scope() {
        let mut app = app();
        dirty_plan(&mut app);
        let ctx = egui::Context::default();
        let entry = app.draft_inventory().remove(0);
        let (page, view) = view_destination("Overview").unwrap();
        app.navigate(page, view);
        app.trim_view_cache(0);
        assert_eq!(app.draft_inventory().len(), 1);
        assert!(app.resume_draft(&ctx, &entry));
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Keep my work"
        );
        app.reset_scope();
        assert!(!app.resume_draft(&ctx, &entry));
        assert!(app.draft_inventory().is_empty());
    }

    #[test]
    fn task_draft_keeps_exact_multiline_groups_and_prevents_accidental_record_replacement() {
        let mut app = app();
        let (page, view) = view_destination("Tasks").unwrap();
        app.navigate(page, view);
        app.entity = "task_exact".into();
        assert!(app.load_task_contract(&task(1)));
        assert!(!app.task_form_dirty());
        app.task_contract_lists.as_mut().unwrap().criteria =
            vec!["One".into(), "two\nthree".into()];
        assert!(
            app.task_form_dirty(),
            "group changes must not be lost by newline flattening"
        );
        assert!(!app.select_task_target("another_task"));
        assert_eq!(app.entity, "task_exact");
        assert!(
            !app.load_task_contract(&task(2)),
            "readback must not replace edited fields"
        );
        let entry = app.draft_inventory().remove(0);
        let (page, view) = view_destination("Overview").unwrap();
        app.navigate(page, view);
        assert!(app.resume_draft(&egui::Context::default(), &entry));
        assert_eq!(
            app.task_contract_lists.as_ref().unwrap().criteria,
            vec!["One", "two\nthree"]
        );
        app.discard_task_form();
        assert!(!app.task_form_dirty());
        assert_eq!(
            app.task_contract_lists.as_ref().unwrap().criteria,
            vec!["One\ntwo", "three"]
        );
        assert!(app.select_task_target("another_task"));
        assert!(app.goal.is_empty());
    }

    #[test]
    fn confirmed_task_write_cleans_only_the_exact_submitted_draft() {
        let mut app = app();
        let (page, view) = view_destination("Tasks").unwrap();
        app.navigate(page, view);
        app.entity = "task_exact".into();
        assert!(app.load_task_contract(&task(1)));
        app.goal = "Updated goal".into();
        let payload = request("task", json!({"action":"revise"}));
        app.remember_draft_submission(1, &payload);
        let mut saved = task(2);
        saved["contract"]["goal"] = json!("Updated goal");
        app.finish_draft_submission(1, &json!({"success":true,"task":saved}));
        assert!(!app.task_form_dirty());
        assert_eq!(app.task_contract_revision, "2");
        app.goal = "Another edit".into();
        app.remember_draft_submission(2, &payload);
        app.goal = "Typed while saving".into();
        app.finish_draft_submission(2, &json!({"success":true,"task":task(3)}));
        assert!(app.task_form_dirty());
        assert_eq!(app.goal, "Typed while saving");
        assert_eq!(app.task_contract_revision, "2");
    }

    #[test]
    fn project_configuration_refresh_preserves_dirty_values_and_invalidates_changed_revision() {
        let mut app = app();
        let observed = |excluded: &str, revision: &str| {
            json!({"success":true,"config_revision":revision,
            "settings":{"exclude_paths":[excluded],"force_include_paths":[],"model_profile":"balanced","skip_phases":[],
                "custom_extensions":[".foo"],"binary_extensions":[".bar"],"max_file_size_bytes":131072,
                "entry_points":["src/main.py"],"pinned_context":["docs/start.md"]}})
        };
        app.observe_project_settings(&observed("old", "r1"));
        assert!(!app.project_settings_dirty());
        assert!(app.project_config_max_file_size_enabled);
        assert_eq!(app.project_config_max_file_size_bytes, 131072);
        assert_eq!(app.project_config_entry_points, "src/main.py");
        assert_eq!(app.project_config_pinned_context, "docs/start.md");
        app.project_config_exclude_paths = "my-new-path".into();
        app.project_config_skip_phases[2] = true;
        app.project_config_text_extensions = ".new".into();
        app.project_config_max_file_size_enabled = false;
        app.project_config_entry_points = "src/new.py".into();
        app.project_config_pinned_context = "docs/new.md".into();
        app.observe_project_settings(&observed("old", "r1"));
        assert_eq!(app.project_config_exclude_paths, "my-new-path");
        assert_eq!(app.project_config_skip_phases, [false, false, true]);
        assert_eq!(app.project_config_text_extensions, ".new");
        assert!(!app.project_config_max_file_size_enabled);
        assert_eq!(app.project_config_entry_points, "src/new.py");
        assert_eq!(app.project_config_pinned_context, "docs/new.md");
        assert_eq!(app.project_config_revision, "r1");
        app.observe_project_settings(&observed("remote-change", "r2"));
        assert_eq!(app.project_config_exclude_paths, "my-new-path");
        assert_eq!(app.project_config_skip_phases, [false, false, true]);
        assert_eq!(app.project_config_text_extensions, ".new");
        assert!(!app.project_config_max_file_size_enabled);
        assert_eq!(app.project_config_entry_points, "src/new.py");
        assert_eq!(app.project_config_pinned_context, "docs/new.md");
        assert!(app.project_config_revision.is_empty());
        app.observe_project_settings(&json!({"success":false}));
        assert!(app.project_settings_dirty());
        assert_eq!(app.draft_inventory().len(), 1);
        app.reset_scope();
        assert!(app.project_config_baseline.is_none());
    }

    #[test]
    fn new_plan_and_task_forms_are_scoped_drafts_even_before_a_valid_submission() {
        let mut app = app();
        app.drafts.new_plan.description = "Unfinished plan".into();
        app.drafts.new_plan_tasks.insert(
            "plan_a".into(),
            NewPlanItem {
                criteria: "Check result".into(),
                ..Default::default()
            },
        );
        assert_eq!(app.draft_inventory().len(), 2);
        app.reset_scope();
        assert!(app.draft_inventory().is_empty());
        assert!(app.drafts.new_plan_tasks.is_empty());
    }

    #[test]
    fn background_task_receipt_updates_only_the_submitted_cached_form_in_its_scope() {
        for mode in ["saved", "edited", "other_scope"] {
            let mut app = app();
            let (page, view) = view_destination("Tasks").unwrap();
            app.navigate(page, view);
            app.entity = "task_exact".into();
            assert!(app.load_task_contract(&task(1)));
            app.goal = "Submitted goal".into();
            let request_id = 17;
            let scope_id = app.scope_id;
            let view_id = app.view_id;
            app.remember_draft_submission(request_id, &request("task", json!({"action":"revise"})));
            let (sender, receiver) = mpsc::channel();
            app.operation_views.insert(request_id, view_id);
            app.operations.push(RunningOperation {
                request_id,
                scope_id,
                key: "mutation:task:revise".into(),
                conflict_scope: app.repo.clone(),
                label: "Revise task contract".into(),
                mutating: true,
                lifecycle_restart: false,
                receiver,
            });
            let (page, view) = view_destination("Overview").unwrap();
            app.navigate(page, view);
            if mode == "edited" {
                app.view_cache
                    .iter_mut()
                    .find(|(_, view, _)| view == "Tasks")
                    .unwrap()
                    .2
                    .task_form
                    .goal = "Later edit".into();
            }
            if mode == "other_scope" {
                app.reset_scope();
                app.goal = "Another project".into();
            }
            let mut saved = task(2);
            saved["contract"]["goal"] = json!("Submitted goal");
            sender
                .send(Completed {
                    request_id,
                    scope_id,
                    view_id,
                    label: "Revise task contract".into(),
                    result: Ok(json!({"success":true,"task":saved})),
                    probe: false,
                    live: false,
                })
                .unwrap();
            app.receive();
            assert_eq!(app.current(), "Overview");
            assert!(app.background_results.contains_key(&request_id));
            if mode == "other_scope" {
                assert_eq!(app.goal, "Another project");
                assert!(app.view_cache.is_empty());
                continue;
            }
            assert!(
                app.goal.is_empty(),
                "a background task must not populate the current view"
            );
            let cached = &app
                .view_cache
                .iter()
                .find(|(_, view, _)| view == "Tasks")
                .unwrap()
                .2;
            assert_eq!(
                cached.task_form.goal,
                if mode == "saved" {
                    "Submitted goal"
                } else {
                    "Later edit"
                }
            );
            assert_eq!(
                cached.task_form.task_contract_revision,
                if mode == "saved" { "2" } else { "1" }
            );
            assert_eq!(cached.has_draft("Tasks"), mode == "edited");
        }
    }

    #[test]
    fn plan_receipt_updates_cached_baseline_but_preserves_later_edits() {
        let mut app = app();
        app.installation_open = false;
        dirty_plan(&mut app);
        let submitted = app.plan_draft.as_ref().unwrap().clone();
        app.remember_draft_submission(
            1,
            &request(
                "plan_task_edit",
                json!({
            "id":"plan_work","task_id":"task_ui","revision":"rev1","title":"Keep my work"}),
            ),
        );
        app.parked_plan_drafts.push_back(submitted.clone());
        let (page, view) = view_destination("Plan board").unwrap();
        app.navigate(page, view);
        let mut later = submitted;
        later.edited.insert("title".into(), json!("Typed later"));
        app.plan_draft = Some(later);
        app.finish_draft_submission(
            1,
            &json!({"success":true,"plan_id":"plan_work","task_id":"task_ui",
                "file_revision":"rev2","task":{"title":"Keep my work","description":"Review the app"}}),
        );
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Typed later"
        );
        assert!(app.parked_plan_drafts.is_empty());
        let (_, _, cached) = app
            .view_cache
            .iter()
            .find(|(_, view, _)| view == "Plans")
            .unwrap();
        let saved = cached.plan_draft.as_ref().unwrap();
        assert!(saved.matches("plan_work", "task_ui", "rev2"));
        assert!(saved.patch().is_empty());
        assert_eq!(cached.revision, "rev2");
        assert_eq!(app.draft_inventory().len(), 1);
    }

    #[test]
    fn creation_receipt_preserves_text_typed_after_confirmation() {
        let mut app = app();
        let (page, view) = view_destination("Plans").unwrap();
        app.navigate(page, view);
        app.drafts.new_plan = NewPlanItem {
            title: "Submitted plan".into(),
            pending_id: "plan_created".into(),
            ..Default::default()
        };
        app.remember_draft_submission(31, &request("plan_create", json!({"id":"plan_created"})));
        app.drafts.new_plan.title = "My next plan".into();
        app.finish_draft_submission(
            31,
            &json!({"success":true,"file_revision":"created-r1",
            "plan":{"id":"plan_created","title":"Submitted plan","description":""}}),
        );
        assert_eq!(app.drafts.new_plan.title, "My next plan");
        assert!(
            app.drafts.new_plan.pending_id.is_empty(),
            "receipt handling must not depend on an expanded editor"
        );
        let ctx = egui::Context::default();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let _ = frame(&mut app, &ctx, vec![]);
        assert_eq!(app.drafts.new_plan.title, "My next plan");
        assert!(app.drafts.new_plan.pending_id.is_empty());
        assert_eq!(app.entity, "plan_created");
        assert_eq!(app.draft_inventory().len(), 1);
    }

    #[test]
    fn blocked_cache_transition_cannot_retarget_the_current_editor() {
        let mut app = app();
        dirty_plan(&mut app);
        let record = json!({"task_id":"task_ui", "title":"Keep this inspector open"});
        app.record_detail = Some(record.clone());
        app.plan_draft.as_mut().unwrap().edited.insert(
            "description".into(),
            json!("x".repeat(MAX_VIEW_CACHE_BYTES + 1)),
        );
        assert!(!app.open_linked_trace(&egui::Context::default(), "other-trace".into()));
        assert!(!app.open_request_trace_search(&egui::Context::default(), "other-request".into()));
        assert_eq!(app.record_detail, Some(record));
        assert_eq!(app.current(), "Plans");
        assert_eq!(app.entity, "plan_work");
        assert_eq!(app.plan_task, "task_ui");
        assert!(app.operations.is_empty());
        assert_eq!(app.draft_inventory().len(), 1);
    }

    #[test]
    fn search_is_restored_per_view_and_does_not_filter_an_unvisited_destination() {
        let mut app = app();
        let board = view_destination("Plan board").unwrap();
        app.navigate(board.0, board.1);
        app.filter = "clear next".into();
        let knowledge = view_destination("Knowledge").unwrap();
        app.navigate(knowledge.0, knowledge.1);
        assert!(app.filter.is_empty());
        app.filter = "knowledge query".into();
        app.navigate(board.0, board.1);
        assert_eq!(app.filter, "clear next");
        app.navigate(knowledge.0, knowledge.1);
        assert_eq!(app.filter, "knowledge query");
    }

    #[test]
    fn work_order_task_link_keeps_project_scope_and_cached_draft() {
        let mut app = app();
        dirty_plan(&mut app);
        let scope = app.scope_id;
        let (page, view) = view_destination("Work orders").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Work orders".into();
        app.snapshot = Some(json!({"success":true,
            "work_orders":[{"work_id":"work_exact","task_id":"task_linked","state":"queued"}]}));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        assert!(app.open_linked_task(&ctx, "/repo", scope, "task_linked"));
        assert_eq!(app.scope_id, scope);
        assert_eq!(app.current(), "Tasks");
        assert_eq!(app.entity, "task_linked");
        assert!(
            app.task_query.is_empty(),
            "A recorded link opens the exact contract instead of replacing inventory search"
        );
        assert_eq!(app.draft_inventory().len(), 1);
        let entry = app.draft_inventory().remove(0);
        assert!(app.resume_draft(&ctx, &entry));
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Keep my work"
        );
    }
}

impl NewPlanItem {
    pub fn is_dirty(&self) -> bool {
        !self.title.is_empty() || !self.description.is_empty() || !self.criteria.is_empty()
    }
    fn content(&self) -> Value {
        json!({"title":self.title,"description":self.description,"criteria":self.criteria})
    }
    fn acknowledge_creation(&mut self, submitted: &Self) {
        if self.pending_id != submitted.pending_id {
            return;
        }
        if submitted.content() == self.content() {
            *self = Self::default();
        } else {
            self.pending_id.clear();
        }
    }
}

#[derive(Clone)]
pub(super) struct TaskContractLists {
    pub observed_task: Value,
    pub criteria: Vec<String>,
    pub non_goals: Vec<String>,
    pub constraints: Vec<String>,
}

impl TaskContractLists {
    pub fn from_task(task: &Value) -> Option<Self> {
        let strings = |key: &str| {
            task["contract"][key]
                .as_array()?
                .iter()
                .map(|value| value.as_str().map(str::to_owned))
                .collect::<Option<Vec<_>>>()
        };
        Some(Self {
            observed_task: task.clone(),
            criteria: strings("acceptance_criteria")?,
            non_goals: strings("non_goals")?,
            constraints: strings("constraints")?,
        })
    }

    pub fn values(&self) -> Value {
        json!({"acceptance_criteria": self.criteria, "non_goals": self.non_goals,
            "constraints": self.constraints})
    }
}

#[derive(Clone)]
pub(super) enum Transition {
    Project {
        root: String,
        destination: Option<&'static str>,
    },
    ProjectItem {
        root: String,
        destination: &'static str,
        id: String,
    },
    Installation {
        root: String,
        python: String,
        config: String,
    },
    Close,
}

pub(super) struct PendingTransition {
    scope_id: u64,
    transition: Transition,
}

#[derive(Default)]
pub(super) struct State {
    pub pending: Option<PendingTransition>,
    restore_focus: Option<egui::Id>,
    pub allow_close: bool,
    pub tray_unavailable_close_warning: bool,
    pub new_plan: NewPlanItem,
    pub new_plan_tasks: BTreeMap<String, NewPlanItem>,
    pub open_new_plan: bool,
    pub open_new_task: bool,
    pub created_plan: Option<Value>,
    pub created_plan_task: Option<(String, String)>,
    submissions: BTreeMap<u64, Submission>,
}

enum Submission {
    Task {
        form: Value,
        entity: String,
        create: bool,
    },
    ProjectConfig(Value),
    Plan(PlanDraft),
    NewPlan {
        form: NewPlanItem,
        view_id: u64,
    },
    NewPlanTask {
        plan_id: String,
        form: NewPlanItem,
        view_id: u64,
    },
    Settings {
        patch: serde_json::Map<String, Value>,
        revision: String,
    },
    MemoryRecord {
        scope_id: u64,
        memory_scope: String,
        memory_scope_id: String,
        kind: String,
        key: String,
        value: String,
    },
    MemoryQuarantine {
        scope_id: u64,
        memory_scope: String,
        memory_scope_id: String,
        record_id: String,
        reason: String,
    },
}

#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
enum Target {
    Plan(String, String),
    Settings,
    Task,
    ProjectConfig,
    Knowledge,
    NewPlan,
    NewPlanTask(String),
    Memory,
}

#[derive(Clone)]
pub(super) struct DraftEntry {
    pub title: String,
    pub view: &'static str,
    pub detail: String,
    scope_id: u64,
    target: Target,
}

fn localized_draft_detail(locale: crate::settings::Locale, detail: &str) -> String {
    let translated = match detail {
        "Plan details" => Some(translations::text(locale, "Plan details")),
        "Hub settings" => Some(translations::text(locale, "Hub settings")),
        "Changed configuration overrides" => Some(translations::text(
            locale,
            "Changed configuration overrides",
        )),
        "Task contract" => Some(translations::text(locale, "Task contract")),
        "Project settings" => Some(translations::text(locale, "Project settings")),
        "Repository configuration" => Some(translations::text(locale, "Repository configuration")),
        "Save outcome needs review" => {
            Some(translations::text(locale, "Save outcome needs review"))
        }
        "Knowledge record changes" => Some(translations::text(locale, "Knowledge record changes")),
        "New plan" => Some(translations::text(locale, "New plan")),
        "New task in a plan" => Some(translations::text(locale, "New task in a plan")),
        "Memory record changes" => Some(translations::text(locale, "Memory record changes")),
        _ => None,
    };
    if let Some(translated) = translated {
        translated.to_owned()
    } else if let Some(plan) = detail.strip_prefix("Task in ") {
        format!("{}{}", translations::text(locale, "Task in "), plan)
    } else {
        detail.to_owned()
    }
}

fn title(locale: crate::settings::Locale, value: &str, fallback: &'static str) -> String {
    let value = value.trim();
    if value.is_empty() {
        translations::text(locale, fallback).into()
    } else {
        value.chars().take(160).collect()
    }
}

fn form_value(form: &TaskFormState, description: &str) -> Value {
    json!({"goal":form.goal,"description":description,"criteria":form.criteria,
        "non_goals":form.task_non_goals,"constraints":form.task_constraints,
        "scope":form.task_scope,"risk":form.task_risk,"session":form.task_session,
        "slo":form.task_slo,"lists":form.lists.as_ref().map(TaskContractLists::values)})
}

fn form_dirty(form: &TaskFormState, description: &str) -> bool {
    if let Some(baseline) = &form.baseline {
        return form_value(form, description) != *baseline;
    }
    [
        form.goal.as_str(),
        form.criteria.as_str(),
        form.task_non_goals.as_str(),
        form.task_constraints.as_str(),
        form.task_slo.as_str(),
        form.task_session.as_str(),
        description,
    ]
    .iter()
    .any(|value| !value.is_empty())
        || (!form.task_scope.is_empty() && form.task_scope != "task")
        || (!form.task_risk.is_empty() && form.task_risk != "normal")
}

fn memory_scope_value(args: &Value) -> String {
    ["task_id", "session_id", "clone_id", "worktree_id", "branch"]
        .into_iter()
        .find_map(|field| args[field].as_str())
        .unwrap_or_default()
        .to_owned()
}

impl TaskFormState {
    pub(super) fn from_observed(task: &Value) -> Option<(Self, String)> {
        let contract = &task["contract"];
        let lists = TaskContractLists::from_task(task)?;
        let description = contract["description"].as_str()?.to_owned();
        let revision = task["checkpoint"]["state_data"]["contract_revision"]
            .as_u64()
            .unwrap_or(1);
        if revision == 0 {
            return None;
        }
        let mut form = Self {
            goal: contract["goal"].as_str()?.into(),
            criteria: lists.criteria.join("\n"),
            task_non_goals: lists.non_goals.join("\n"),
            task_constraints: lists.constraints.join("\n"),
            task_scope: contract["scope"].as_str()?.into(),
            task_risk: contract["risk_profile"].as_str()?.into(),
            task_slo: Value::Object(contract["slo_profile"].as_object()?.clone()).to_string(),
            task_session: task["context"]["session_id"]
                .as_str()
                .unwrap_or_default()
                .into(),
            task_contract_revision: revision.to_string(),
            task_form_error: None,
            baseline: None,
            lists: Some(lists),
        };
        form.baseline = Some(form_value(&form, &description));
        Some((form, description))
    }
}

impl CachedView {
    pub(super) fn has_draft(&self, view: &str) -> bool {
        self.plan_draft
            .as_ref()
            .is_some_and(|draft| !draft.patch().is_empty())
            || !self.settings_draft.patch().is_empty()
            || (view == "Tasks" && form_dirty(&self.task_form, &self.description))
            || (view == "Changes & commits" && self.changes.has_draft())
            || (view == "Work Center" && self.execution.has_draft())
            || (view == "Memory" && !self.reason.trim().is_empty())
    }
}

impl Desktop {
    pub(crate) fn memory_quarantine_reason_dirty(&self) -> bool {
        (self.current() == "Memory" && !self.reason.trim().is_empty())
            || self.view_cache.iter().any(|(scope, view, cached)| {
                *scope == self.scope_id && view == "Memory" && !cached.reason.trim().is_empty()
            })
    }

    pub(super) fn memory_record_dirty(&self) -> bool {
        !self.memory_key.trim().is_empty()
            || !self.memory_value.trim().is_empty()
            || self.memory_quarantine_reason_dirty()
    }

    fn project_form_value(&self) -> Value {
        let skip_phases = ["rag", "call_graph", "modules"]
            .iter()
            .zip(&self.project_config_skip_phases)
            .filter_map(|(phase, selected)| selected.then_some(*phase))
            .collect::<Vec<_>>();
        let text_extensions = project_config_lines(&self.project_config_text_extensions);
        let binary_extensions = project_config_lines(&self.project_config_binary_extensions);
        json!({"exclude_paths":self.project_config_exclude_paths,
            "force_include_paths":self.project_config_force_include_paths,
            "model_profile":self.project_config_model_profile,
            "skip_phases":skip_phases,
            "custom_extensions":{"text":text_extensions,"binary":binary_extensions},
            "max_file_size_enabled":self.project_config_max_file_size_enabled,
            "max_file_size_bytes":self.project_config_max_file_size_bytes,
            "entry_points":self.project_config_entry_points,
            "pinned_context":self.project_config_pinned_context})
    }

    pub(super) fn remember_draft_submission(&mut self, request_id: u64, payload: &Value) {
        let submission = if payload["op"] == "task_create"
            || (payload["op"] == "task" && payload["args"]["action"] == "revise")
        {
            Some(Submission::Task {
                form: form_value(&self.current_task_form(), &self.description),
                entity: self.entity.clone(),
                create: payload["op"] == "task_create",
            })
        } else if payload["op"] == "project_config_update" {
            Some(Submission::ProjectConfig(self.project_form_value()))
        } else if payload["op"] == "plan_create"
            && payload["args"]["id"].as_str() == Some(self.drafts.new_plan.pending_id.as_str())
        {
            Some(Submission::NewPlan {
                form: self.drafts.new_plan.clone(),
                view_id: self.view_id,
            })
        } else if payload["op"] == "plan_task_create" {
            payload["args"]["id"].as_str().and_then(|plan_id| {
                self.drafts
                    .new_plan_tasks
                    .get(plan_id)
                    .filter(|form| {
                        payload["args"]["task_id"].as_str() == Some(form.pending_id.as_str())
                    })
                    .map(|form| Submission::NewPlanTask {
                        plan_id: plan_id.into(),
                        form: form.clone(),
                        view_id: self.view_id,
                    })
            })
        } else if matches!(
            payload["op"].as_str(),
            Some("plan_update" | "plan_task_edit")
        ) {
            self.plan_draft
                .as_ref()
                .filter(|draft| {
                    draft.matches(
                        payload["args"]["id"].as_str().unwrap_or(""),
                        payload["args"]["task_id"].as_str().unwrap_or(""),
                        payload["args"]["revision"].as_str().unwrap_or(""),
                    ) && draft
                        .patch()
                        .iter()
                        .all(|(key, value)| payload["args"].get(key) == Some(value))
                })
                .cloned()
                .map(Submission::Plan)
        } else if payload["op"] == "settings_batch" {
            Some(Submission::Settings {
                patch: self.settings_draft.patch(),
                revision: self.settings_draft.revision().into(),
            })
        } else if payload["op"] == "memory_record" {
            Some(Submission::MemoryRecord {
                scope_id: self.scope_id,
                memory_scope: payload["args"]["scope"].as_str().unwrap_or_default().into(),
                memory_scope_id: memory_scope_value(&payload["args"]),
                kind: payload["args"]["kind"].as_str().unwrap_or_default().into(),
                key: payload["args"]["key"].as_str().unwrap_or_default().into(),
                value: payload["args"]["value"].as_str().unwrap_or_default().into(),
            })
        } else if payload["op"] == "memory_quarantine" {
            Some(Submission::MemoryQuarantine {
                scope_id: self.scope_id,
                memory_scope: payload["args"]["scope"].as_str().unwrap_or_default().into(),
                memory_scope_id: memory_scope_value(&payload["args"]),
                record_id: payload["args"]["record_id"].as_str().unwrap_or_default().into(),
                reason: payload["args"]["reason"].as_str().unwrap_or_default().into(),
            })
        } else {
            None
        };
        if let Some(submission) = submission {
            self.drafts.submissions.insert(request_id, submission);
        }
        while self.drafts.submissions.len() > 32 {
            self.drafts.submissions.pop_first();
        }
    }

    pub(super) fn plan_submission_matches_selection(&self, request_id: u64) -> Option<bool> {
        let Submission::Plan(draft) = self.drafts.submissions.get(&request_id)? else {
            return None;
        };
        Some(self.entity == draft.plan_id && self.plan_task == draft.task_id)
    }

    pub(super) fn finish_draft_submission(&mut self, request_id: u64, value: &Value) {
        let Some(submission) = self.drafts.submissions.remove(&request_id) else {
            return;
        };
        if (value["success"] != true || value["outcome_unknown"] == true)
            && !matches!(submission, Submission::Plan(_))
        {
            if matches!(submission, Submission::ProjectConfig(_)) {
                self.project_config_revision.clear();
            }
            return;
        }
        match submission {
            Submission::NewPlan { form, view_id } => {
                if value["plan"]["id"].as_str() != Some(form.pending_id.as_str()) {
                    return;
                }
                self.drafts.new_plan.acknowledge_creation(&form);
                if self.view_id == view_id {
                    self.drafts.created_plan = Some(value.clone());
                }
            }
            Submission::NewPlanTask {
                plan_id,
                form,
                view_id,
            } => {
                if value["plan_id"].as_str() != Some(plan_id.as_str())
                    || value["task_id"].as_str() != Some(form.pending_id.as_str())
                {
                    return;
                }
                if let Some(current) = self.drafts.new_plan_tasks.get_mut(&plan_id) {
                    current.acknowledge_creation(&form);
                }
                self.drafts
                    .new_plan_tasks
                    .retain(|_, form| form.is_dirty() || !form.pending_id.is_empty());
                if self.view_id == view_id {
                    self.drafts.created_plan_task = Some((plan_id, form.pending_id));
                }
            }
            Submission::Task {
                form,
                entity,
                create,
            } => {
                let task = &value["task"];
                let Some(id) = task["task_id"].as_str().filter(|id| !id.is_empty()) else {
                    return;
                };
                if !create && id != entity {
                    return;
                }
                let Some((observed, description)) = TaskFormState::from_observed(task) else {
                    return;
                };
                if self.current() == "Tasks"
                    && self.entity == entity
                    && form_value(&self.current_task_form(), &self.description) == form
                {
                    self.entity = id.into();
                    self.apply_task_form(observed, description);
                } else {
                    for (scope, view, cached) in &mut self.view_cache {
                        if *scope == self.scope_id
                            && view == "Tasks"
                            && cached.entity == entity
                            && form_value(&cached.task_form, &cached.description) == form
                        {
                            cached.entity = id.into();
                            cached.task_form = observed.clone();
                            cached.description = description.clone();
                        }
                    }
                }
            }
            Submission::ProjectConfig(form) => {
                if form == self.project_form_value() {
                    self.project_config_baseline = None;
                }
                self.project_config_revision.clear();
            }
            Submission::Plan(submitted) => {
                let matches = |draft: &PlanDraft| {
                    draft.matches(&submitted.plan_id, &submitted.task_id, &submitted.revision)
                        && draft.edited == submitted.edited
                };
                let saved = submitted.acknowledge_save(value);
                if submitted.matches(&self.entity, &self.plan_task, &self.revision) {
                    if let Some(saved) = saved
                        .as_ref()
                        .filter(|_| self.plan_draft.as_ref().is_some_and(matches))
                    {
                        self.revision.clone_from(&saved.revision);
                        self.plan_draft = Some(saved.clone());
                    } else {
                        // Later edits keep their base revision and require review.
                        self.revision.clear();
                    }
                }
                if let Some(saved) = saved {
                    for (scope, _, cached) in &mut self.view_cache {
                        if *scope == self.scope_id
                            && submitted.matches(
                                &cached.entity,
                                &cached.plan_task,
                                &cached.revision,
                            )
                            && cached.plan_draft.as_ref().is_some_and(matches)
                        {
                            cached.revision.clone_from(&saved.revision);
                            cached.plan_draft = Some(saved.clone());
                        }
                    }
                    self.parked_plan_drafts.retain(|draft| !matches(draft));
                }
            }
            Submission::Settings { patch, revision } => {
                self.settings_draft
                    .acknowledge_save(&patch, &revision, value);
                for (scope, _, cached) in &mut self.view_cache {
                    if *scope == self.scope_id {
                        cached
                            .settings_draft
                            .acknowledge_save(&patch, &revision, value);
                    }
                }
            }
            Submission::MemoryRecord {
                scope_id,
                memory_scope,
                memory_scope_id,
                kind,
                key,
                value: submitted_value,
            } => {
                if self.scope_id == scope_id
                    && self.memory_scope == memory_scope
                    && self.memory_scope_id == memory_scope_id
                    && self.memory_kind == kind
                    && self.memory_key == key
                    && self.memory_value == submitted_value
                {
                    self.memory_key.clear();
                    self.memory_value.clear();
                }
            }
            Submission::MemoryQuarantine {
                scope_id,
                memory_scope,
                memory_scope_id,
                record_id,
                reason,
            } => {
                if self.scope_id == scope_id
                    && self.memory_scope == memory_scope
                    && self.memory_scope_id == memory_scope_id
                    && self.memory_record_id == record_id
                {
                    if self.current() == "Memory" && self.reason == reason {
                        self.reason.clear();
                    }
                    for (cached_scope, view, cached) in &mut self.view_cache {
                        if *cached_scope == scope_id
                            && view == "Memory"
                            && cached.reason == reason
                        {
                            cached.reason.clear();
                        }
                    }
                }
            }
        }
    }

    pub(super) fn observe_project_settings(&mut self, value: &Value) {
        let observed = value
            .get("settings")
            .filter(|_| value["success"] == true)
            .cloned();
        let revision = value["config_revision"].as_str().unwrap_or_default();
        if self.project_settings_dirty() {
            self.project_config_revision = if observed == self.project_config_baseline {
                revision.into()
            } else {
                String::new()
            };
            return;
        }
        let lines = |key: &str| {
            observed
                .as_ref()
                .and_then(|settings| settings[key].as_array())
                .map(|values| {
                    values
                        .iter()
                        .filter_map(Value::as_str)
                        .collect::<Vec<_>>()
                        .join("\n")
                })
                .unwrap_or_default()
        };
        self.project_config_exclude_paths = lines("exclude_paths");
        self.project_config_force_include_paths = lines("force_include_paths");
        self.project_config_entry_points = lines("entry_points");
        self.project_config_pinned_context = lines("pinned_context");
        self.project_config_text_extensions = lines("custom_extensions");
        self.project_config_binary_extensions = lines("binary_extensions");
        if let Some(max_file_size_bytes) = observed
            .as_ref()
            .and_then(|settings| settings["max_file_size_bytes"].as_u64())
        {
            self.project_config_max_file_size_enabled = true;
            self.project_config_max_file_size_bytes = max_file_size_bytes;
        } else {
            self.project_config_max_file_size_enabled = false;
        }
        self.project_config_model_profile = observed
            .as_ref()
            .and_then(|settings| settings["model_profile"].as_str())
            .unwrap_or("balanced")
            .into();
        for (index, phase) in ["rag", "call_graph", "modules"].iter().enumerate() {
            self.project_config_skip_phases[index] = observed
                .as_ref()
                .and_then(|settings| settings["skip_phases"].as_array())
                .is_some_and(|values| values.iter().any(|value| value.as_str() == Some(phase)));
        }
        self.project_config_revision = revision.into();
        self.project_config_baseline = observed;
    }

    fn clear_task_form(&mut self) {
        self.goal.clear();
        self.criteria.clear();
        self.description.clear();
        self.reason.clear();
        self.task_scope = "task".into();
        self.task_risk = "normal".into();
        self.task_non_goals.clear();
        self.task_constraints.clear();
        self.task_slo.clear();
        self.task_session.clear();
        self.task_contract_revision.clear();
        self.task_form_error = None;
        self.task_form_baseline = None;
        self.task_contract_lists = None;
    }

    pub(super) fn discard_task_form(&mut self) {
        let observed = self
            .task_contract_lists
            .as_ref()
            .map(|lists| lists.observed_task.clone());
        self.clear_task_form();
        if let Some(task) = observed {
            self.load_task_contract(&task);
        }
    }

    pub(super) fn select_task_target(&mut self, id: &str) -> bool {
        if self.entity != id && self.task_form_dirty() {
            self.status = translations::text(
                self.locale,
                "Save or discard your task draft before choosing another task.",
            )
            .into();
            self.shell.open_plan_editor = true;
            return false;
        }
        if self.entity != id {
            self.view_id = self.view_id.wrapping_add(1);
            self.deferred_read_refresh = None;
            self.history_cursor = 0;
            if matches!(
                self.snapshot_view.as_str(),
                "Inspect task contract" | "Run events" | "Completion gate"
            ) {
                self.clear_response();
            }
            self.clear_task_form();
        }
        self.entity = id.into();
        true
    }

    pub(super) fn current_task_form(&self) -> TaskFormState {
        TaskFormState {
            goal: self.goal.clone(),
            criteria: self.criteria.clone(),
            task_contract_revision: self.task_contract_revision.clone(),
            task_form_error: self.task_form_error.clone(),
            task_scope: self.task_scope.clone(),
            task_non_goals: self.task_non_goals.clone(),
            task_constraints: self.task_constraints.clone(),
            task_slo: self.task_slo.clone(),
            task_session: self.task_session.clone(),
            task_risk: self.task_risk.clone(),
            baseline: self.task_form_baseline.clone(),
            lists: self.task_contract_lists.clone(),
        }
    }

    pub(super) fn apply_task_form(&mut self, form: TaskFormState, description: String) {
        self.goal = form.goal;
        self.description = description;
        self.criteria = form.criteria;
        self.task_non_goals = form.task_non_goals;
        self.task_constraints = form.task_constraints;
        self.task_scope = form.task_scope;
        self.task_risk = form.task_risk;
        self.task_session = form.task_session;
        self.task_slo = form.task_slo;
        self.task_contract_revision = form.task_contract_revision;
        self.task_form_error = form.task_form_error;
        self.task_contract_lists = form.lists;
        self.task_form_baseline = form.baseline;
    }

    pub(super) fn task_form_dirty(&self) -> bool {
        form_dirty(&self.current_task_form(), &self.description)
    }

    pub(super) fn project_settings_dirty(&self) -> bool {
        self.project_config_baseline
            .as_ref()
            .is_some_and(|baseline| {
                project_config_update_patch(
                    baseline,
                    &self.project_config_exclude_paths,
                    &self.project_config_force_include_paths,
                    &self.project_config_model_profile,
                    &self.project_config_skip_phases,
                    &self.project_config_text_extensions,
                    &self.project_config_binary_extensions,
                    self.project_config_max_file_size_enabled,
                    self.project_config_max_file_size_bytes,
                    &self.project_config_entry_points,
                    &self.project_config_pinned_context,
                )
                .as_object()
                .is_some_and(|patch| !patch.is_empty())
            })
    }

    pub(super) fn draft_inventory(&self) -> Vec<DraftEntry> {
        let mut entries = Vec::new();
        let mut seen = BTreeSet::new();
        let mut push = |target: Target, view: &'static str, name: String, detail: String| {
            if seen.insert(target.clone()) {
                entries.push(DraftEntry {
                    title: name,
                    view,
                    detail,
                    scope_id: self.scope_id,
                    target,
                });
            }
        };
        let plan_entry = |draft: &PlanDraft| {
            (
                Target::Plan(draft.plan_id.clone(), draft.task_id.clone()),
                title(
                    self.locale,
                    draft
                        .edited
                        .get("title")
                        .and_then(Value::as_str)
                        .unwrap_or(""),
                    "Untitled plan item",
                ),
                if draft.task_id.is_empty() {
                    "Plan details".into()
                } else {
                    format!("Task in {}", draft.display_title(self.locale))
                },
            )
        };
        if let Some(draft) = self
            .plan_draft
            .as_ref()
            .filter(|draft| !draft.patch().is_empty())
        {
            let (target, name, detail) = plan_entry(draft);
            push(
                target,
                if self.current() == "Plans" {
                    "Plans"
                } else {
                    "Plan board"
                },
                name,
                detail,
            );
        }
        if !self.settings_draft.patch().is_empty() {
            push(
                Target::Settings,
                "Settings",
                "Hub settings".into(),
                "Changed configuration overrides".into(),
            );
        }
        if self.memory_record_dirty() {
            push(
                Target::Memory,
                "Memory",
                translations::text(self.locale, "Memory record").into(),
                "Memory record changes".into(),
            );
        }
        if self.current() == "Tasks" && self.task_form_dirty() {
            push(
                Target::Task,
                "Tasks",
                title(self.locale, &self.goal, "New task"),
                "Task contract".into(),
            );
        }
        for (scope, view, cached) in self
            .view_cache
            .iter()
            .rev()
            .filter(|(scope, _, _)| *scope == self.scope_id)
        {
            let _ = scope;
            if let Some(draft) = cached
                .plan_draft
                .as_ref()
                .filter(|draft| !draft.patch().is_empty())
            {
                let (target, name, detail) = plan_entry(draft);
                push(
                    target,
                    if view == "Plans" {
                        "Plans"
                    } else {
                        "Plan board"
                    },
                    name,
                    detail,
                );
            }
            if !cached.settings_draft.patch().is_empty() {
                push(
                    Target::Settings,
                    "Settings",
                    "Hub settings".into(),
                    "Changed configuration overrides".into(),
                );
            }
            if view == "Tasks" && form_dirty(&cached.task_form, &cached.description) {
                push(
                    Target::Task,
                    "Tasks",
                    title(self.locale, &cached.task_form.goal, "New task"),
                    "Task contract".into(),
                );
            }
        }
        for draft in self
            .parked_plan_drafts
            .iter()
            .rev()
            .filter(|draft| !draft.patch().is_empty())
        {
            let (target, name, detail) = plan_entry(draft);
            push(target, "Plan board", name, detail);
        }
        if self.project_settings_dirty() {
            push(
                Target::ProjectConfig,
                "Project config",
                "Project settings".into(),
                "Repository configuration".into(),
            );
        }
        let editor = &self.knowledge_workflow.editor;
        if editor.has_unsaved_changes() {
            push(
                Target::Knowledge,
                "Knowledge",
                title(
                    self.locale,
                    editor.draft.as_ref().map_or("", |d| d.title.as_str()),
                    "Knowledge record",
                ),
                if editor.recovery_ready() {
                    "Save outcome needs review".into()
                } else {
                    "Knowledge record changes".into()
                },
            );
        }
        if self.drafts.new_plan.is_dirty() {
            push(
                Target::NewPlan,
                "Plans",
                title(self.locale, &self.drafts.new_plan.title, "New plan"),
                "New plan".into(),
            );
        }
        for (id, draft) in self
            .drafts
            .new_plan_tasks
            .iter()
            .filter(|(_, draft)| draft.is_dirty())
        {
            push(
                Target::NewPlanTask(id.clone()),
                "Plans",
                title(self.locale, &draft.title, "New task in a plan"),
                "New task in a plan".into(),
            );
        }
        entries
    }

    pub(super) fn resume_draft(&mut self, ctx: &egui::Context, entry: &DraftEntry) -> bool {
        if !self.can_navigate()
            || entry.scope_id != self.scope_id
            || !self
                .draft_inventory()
                .iter()
                .any(|current| current.target == entry.target)
        {
            return false;
        }
        let plan = match &entry.target {
            Target::Plan(plan, task) => self
                .plan_draft
                .iter()
                .chain(
                    self.view_cache
                        .iter()
                        .filter(|(scope, _, _)| *scope == self.scope_id)
                        .filter_map(|(_, _, cached)| cached.plan_draft.as_ref()),
                )
                .chain(self.parked_plan_drafts.iter())
                .find(|draft| {
                    &draft.plan_id == plan && &draft.task_id == task && !draft.patch().is_empty()
                })
                .cloned(),
            _ => None,
        };
        let (page, view) = view_destination(entry.view).expect("draft destination exists");
        if !self.navigate(page, view) {
            return false;
        }
        match &entry.target {
            Target::Plan(_, _) => {
                let Some(draft) = plan else {
                    return false;
                };
                if !self.select_plan_target(&draft.plan_id, &draft.task_id, &draft.revision) {
                    return false;
                }
                self.plan_draft = Some(draft);
                self.record_detail = None;
            }
            Target::Knowledge => {
                self.knowledge_workflow.section = knowledge_workflow::Section::Records
            }
            Target::NewPlan => self.drafts.open_new_plan = true,
            Target::NewPlanTask(plan_id) => {
                if !self.select_plan_target(plan_id, "", "") {
                    return false;
                }
                self.drafts.open_new_task = true;
                self.submit(
                    ctx,
                    "Plan detail".into(),
                    request("plan_detail", json!({"root":self.repo,"id":plan_id})),
                );
            }
            Target::Memory => {
                let panel = if !self.memory_key.trim().is_empty()
                    || !self.memory_value.trim().is_empty()
                {
                    "create"
                } else if self.memory_quarantine_reason_dirty() {
                    "manage"
                } else {
                    "search"
                };
                self.set_memory_panel_key(ctx, panel);
            }
            _ => {}
        }
        self.shell.open_plan_editor = !matches!(&entry.target, Target::Memory);
        self.shell.drafts_open = false;
        self.status = "Draft restored. Review your changes before saving.".into();
        true
    }

    pub(super) fn request_workspace_transition(
        &mut self,
        ctx: &egui::Context,
        transition: Transition,
    ) {
        if self.drafts.pending.is_some()
            || (self.pending.is_some() && !matches!(&transition, Transition::Close))
        {
            return;
        }
        if self.retrieval_review.dirty() {
            self.status = translations::text(self.locale, "Save or discard the review before leaving.").into();
            return;
        }
        if self.draft_inventory().is_empty() {
            self.perform_workspace_transition(ctx, transition);
        } else {
            self.shell.command_open = false;
            self.shell.project_open = false;
            self.shell.drafts_open = false;
            self.drafts.restore_focus = ctx.memory(|memory| memory.focused());
            self.drafts.pending = Some(PendingTransition {
                scope_id: self.scope_id,
                transition,
            });
        }
    }

    fn perform_workspace_transition(&mut self, ctx: &egui::Context, transition: Transition) {
        match transition {
            Transition::Project { root, destination } => {
                self.apply_repository(ctx, root, destination, None)
            }
            Transition::ProjectItem { root, destination, id } => {
                self.apply_repository(ctx, root, Some(destination), Some(id))
            }
            Transition::Installation {
                root,
                python,
                config,
            } => {
                self.install = Install {
                    root: PathBuf::from(root),
                    python: PathBuf::from(python),
                    config: (!config.trim().is_empty()).then(|| PathBuf::from(config)),
                };
                self.service = None;
                self.installation_error = None;
                self.installation_prompted = true;
                self.status = "Checking the selected Hub installation…".into();
                self.reset_scope();
                ctx.data_mut(|data| {
                    data.remove::<Vec<Value>>(egui::Id::unique("registered_project_inventory"));
                });
                self.operator_catalog.clear();
                self.repo.clear();
                self.installation_open = false;
                self.last_probe = Instant::now() - Duration::from_secs(30);
            }
            Transition::Close => {
                self.drafts.allow_close = true;
                self.drafts.tray_unavailable_close_warning = false;
                ctx.send_viewport_cmd(egui::ViewportCommand::Close);
            }
        }
    }

    pub(super) fn protect_window_close(&mut self, ctx: &egui::Context) {
        if !ctx.input(|i| i.viewport().close_requested()) {
            return;
        }
        match crate::tray::close_behavior(
            self.tray.is_some(),
            !self.draft_inventory().is_empty(),
            self.drafts.allow_close,
        ) {
            crate::tray::CloseBehavior::HideToTray => {
                ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
                ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
            }
            crate::tray::CloseBehavior::TrayUnavailable => {
                ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
                self.drafts.tray_unavailable_close_warning = true;
                self.status = crate::tray::tray_unavailable_close_warning(self.locale).into();
            }
            crate::tray::CloseBehavior::ExitDesktop => {}
        }
    }

    pub(super) fn draft_dialogs(&mut self, ctx: &egui::Context) {
        let locale = self.locale;
        if self
            .drafts
            .pending
            .as_ref()
            .is_some_and(|pending| pending.scope_id != self.scope_id)
        {
            self.drafts.pending = None;
            self.drafts.restore_focus = None;
        }
        if self.drafts.pending.is_none() {
            if let Some(focus) = self.drafts.restore_focus.take() {
                ctx.memory_mut(|memory| memory.request_focus(focus));
            }
        }
        if self.drafts.pending.is_some() {
            let entries = self.draft_inventory();
            let mut decision = None;
            egui::Modal::new(egui::Id::unique("unsaved_workspace_transition")).show(ctx,|ui| {
                ui.set_width((ctx.input(|i|i.content_rect().width())-48.0).clamp(260.0,520.0));
                ui.heading(translations::text(locale, "Keep your unsaved work?"));
                let (description,action)=match &self.drafts.pending.as_ref().unwrap().transition {
                    Transition::Project {root,..} | Transition::ProjectItem {root,..} => (translations::text(locale, "Opening {} will discard these drafts.").replace("{}", shell::repository_name(root)),translations::text(locale, "Discard and switch")),
                    Transition::Installation {..} => (translations::text(locale, "Changing the Hub installation will discard these drafts.").into(),translations::text(locale, "Discard and change")),
                    Transition::Close => (translations::text(locale, "These changes have not been saved. Closing this window will discard them.").into(),translations::text(locale, "Discard and close")),
                };
                ui.label(description);
                egui::ScrollArea::vertical().max_height(220.0).show(ui,|ui| {
                    for entry in &entries { ui.label(format!("• {} · {}",entry.title,localized_draft_detail(locale, &entry.detail))); }
                });
                ui.small(translations::text(locale, "You can return to each editor to review and save. Nothing is saved automatically."));
                ui.add_space(8.0);
                ui.horizontal_wrapped(|ui| {
                    if ui.button(translations::text(locale, "Keep working")).clicked() { decision=Some(0); }
                    if ui.button(translations::text(locale, "Review drafts")).clicked() { decision=Some(1); }
                    if ui.button(action).clicked() { decision=Some(2); }
                });
            });
            if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape)) {
                decision = Some(0);
            }
            if let Some(decision) = decision {
                let pending = self.drafts.pending.take().unwrap();
                if decision == 2 {
                    self.perform_workspace_transition(ctx, pending.transition);
                }
                if decision != 0 {
                    self.drafts.restore_focus = None;
                }
                if decision == 1 {
                    self.installation_open = false;
                    self.shell.drafts_open = true;
                }
            }
        }
        if self.shell.drafts_open && self.drafts.pending.is_none() {
            let mut open = true;
            let mut selected = None;
            egui::Window::new(translations::text(locale, "Unsaved work"))
                .open(&mut open)
                .collapsible(false)
                .default_width(560.0)
                .show(ctx, |ui| {
                    ui.label(translations::text(
                        locale,
                        "Drafts are kept in this window until you save them.",
                    ));
                    let entries = self.draft_inventory();
                    if entries.is_empty() {
                        ui.label(translations::text(
                            locale,
                            "You're up to date. No unsaved changes in this project.",
                        ));
                    }
                    egui::ScrollArea::vertical()
                        .max_height(380.0)
                        .show(ui, |ui| {
                            for (index, entry) in entries.iter().enumerate() {
                                ui.push_id(index, |ui| {
                                    theme::card(ui).show(ui, |ui| {
                                        ui.strong(&entry.title);
                                        ui.small(localized_draft_detail(locale, &entry.detail));
                                        if ui
                                            .add_enabled(
                                                self.can_navigate(),
                                                egui::Button::new(translations::text(
                                                    locale,
                                                    "Resume editing",
                                                )),
                                            )
                                            .clicked()
                                        {
                                            selected = Some(entry.clone());
                                        }
                                    });
                                });
                            }
                        });
                });
            self.shell.drafts_open = open;
            if let Some(entry) = selected {
                self.resume_draft(ctx, &entry);
            }
        }
    }
}
