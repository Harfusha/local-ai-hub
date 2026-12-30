use super::*;

fn press(app: &mut Desktop, key: egui::Key) {
    let ctx = egui::Context::default();
    let modifiers = egui::Modifiers::COMMAND;
    let input = egui::RawInput {
        events: vec![egui::Event::Key {
            key,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers,
        }],
        ..Default::default()
    };
    crate::run_ui_frame(&ctx, input, |_| app.shell_shortcuts(&ctx));
}

#[test]
fn shortcuts_do_not_open_over_another_dialog() {
    for (command, project, results, drafts) in [
        (false, true, false, false),
        (false, false, true, false),
        (false, false, false, true),
    ] {
        for key in [egui::Key::K, egui::Key::L] {
            let mut app = Desktop::ready_for_test();
            app.shell.command_open = command;
            app.shell.project_open = project;
            app.shell.results_open = results;
            app.shell.drafts_open = drafts;
            press(&mut app, key);
            assert_eq!(app.shell.command_open, command);
            assert_eq!(app.shell.project_open, project);
            assert_eq!(app.shell.results_open, results);
            assert_eq!(app.shell.drafts_open, drafts);
        }
    }
}

#[test]
fn short_sidebar_reveals_selected_view_on_navigation_and_keyboard_focus() {
    assert!(should_reveal_sidebar_row(true, true, false));
    assert!(!should_reveal_sidebar_row(true, false, false));
    assert!(!should_reveal_sidebar_row(false, true, false));
    assert!(should_reveal_sidebar_row(false, false, true));
}

#[test]
fn number_seven_opens_knowledge() {
    let mut app = Desktop::ready_for_test();
    let ctx = egui::Context::default();
    let input = egui::RawInput {
        events: vec![egui::Event::Key {
            key: egui::Key::Num7,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        }],
        ..Default::default()
    };
    crate::run_ui_frame(&ctx, input, |_| app.shell_shortcuts(&ctx));
    assert_eq!((app.page, app.view), view_destination("Knowledge").unwrap());
}

#[test]
fn section_search_only_opens_a_single_explicit_match() {
    assert_eq!(section_search_target("queue", &[3]), Some(3));
    assert_eq!(section_search_target(" ", &[3]), None);
    assert_eq!(section_search_target("queue", &[]), None);
    assert_eq!(section_search_target("queue", &[3, 4]), None);
}

#[test]
fn history_shortcuts_leave_text_editing_keys_available() {
    let mut app = Desktop::ready_for_test();
    let ctx = egui::Context::default();
    let mut text = String::new();
    let _ = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
        ui.text_edit_singleline(&mut text).request_focus();
    });
    for key in [egui::Key::ArrowLeft, egui::Key::ArrowRight] {
        let input = egui::RawInput {
            events: vec![egui::Event::Key {
                key,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::ALT,
            }],
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input, |ui| {
            assert!(ctx.egui_wants_keyboard_input());
            app.shell_shortcuts(&ctx);
            assert!(ctx.input_mut(|i| i.consume_key(egui::Modifiers::ALT, key)));
            ui.text_edit_singleline(&mut text);
        });
    }
}

#[test]
fn shortcuts_open_and_toggle_only_when_available() {
    let mut app = Desktop::ready_for_test();
    press(&mut app, egui::Key::K);
    assert!(app.shell.command_open);
    press(&mut app, egui::Key::L);
    assert!(!app.shell.project_open);
    press(&mut app, egui::Key::K);
    assert!(!app.shell.command_open);
    press(&mut app, egui::Key::L);
    assert!(app.shell.project_open);
}
