use super::*;
use serde_json::Value;

const MAX_GRAPH_ITEMS: usize = 48;
const MAX_EVIDENCE_IDS: usize = 8;

pub(super) fn show(ui: &mut egui::Ui, locale: crate::settings::Locale, draft: &Value) {
    let entities = draft["entities"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default();
    let relationships = draft["relationships"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default();

    if entities.is_empty() && relationships.is_empty() {
        return;
    }

    egui::CollapsingHeader::new(translations::text(locale, "Business logic graph"))
        .default_open(false)
        .show(ui, |ui| {
            ui.label(format!(
                "{} · {}",
                translations::text(locale, "Entities"),
                entities.len()
            ));

            if entities.is_empty() {
                ui.weak(translations::text(
                    locale,
                    "No business logic entities are available.",
                ));
            } else {
                ui.label(translations::text(locale, "Graph entities"));
                let graph = draw_graph_canvas(ui, entities, relationships);
                ui.label(translations::text(locale, "Click a node to inspect its evidence."));
                if graph.unrepresented_relationships > 0 {
                    ui.weak(translations::text(
                        locale,
                        "Some relationships are not represented in the diagram; see the list below.",
                    ));
                }
                for index in graph.expanded_entities {
                    if let Some(entity) = entities.get(index) {
                        ui.group(|ui| {
                            ui.strong(entity_title(entity, index));
                            show_record_details(ui, locale, draft, entity);
                        });
                    }
                }
                if entities.len() > MAX_GRAPH_ITEMS {
                    ui.weak(format!(
                        "{} {}",
                        translations::text(locale, "More entities omitted from this view:"),
                        entities.len() - MAX_GRAPH_ITEMS
                    ));
                }
            }

            if !relationships.is_empty() {
                ui.separator();
                ui.label(format!(
                    "{} · {}",
                    translations::text(locale, "Relationships"),
                    relationships.len()
                ));
                for (index, relationship) in relationships.iter().take(MAX_GRAPH_ITEMS).enumerate()
                {
                    let source = endpoint_label(
                        relationship,
                        &["source_entity", "source_entity_id", "source", "from"],
                        entities,
                    );
                    let target = endpoint_label(
                        relationship,
                        &["target_entity", "target_entity_id", "target", "to"],
                        entities,
                    );
                    let title = format!("{source}  →  {target}");
                    ui.push_id(("business_logic_relationship", index), |ui| {
                        egui::CollapsingHeader::new(title).show(ui, |ui| {
                            show_record_details(ui, locale, draft, relationship);
                        });
                    });
                }
                if relationships.len() > MAX_GRAPH_ITEMS {
                    ui.weak(format!(
                        "{} {}",
                        translations::text(locale, "More relationships omitted from this view:"),
                        relationships.len() - MAX_GRAPH_ITEMS
                    ));
                }
            }
        });
}

#[derive(Default)]
struct GraphCanvasState {
    expanded_entities: Vec<usize>,
    unrepresented_relationships: usize,
}

// Draw the arrowhead in the gap before the target, not under its filled node.
fn relationship_segments(
    source: egui::Pos2,
    target: egui::Pos2,
    node_size: egui::Vec2,
) -> [[egui::Pos2; 2]; 3] {
    let direction = (target - source).normalized();
    let boundary_distance = |margin: f32| {
        ((node_size.x * 0.5 + margin) / direction.x.abs())
            .min((node_size.y * 0.5 + margin) / direction.y.abs())
    };
    let start = source + direction * boundary_distance(0.0);
    // The 5px target margin keeps both 4px arrowhead wings outside its rect.
    let end = target - direction * boundary_distance(5.0);
    let perpendicular = egui::vec2(-direction.y, direction.x);
    let arrow_base = end - direction * 8.0;
    [
        [start, end],
        [end, arrow_base + perpendicular * 4.0],
        [end, arrow_base - perpendicular * 4.0],
    ]
}

fn draw_graph_canvas(
    ui: &mut egui::Ui,
    entities: &[Value],
    relationships: &[Value],
) -> GraphCanvasState {
    let node_count = entities.len().min(MAX_GRAPH_ITEMS);
    if node_count == 0 {
        return GraphCanvasState::default();
    }

    let width = ui.available_width().clamp(180.0, 960.0);
    let columns = ((width / 176.0).floor() as usize)
        .clamp(1, 4)
        .min(node_count);
    let horizontal_gap = 16.0;
    let node_width = (width - horizontal_gap * (columns.saturating_sub(1) as f32)) / columns as f32;
    let node_height = 44.0;
    let node_size = egui::vec2(node_width.min(260.0), node_height);
    let vertical_gap = 56.0;
    let rows = node_count.div_ceil(columns);
    let height = rows as f32 * node_height + rows.saturating_sub(1) as f32 * vertical_gap;
    let (canvas, _) = ui.allocate_exact_size(egui::vec2(width, height), egui::Sense::hover());
    let painter = ui.painter_at(canvas);
    let centers = (0..node_count)
        .map(|index| {
            let column = index % columns;
            let row = index / columns;
            egui::pos2(
                canvas.left() + column as f32 * (node_width + horizontal_gap) + node_width / 2.0,
                canvas.top() + row as f32 * (node_height + vertical_gap) + node_height / 2.0,
            )
        })
        .collect::<Vec<_>>();

    let edge_color = ui.visuals().weak_text_color();
    let mut unrepresented_relationships = 0;
    for relationship in relationships.iter().take(MAX_GRAPH_ITEMS) {
        let (Some(source), Some(target)) = (
            endpoint_index(
                relationship,
                &["source_entity", "source_entity_id", "source", "from"],
                entities,
            ),
            endpoint_index(
                relationship,
                &["target_entity", "target_entity_id", "target", "to"],
                entities,
            ),
        ) else {
            unrepresented_relationships += 1;
            continue;
        };
        if source >= node_count || target >= node_count || source == target {
            unrepresented_relationships += 1;
            continue;
        }

        let stroke = egui::Stroke::new(1.5, edge_color);
        for segment in relationship_segments(centers[source], centers[target], node_size) {
            painter.line_segment(segment, stroke);
        }
    }

    let mut expanded_entities = Vec::new();
    for (index, (entity, center)) in entities.iter().zip(centers).enumerate() {
        if index >= node_count {
            break;
        }
        let key = entity_identity(entity, index);
        let state_id = ui
            .scope_id()
            .with(("business_logic_graph_node", index, key));
        let mut state = egui::collapsing_header::CollapsingState::load_with_default_open(
            ui.ctx(),
            state_id,
            false,
        );
        let node_rect = egui::Rect::from_center_size(center, node_size);
        let response = ui.interact(node_rect, state_id.with("select"), egui::Sense::click());
        let title = entity_title(entity, index);
        response.widget_info(|| {
            egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), title.clone())
        });
        if response.clicked() {
            state.set_open(!state.is_open());
        }
        state.store(ui.ctx());
        // The node opens evidence details. Expose the same state to screen readers.
        ui.ctx().accesskit_node_builder(response.id, |node| node.set_expanded(state.is_open()));

        let visuals = ui.style().interact_selectable(&response, state.is_open());
        painter.rect_filled(node_rect, 6.0, visuals.bg_fill);
        painter.rect_stroke(node_rect, 6.0, visuals.bg_stroke, egui::StrokeKind::Inside);
        let mut title_layout = egui::text::LayoutJob::simple(
            title,
            egui::FontId::proportional(14.0),
            visuals.text_color(),
            (node_rect.width() - 12.0).max(1.0),
        );
        title_layout.wrap.max_rows = 1;
        title_layout.wrap.break_anywhere = true;
        title_layout.wrap.overflow_character = Some('…');
        let title_galley = ui.fonts_mut(|fonts| fonts.layout_job(title_layout));
        let title_origin = node_rect.center() - title_galley.size() * 0.5;
        painter.with_clip_rect(node_rect.shrink(4.0))
            .galley(title_origin, title_galley, visuals.text_color());
        if state.is_open() {
            expanded_entities.push(index);
        }
    }
    GraphCanvasState {
        expanded_entities,
        unrepresented_relationships,
    }
}

