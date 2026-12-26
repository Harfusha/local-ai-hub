use super::*;

fn inventory_labels(
    locale: crate::settings::Locale,
    offset: usize,
    snapshot: Value,
) -> Vec<String> {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.locale = locale;
    (app.page, app.view) = view_destination("Search workspaces").unwrap();
    app.snapshot_view = "Search workspaces".into();
    app.snapshot = Some(snapshot);
    app.workspace_page_offset = offset;
    let ctx = egui::Context::default();
    theme::install(&ctx);
    ctx.enable_accesskit();
    let frame = || egui::RawInput {
        screen_rect: Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(800.0, 600.0),
        )),
        ..Default::default()
    };
    let _ = crate::run_ui_frame(&ctx, frame(), |ui| app.models(ui, &ctx));
    let output = crate::run_ui_frame(&ctx, frame(), |ui| app.models(ui, &ctx));
    output
        .platform_output
        .accesskit_update
        .unwrap()
        .nodes
        .into_iter()
        .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
        .collect()
}

#[test]
fn index_inventory_opens_registered_projects() {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.repo = "C:\\Projects\\registered-alpha".into();
    (app.page, app.view) = view_destination("Search workspaces").unwrap();
    app.snapshot_view = "Search workspaces".into();
    let context = egui::Context::default();
    theme::install(&context);
    context.enable_accesskit();
    let frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 600.0))),
                events,
                ..Default::default()
            },
            |ui| app.models(ui, &context),
        )
    };
    let _ = frame(&mut app, vec![]);
    let output = frame(&mut app, vec![]);
    let bounds = output.platform_output.accesskit_update.unwrap().nodes.iter()
        .find(|(_, node)| node.role() == egui::accesskit::Role::Button && node.label() == Some("Open Projects"))
        .and_then(|(_, node)| node.bounds()).expect("Projects shortcut is accessible");
    let position = egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32, ((bounds.y0 + bounds.y1) / 2.0) as f32);
    for pressed in [true, false] {
        let _ = frame(&mut app, vec![
            egui::Event::PointerMoved(position),
            egui::Event::PointerButton { pos: position, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE },
        ]);
    }
    assert_eq!(app.current(), "Projects");
    assert_eq!(app.repo, "C:\\Projects\\registered-alpha");
}

#[test]
fn index_inventory_explains_registered_projects_in_both_languages() {
    use crate::settings::Locale;
    for (locale, explanation, button) in [
        (
            Locale::English,
            "This inventory lists RAG workspaces. Projects also includes registered projects without a RAG index.",
            "Open Projects",
        ),
        (
            Locale::Czech,
            "Tento přehled uvádí RAG indexy. Projekty zahrnují i registrované projekty bez RAG indexu.",
            "Otevřít projekty",
        ),
    ] {
        let labels = inventory_labels(locale, 0, json!({"success":true,"total":0,"workspaces":[]}));
        assert!(labels.iter().any(|label| label == explanation));
        assert!(labels.iter().any(|label| label == button));
    }
    assert!(view_destination("Projects").is_some());
}

#[test]
fn workspace_pages_handle_empty_last_and_stale_offsets() {
    assert_eq!(workspace_page_bounds(0, 0, 0), (0, 0));
    assert_eq!(workspace_page_bounds(200, 0, 250), (0, 0));
    assert_eq!(workspace_page_bounds(200, 50, 250), (201, 250));
    assert_eq!(workspace_page_bounds(300, 0, 250), (0, 0));
}

#[test]
fn workspace_results_are_not_reused_for_a_different_query() {
    assert!(workspace_response_matches_query(&json!({"query": ""}), ""));
    assert!(workspace_response_matches_query(&json!({"query": " Scan2Cad "}), "Scan2Cad"));
    assert!(!workspace_response_matches_query(&json!({"query": "Scan2Cad"}), "Home"));
    assert!(!workspace_response_matches_query(
        &json!({"query": "old", "total": 0, "workspaces": []}),
        "new",
    ));
}

