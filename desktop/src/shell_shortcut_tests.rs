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