fn entity_title(entity: &Value, index: usize) -> String {
    first_string(entity, &["title", "name", "statement", "label"])
        .map(str::to_owned)
        .unwrap_or_else(|| format!("Entity {}", index + 1))
}

fn entity_identity(entity: &Value, index: usize) -> String {
    first_string(entity, &["id", "entity_id", "key", "name", "title"])
        .map(str::to_owned)
        .unwrap_or_else(|| format!("entity-{index}"))
}

fn endpoint_index(relationship: &Value, keys: &[&str], entities: &[Value]) -> Option<usize> {
    let endpoint = keys.iter().find_map(|key| relationship.get(*key))?;
    let endpoint_id = endpoint
        .as_str()
        .or_else(|| first_string(endpoint, &["id", "entity_id", "key", "name", "title"]))?;
    entities.iter().enumerate().find_map(|(index, entity)| {
        ["id", "entity_id", "key", "name", "title"]
            .iter()
            .filter_map(|key| entity.get(*key).and_then(Value::as_str))
            .any(|value| value == endpoint_id)
            .then_some(index)
    })
}

fn endpoint_label(relationship: &Value, keys: &[&str], entities: &[Value]) -> String {
    let Some(endpoint) = keys.iter().find_map(|key| relationship.get(*key)) else {
        return "Unknown entity".to_owned();
    };
    let endpoint_id = endpoint
        .as_str()
        .or_else(|| first_string(endpoint, &["id", "entity_id", "key", "name", "title"]));
    let Some(endpoint_id) = endpoint_id else {
        return "Unknown entity".to_owned();
    };

    entities
        .iter()
        .enumerate()
        .find(|(_, entity)| {
            ["id", "entity_id", "key", "name", "title"]
                .iter()
                .filter_map(|key| entity.get(*key).and_then(Value::as_str))
                .any(|value| value == endpoint_id)
        })
        .map(|(index, entity)| entity_title(entity, index))
        .unwrap_or_else(|| endpoint_id.to_owned())
}