#[test]
fn workspace_inventory_requests_bind_query_and_reset_cursor_when_searched() {
    let mut app = Desktop::ready_for_test();
    (app.page, app.view) = view_destination("Search workspaces").unwrap();
    app.filter = "Scan2Cad".into();
    app.workspace_page_offset = 100;

    let request = app.inventory_request("Search workspaces", false).payload;
    assert_eq!(request["args"]["query"], "Scan2Cad");
    assert_eq!(request["args"]["offset"], 100);

    app.workspace_page_offset = 0;
    let new_search = app.current_read_request();
    assert_eq!(new_search["args"]["query"], "Scan2Cad");
    assert_eq!(new_search["args"]["offset"], 0);
}

#[test]
fn index_inventory_has_one_empty_state_and_readable_page_ranges() {
    use crate::settings::Locale;
    let empty = inventory_labels(
        Locale::English,
        100,
        json!({"success":true,"total":0,"workspaces":[]}),
    );
    assert!(empty
        .iter()
        .any(|label| label == "No RAG workspaces are reported."));
    assert!(empty.iter().any(|label| label == "Search all indexes"));
    for label in ["Previous", "Next", "Review this page"] {
        assert!(
            empty.iter().all(|item| item != label),
            "Unexpected empty control: {label}"
        );
    }
    assert!(empty.iter().all(|label| !label.contains("0–0")));

    for (locale, expected) in [
        (Locale::English, "Workspaces 101–102 of 104"),
        (Locale::Czech, "Pracovní prostory 101–102 z 104"),
    ] {
        let rows = inventory_labels(
            locale,
            100,
            json!({"success":true,"total":104,"workspaces":[{"root":"/repo"},{"root":"/other"}]}),
        );
        assert!(
            rows.iter().any(|label| label == expected),
            "Expected {expected:?} in {rows:?}"
        );
    }
}

#[test]
fn index_inventory_opens_knowledge_without_losing_project_scope() {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    app.repo = "C:\\Projects\\registered-alpha".into();
    (app.page, app.view) = view_destination("Search workspaces").unwrap();
    app.snapshot_view = "Search workspaces".into();

    let context = egui::Context::default();
    theme::install(&context);
    context.enable_accesskit();
    let frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 600.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.models(ui, &context),
        )
    };
    let _ = frame(&mut app, vec![]);
    let output = frame(&mut app, vec![]);
    let tree = output.platform_output.accesskit_update.unwrap();
    let bounds = tree
        .nodes
        .iter()
        .find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Search project knowledge")
        })
        .and_then(|(_, node)| node.bounds())
        .expect("Knowledge shortcut is accessible from the index inventory");
    let position = egui::pos2(
        ((bounds.x0 + bounds.x1) / 2.0) as f32,
        ((bounds.y0 + bounds.y1) / 2.0) as f32,
    );
    for pressed in [true, false] {
        let _ = frame(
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

    assert_eq!(app.current(), "Knowledge");
    assert_eq!(app.repo, "C:\\Projects\\registered-alpha");
}

#[test]
fn index_inventory_disables_knowledge_search_without_selected_project() {
    let mut app = Desktop::ready_for_test();
    app.auto_probe = false;
    (app.page, app.view) = view_destination("Search workspaces").unwrap();
    app.snapshot_view = "Search workspaces".into();

    let context = egui::Context::default();
    theme::install(&context);
    context.enable_accesskit();
    let input = || egui::RawInput {
        screen_rect: Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(800.0, 600.0),
        )),
        ..Default::default()
    };
    let _ = crate::run_ui_frame(&context, input(), |ui| app.models(ui, &context));
    let output = crate::run_ui_frame(&context, input(), |ui| app.models(ui, &context));
    let tree = output.platform_output.accesskit_update.unwrap();
    let button = tree.nodes.iter().find(|(_, node)| {
        node.role() == egui::accesskit::Role::Button
            && node.label() == Some("Search project knowledge")
    });
    assert!(button.is_some_and(|(_, node)| node.is_disabled()));
}
