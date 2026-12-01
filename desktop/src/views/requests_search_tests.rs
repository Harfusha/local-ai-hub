use super::super::super::*;
use super::{trace_content_label, TRACE_SEARCH_SCOPE_NOTICE};

#[test]
fn trace_search_explains_full_filtering_before_paging() {
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("full retained set before paging"));
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("request ID and other filters"));
}

#[test]
fn trace_content_choices_name_all_supported_fields() {
    assert_eq!(trace_content_label("request"), "Request input");
    assert_eq!(trace_content_label("effective_payload"), "Effective input");
    assert_eq!(trace_content_label("output"), "Operation output");
    assert_eq!(trace_content_label("response"), "Response output");
    assert_eq!(trace_content_label("event:42"), "Event payload");
    assert_eq!(trace_content_label("unknown"), "Unknown field");
}

#[test]
fn choosing_trace_output_resets_only_content_offset() {
    let ctx = egui::Context::default();
    ctx.enable_accesskit();
    ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
    let mut app = Desktop::new();
    app.auto_probe = false;
    let (page, view) = view_destination("Trace index").unwrap();
    assert!(app.navigate(page, view));
    app.entity = "trace_selected".into();
    app.trace_content_offset = 100;
    app.trace_cursor = 7;
    let frame = |app: &mut Desktop, events| {
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1800.0, 1800.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.requests(ui, &ctx),
        )
    };
    let find = |output: &egui::FullOutput, name: &str| {
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        let node = update
            .nodes
            .iter()
            .find(|(_, n)| n.label() == Some(name) || n.value() == Some(name))
            .and_then(|(_, n)| n.bounds())
            .unwrap_or_else(|| panic!("missing {name}"));
        egui::pos2(
            ((node.x0 + node.x1) / 2.0) as f32,
            ((node.y0 + node.y1) / 2.0) as f32,
        )
    };
    let click = |app: &mut Desktop, pos| {
        for pressed in [true, false] {
            let _ = frame(
                app,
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
    };
    let _ = frame(&mut app, vec![]);
    let initial = frame(&mut app, vec![]);
    click(&mut app, find(&initial, "Request input"));
    let menu = frame(&mut app, vec![]);
    click(&mut app, find(&menu, "Operation output"));
    assert_eq!(app.trace_content_field, "output");
    assert_eq!(app.trace_content_offset, 0);
    assert_eq!(app.trace_cursor, 7);
    assert_eq!(app.entity, "trace_selected");
}