fn show_record_details(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    draft: &Value,
    record: &Value,
) {
    if let Some(statement) = first_string(record, &["statement", "description", "summary", "text"])
    {
        ui.label(statement);
    }

    let Some(evidence) = record["evidence_ids"].as_array() else {
        ui.weak(translations::text(
            locale,
            "No evidence is attached to this item.",
        ));
        return;
    };
    if evidence.is_empty() {
        ui.weak(translations::text(
            locale,
            "No evidence is attached to this item.",
        ));
        return;
    }

    ui.label(translations::text(locale, "Evidence"));
    for evidence_id in evidence.iter().take(MAX_EVIDENCE_IDS) {
        if let Some(evidence_id) = evidence_id.as_str() {
            ui.monospace(evidence_id);
        }
    }
    if evidence.len() > MAX_EVIDENCE_IDS {
        ui.weak(format!(
            "{} {}",
            translations::text(locale, "More evidence references omitted:"),
            evidence.len() - MAX_EVIDENCE_IDS
        ));
    }

    let verified_sources = super::knowledge::project_business_logic_claim_sources(draft, record);
    if verified_sources.is_empty() {
        ui.weak(translations::text(
            locale,
            "No verified source locator is available for this item.",
        ));
        return;
    }
    ui.label(translations::text(locale, "Verified source locations"));
    for source in verified_sources {
        let (Some(path), Some(start_line), Some(end_line), Some(content_digest)) = (
            source["path"].as_str(),
            source["start_line"].as_u64(),
            source["end_line"].as_u64(),
            source["content_digest"].as_str(),
        ) else {
            continue;
        };
        ui.monospace(format!("{path}:{start_line}-{end_line}"));
        ui.small(format!("SHA-256 {content_digest}"));
    }
}

fn first_string<'a>(value: &'a Value, keys: &[&str]) -> Option<&'a str> {
    keys.iter()
        .find_map(|key| value.get(*key).and_then(Value::as_str))
        .filter(|text| !text.trim().is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn relationship_endpoints_resolve_to_entity_titles() {
        let entities = json!([
            {"id": "customer", "title": "Customer"},
            {"id": "policy", "title": "Policy"}
        ]);
        let relationship = json!({
            "source_entity": "customer",
            "target_entity": "policy"
        });
        let entities = entities.as_array().unwrap();

        assert_eq!(
            endpoint_label(&relationship, &["source_entity"], entities),
            "Customer"
        );
        assert_eq!(
            endpoint_label(&relationship, &["target_entity"], entities),
            "Policy"
        );
        assert_eq!(
            endpoint_index(&relationship, &["source_entity"], entities),
            Some(0)
        );
        assert_eq!(
            endpoint_index(&relationship, &["target_entity"], entities),
            Some(1)
        );
    }

    #[test]
    fn unresolved_and_missing_endpoints_are_not_invented() {
        let entities = json!([{"id": "customer", "title": "Customer"}]);
        let relationship = json!({"source_entity": "missing-id"});
        let entities = entities.as_array().unwrap();

        assert_eq!(
            endpoint_label(&relationship, &["source_entity"], entities),
            "missing-id"
        );
        assert_eq!(
            endpoint_label(&relationship, &["target_entity"], entities),
            "Unknown entity"
        );
        assert_eq!(
            endpoint_index(&relationship, &["target_entity"], entities),
            None
        );
    }

    #[test]
    fn invalid_evidence_locator_fails_closed_in_the_graph() {
        let draft = json!({
            "evidence": [{
                "id": "ev-1",
                "source": {
                    "path": "../outside.rs",
                    "content_digest": "aabb",
                    "start_line": 1,
                    "end_line": 2
                }
            }]
        });
        let entity = json!({"evidence_ids": ["ev-1"]});

        assert!(super::knowledge::project_business_logic_claim_sources(&draft, &entity).is_empty());
    }

    #[test]
    fn valid_evidence_locator_is_available_to_the_graph() {
        let digest = "a".repeat(64);
        let draft = json!({
            "evidence": [{
                "id": "ev-1",
                "source": {
                    "path": "src/orders.rs",
                    "content_digest": digest,
                    "start_line": 12,
                    "end_line": 16
                }
            }]
        });
        let entity = json!({"evidence_ids": ["ev-1"]});
        let locators = super::knowledge::project_business_logic_claim_sources(&draft, &entity);

        assert_eq!(locators.len(), 1);
        assert_eq!(locators[0]["path"], "src/orders.rs");
        assert_eq!(locators[0]["start_line"], 12);
        assert_eq!(locators[0]["end_line"], 16);
    }

    #[test]
    fn graph_arrowheads_are_outside_both_filled_nodes() {
        for node_width in [164.0, 180.0, 260.0] {
            let size = egui::vec2(node_width, 44.0);
            let source = egui::pos2(300.0, 300.0);
            for (dx, dy) in [
                (node_width + 16.0, 0.0),
                (-(node_width + 16.0), 0.0),
                (0.0, 100.0),
                (0.0, -100.0),
                (node_width + 16.0, 100.0),
                (-(node_width + 16.0), 100.0),
                ((node_width + 16.0) * 3.0, -100.0),
                (-(node_width + 16.0) * 3.0, -100.0),
            ] {
                let target = source + egui::vec2(dx, dy);
                let from_rect = egui::Rect::from_center_size(source, size);
                let to_rect = egui::Rect::from_center_size(target, size);
                let segments = relationship_segments(source, target, size);
                let direction = (target - source).normalized();
                for wing in &segments[1..] {
                    assert_eq!(wing[0], segments[0][1]);
                    for point in wing {
                        assert!(!from_rect.contains(*point));
                        assert!(!to_rect.contains(*point));
                    }
                    let arrow = wing[0] - wing[1];
                    assert!(arrow.x * direction.x + arrow.y * direction.y > 7.9);
                }
                let shaft = segments[0][1] - segments[0][0];
                assert!(shaft.x * direction.x + shaft.y * direction.y > 0.0);
            }
        }
    }

    #[test]
    fn graph_canvas_renders_a_resolved_relationship() {
        let context = egui::Context::default();
        let entities = json!([
            {"id": "customer", "title": "Customer"},
            {"id": "policy", "title": "Policy"}
        ]);
        let relationships = json!([
            {"source_entity": "customer", "target_entity": "policy", "statement": "owns"}
        ]);
        let mut graph_state = GraphCanvasState::default();

        let mut output = context.run_ui(Default::default(), |context| {
            egui::CentralPanel::default().show(context, |ui| {
                graph_state = draw_graph_canvas(
                    ui,
                    entities.as_array().unwrap(),
                    relationships.as_array().unwrap(),
                );
            });
        });

        assert_eq!(graph_state.unrepresented_relationships, 0);
        assert!(output.shapes.len() >= 5);
        output.textures_delta.clear();
    }

    #[test]
    fn long_graph_node_titles_are_elided_within_the_node() {
        let context = egui::Context::default();
        context.enable_accesskit();
        let title = "Long entity title ".repeat(30);
        let entities = json!([{"id": "long", "title": title.clone()}]);
        let mut output = context.run_ui(egui::RawInput::default(), |ctx| {
            egui::CentralPanel::default().show(ctx, |ui| {
                draw_graph_canvas(ui, entities.as_array().unwrap(), &[]);
            });
        });
        output.textures_delta.clear();
        assert!(output.shapes.iter().any(|shape| matches!(
            &shape.shape, egui::Shape::Text(text) if text.galley.elided
        )));
        assert!(output.platform_output.accesskit_update.as_ref().unwrap().nodes.iter()
            .any(|(_, node)| node.label() == Some(title.as_str())));
    }

    #[test]
    fn clicking_a_graph_node_expands_its_details() {
        let context = egui::Context::default();
        context.enable_accesskit();
        let entities = json!([{"id": "customer", "title": "Customer"}]);
        let mut node_center = egui::Pos2::ZERO;
        let mut graph_state = GraphCanvasState::default();

        let mut output = context.run_ui(egui::RawInput::default(), |context| {
            egui::CentralPanel::default().show(context, |ui| {
                let canvas_left = ui.available_rect_before_wrap().left();
                let canvas_top = ui.available_rect_before_wrap().top();
                let canvas_width = ui.available_width().clamp(180.0, 960.0);
                node_center = egui::pos2(canvas_left + canvas_width / 2.0, canvas_top + 22.0);
                graph_state = draw_graph_canvas(ui, entities.as_array().unwrap(), &[]);
            });
        });
        assert_eq!(
            output.platform_output.accesskit_update.as_ref().unwrap().nodes.iter()
                .find(|(_, node)| node.label() == Some("Customer"))
                .and_then(|(_, node)| node.is_expanded()),
            Some(false)
        );
        output.textures_delta.clear();

        let mut input = egui::RawInput::default();
        input.events.push(egui::Event::PointerMoved(node_center));
        input.events.push(egui::Event::PointerButton {
            pos: node_center,
            button: egui::PointerButton::Primary,
            pressed: true,
            modifiers: Default::default(),
        });
        let mut output = context.run_ui(input, |context| {
            egui::CentralPanel::default().show(context, |ui| {
                graph_state = draw_graph_canvas(ui, entities.as_array().unwrap(), &[]);
            });
        });
        output.textures_delta.clear();

        let mut input = egui::RawInput::default();
        input.events.push(egui::Event::PointerMoved(node_center));
        input.events.push(egui::Event::PointerButton {
            pos: node_center,
            button: egui::PointerButton::Primary,
            pressed: false,
            modifiers: Default::default(),
        });
        let mut output = context.run_ui(input, |context| {
            egui::CentralPanel::default().show(context, |ui| {
                graph_state = draw_graph_canvas(ui, entities.as_array().unwrap(), &[]);
            });
        });
        output.textures_delta.clear();

        assert_eq!(graph_state.expanded_entities, vec![0]);
        assert_eq!(
            output.platform_output.accesskit_update.as_ref().unwrap().nodes.iter()
                .find(|(_, node)| node.label() == Some("Customer"))
                .and_then(|(_, node)| node.is_expanded()),
            Some(true)
        );
    }
}
