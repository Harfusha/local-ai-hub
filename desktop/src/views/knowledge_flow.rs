use super::translations;
use crate::settings::Locale;
use eframe::egui;
use serde_json::Value;
use std::collections::{HashMap, HashSet, VecDeque};

struct Node {
    id: String,
    title: String,
}

struct Edge {
    from: usize,
    to: usize,
    condition: String,
}

struct Diagram {
    nodes: Vec<Node>,
    display_titles: Vec<String>,
    edges: Vec<Edge>,
    entry: usize,
    positions: Vec<egui::Vec2>,
    size: egui::Vec2,
}

const NODE_SIZE: egui::Vec2 = egui::vec2(180.0, 52.0);

// A flow identifies steps by ID, not by title. Keep all ordinary titles unchanged,
// and make repeated titles distinguishable in both the diagram and text overview.
pub(super) fn disambiguated_titles<'a>(
    titles: HashMap<&'a str, &'a str>,
) -> HashMap<&'a str, String> {
    let mut counts = HashMap::new();
    for &title in titles.values() {
        *counts.entry(title).or_insert(0usize) += 1;
    }
    // Reserve original titles, including unique titles that happen to look like
    // a generated label. Process IDs in a stable order to resolve any collision.
    let mut used: HashSet<String> = titles.values().map(|&title| title.to_owned()).collect();
    let mut entries: Vec<_> = titles.into_iter().collect();
    entries.sort_unstable_by(|(left, _), (right, _)| left.cmp(right));
    entries
        .into_iter()
        .map(|(id, title)| {
            let label = if counts[title] == 1 {
                title.to_owned()
            } else {
                let base = format!("{title} · {id}");
                let mut label = base.clone();
                let mut suffix = 2usize;
                while !used.insert(label.clone()) {
                    label = format!("{base} · {suffix}");
                    suffix += 1;
                }
                label
            };
            (id, label)
        })
        .collect()
}

impl Diagram {
    fn parse(flow: &Value) -> Option<Self> {
        let steps = flow["steps"].as_array()?;
        let transitions = flow["transitions"].as_array()?;
        if steps.is_empty() || steps.len() > 24 || transitions.len() > 48 {
            return None;
        }
        let mut indexes = HashMap::new();
        let mut nodes = Vec::new();
        for step in steps {
            let id = step["id"].as_str()?;
            let title = step["title"].as_str()?;
            if id.is_empty() || title.is_empty() || indexes.insert(id, nodes.len()).is_some() {
                return None;
            }
            nodes.push(Node {
                id: id.into(),
                title: title.into(),
            });
        }
        let entry = *indexes.get(flow["entry"].as_str()?)?;
        let mut edges = Vec::new();
        for transition in transitions {
            edges.push(Edge {
                from: *indexes.get(transition["from"].as_str()?)?,
                to: *indexes.get(transition["to"].as_str()?)?,
                condition: transition["condition"].as_str()?.into(),
            });
        }
        let mut depths = vec![None; nodes.len()];
        depths[entry] = Some(0usize);
        let mut pending = VecDeque::from([entry]);
        while let Some(from) = pending.pop_front() {
            for edge in edges.iter().filter(|edge| edge.from == from) {
                if depths[edge.to].is_none() {
                    depths[edge.to] = Some(depths[from]? + 1);
                    pending.push_back(edge.to);
                }
            }
        }
        let disconnected = depths.iter().flatten().max().copied().unwrap_or(0) + 1;
        let mut rows = HashMap::new();
        let mut positions = Vec::new();
        let mut size = egui::vec2(0.0, 0.0);
        for depth in depths {
            let depth = depth.unwrap_or(disconnected);
            let row = rows.entry(depth).or_insert(0usize);
            let position = egui::vec2(36.0 + depth as f32 * 230.0, 36.0 + *row as f32 * 90.0);
            *row += 1;
            size.x = size.x.max(position.x + NODE_SIZE.x + 36.0);
            size.y = size.y.max(position.y + NODE_SIZE.y + 36.0);
            positions.push(position);
        }
        let display_titles = {
            let titles = disambiguated_titles(
                nodes.iter().map(|node| (node.id.as_str(), node.title.as_str())).collect(),
            );
            nodes.iter().map(|node| titles[node.id.as_str()].clone()).collect()
        };
        Some(Self {
            nodes,
            display_titles,
            edges,
            entry,
            positions,
            size,
        })
    }

    fn canvas(&self, ui: &mut egui::Ui, selected: &mut usize) -> Vec<egui::Rect> {
        let (canvas, _) = ui.allocate_exact_size(self.size, egui::Sense::hover());
        let rects: Vec<_> = self
            .positions
            .iter()
            .map(|position| egui::Rect::from_min_size(canvas.min + *position, NODE_SIZE))
            .collect();
        let color = ui.visuals().weak_text_color();
        let stroke = egui::Stroke::new(1.5, color);
        for edge in &self.edges {
            let from = rects[edge.from];
            let to = rects[edge.to];
            let start = from.right_center();
            let end = to.left_center();
            let points = if end.x > start.x {
                let middle = (start.x + end.x) * 0.5;
                vec![
                    start,
                    egui::pos2(middle, start.y),
                    egui::pos2(middle, end.y),
                    end,
                ]
            } else {
                let top = from.top().min(to.top()) - 18.0;
                vec![
                    start,
                    egui::pos2(start.x + 12.0, start.y),
                    egui::pos2(start.x + 12.0, top),
                    egui::pos2(end.x - 12.0, top),
                    egui::pos2(end.x - 12.0, end.y),
                    end,
                ]
            };
            for pair in points.windows(2) {
                ui.painter().line_segment([pair[0], pair[1]], stroke);
            }
            let direction = (end - points[points.len() - 2]).normalized();
            let normal = egui::vec2(-direction.y, direction.x);
            let back = end - direction * 8.0;
            ui.painter()
                .line_segment([end, back + normal * 4.0], stroke);
            ui.painter()
                .line_segment([end, back - normal * 4.0], stroke);
        }
        for (index, node) in self.nodes.iter().enumerate() {
            let mut button = egui::Button::new(&self.display_titles[index]);
            if index == *selected {
                button = button.fill(ui.visuals().selection.bg_fill);
            }
            if ui
                .push_id(&node.id, |ui| {
                    let response = ui.put(rects[index], button);
                    if self.display_titles[index] != node.title {
                        response.on_hover_text(&self.display_titles[index]).clicked()
                    } else {
                        response.clicked()
                    }
                })
                .inner
            {
                *selected = index;
            }
        }
        rects
    }

    fn show(&self, ui: &mut egui::Ui, locale: Locale, id: egui::Id) {
        let mut selected = ui
            .memory(|memory| memory.data.get_temp::<usize>(id))
            .filter(|index| *index < self.nodes.len())
            .unwrap_or(self.entry);
        egui::ScrollArea::both()
            .id_salt(id)
            .max_height(380.0)
            .show(ui, |ui| {
                self.canvas(ui, &mut selected);
            });
        ui.memory_mut(|memory| memory.data.insert_temp(id, selected));
        ui.strong(&self.display_titles[selected]);
        let mut seen = HashSet::new();
        if self.edges.iter().any(|edge| edge.from == selected) {
            ui.small(translations::text(locale, "Next process steps"));
        }
        for edge in self.edges.iter().filter(|edge| edge.from == selected) {
            if !seen.insert((edge.to, edge.condition.as_str())) {
                continue;
            }
            ui.horizontal_wrapped(|ui| {
                if !edge.condition.is_empty() {
                    ui.label(
                        translations::text(locale, "Condition: {value}")
                            .replace("{value}", &edge.condition),
                    );
                }
                if ui.button(&self.display_titles[edge.to]).clicked() {
                    ui.memory_mut(|memory| memory.data.insert_temp(id, edge.to));
                }
            });
        }
        seen.clear();
        if self
            .edges
            .iter()
            .any(|edge| edge.to == selected && edge.from != selected)
        {
            ui.small(translations::text(locale, "Incoming process steps"));
        }
        for edge in self
            .edges
            .iter()
            .filter(|edge| edge.to == selected && edge.from != selected)
        {
            if !seen.insert((edge.from, edge.condition.as_str())) {
                continue;
            }
            ui.horizontal_wrapped(|ui| {
                if ui.button(&self.display_titles[edge.from]).clicked() {
                    ui.memory_mut(|memory| memory.data.insert_temp(id, edge.from));
                }
                if !edge.condition.is_empty() {
                    ui.label(
                        translations::text(locale, "Condition: {value}")
                            .replace("{value}", &edge.condition),
                    );
                }
            });
        }
        if selected != self.entry
            && ui
                .button(translations::text(locale, "Go to process entry"))
                .clicked()
        {
            ui.memory_mut(|memory| memory.data.insert_temp(id, self.entry));
        }
    }
}

pub(super) fn show(ui: &mut egui::Ui, locale: Locale, flow: &Value, identity: &str) {
    let Some(diagram) = Diagram::parse(flow) else {
        return;
    };
    let id = ui
        .scope_id()
        .with(("knowledge_process_diagram", identity, flow.to_string()));
    ui.push_id(id, |ui| {
        egui::CollapsingHeader::new(translations::text(locale, "Interactive process diagram"))
            .default_open(false)
            .show(ui, |ui| diagram.show(ui, locale, id));
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn flow() -> Value {
        json!({
            "entry": "check",
            "steps": [
                {"id":"check", "title":"Check eligibility", "kind":"decision"},
                {"id":"accept", "title":"Accept request", "kind":"action"},
                {"id":"reject", "title":"Reject request", "kind":"terminal"},
                {"id":"other", "title":"Unconnected step", "kind":"action"}
            ],
            "transitions": [
                {"from":"check", "to":"accept", "condition":"eligible"},
                {"from":"check", "to":"reject", "condition":"ineligible"},
                {"from":"accept", "to":"check", "condition":"retry"}
            ]
        })
    }

    #[test]
    fn layout_handles_branches_cycles_and_disconnected_steps() {
        let diagram = Diagram::parse(&flow()).unwrap();
        assert_eq!(diagram.entry, 0);
        assert_eq!(diagram.positions[1].x, diagram.positions[2].x);
        assert_ne!(diagram.positions[1].y, diagram.positions[2].y);
        assert!(diagram.positions[3].x > diagram.positions[1].x);
        let mut invalid = flow();
        invalid["transitions"][0]["to"] = json!("missing");
        assert!(Diagram::parse(&invalid).is_none());
        invalid = flow();
        invalid["steps"][1]["id"] = json!("check");
        assert!(Diagram::parse(&invalid).is_none());
    }

    #[test]
    fn repeated_process_titles_keep_distinct_steps_and_shared_overview_labels() {
        let mut fixture = flow();
        fixture["steps"][1]["title"] = json!("Save result");
        fixture["steps"][2]["title"] = json!("Save result");
        // A genuine unique source title is never replaced by a generated label.
        fixture["steps"][3]["title"] = json!("Save result · accept");
        let diagram = Diagram::parse(&fixture).unwrap();
        assert_eq!(diagram.display_titles, vec![
            "Check eligibility", "Save result · accept · 2",
            "Save result · reject", "Save result · accept",
        ]);
        assert_eq!(diagram.nodes[1].title, "Save result");
        assert_eq!(diagram.nodes[2].title, "Save result");
        let record = json!({"payload":{"flow": fixture.clone()}});
        let (entry, transitions) = super::super::project_process_flow_overview(&record).unwrap();
        assert_eq!(entry, "Check eligibility");
        assert_eq!(transitions, vec![
            ("Check eligibility".to_owned(), "eligible".to_owned(), "Save result · accept · 2".to_owned()),
            ("Check eligibility".to_owned(), "ineligible".to_owned(), "Save result · reject".to_owned()),
            ("Save result · accept · 2".to_owned(), "retry".to_owned(), "Check eligibility".to_owned()),
        ]);
        fixture["steps"].as_array_mut().unwrap().reverse();
        fixture["entry"] = json!("accept");
        let reversed = Diagram::parse(&fixture).unwrap();
        assert_eq!(reversed.display_titles[reversed.entry], "Save result · accept · 2");
        assert_eq!(
            super::super::project_process_flow_overview(&json!({"payload":{"flow":fixture}}))
                .unwrap().0,
            "Save result · accept · 2",
        );

        let context = egui::Context::default();
        context.enable_accesskit();
        let mut selected = diagram.entry;
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO, egui::vec2(1200.0, 700.0),
                )),
                ..Default::default()
            },
            |ui| { diagram.canvas(ui, &mut selected); },
        );
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        for expected in &diagram.display_titles {
            assert!(tree.nodes.iter().any(|(_, node)| node.label() == Some(expected.as_str())),
                "Missing accessible step label: {expected}");
        }
    }

    #[test]
    fn clicking_a_node_selects_it_and_exposes_named_buttons() {
        let diagram = Diagram::parse(&flow()).unwrap();
        let context = egui::Context::default();
        context.enable_accesskit();
        let mut selected = diagram.entry;
        let target = std::cell::Cell::new(egui::Pos2::ZERO);
        let mut frame = |events| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    let rects = diagram.canvas(ui, &mut selected);
                    target.set(rects[1].center());
                },
            )
        };
        let initial = frame(vec![]);
        let labels: Vec<_> = initial
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label())
            .collect();
        assert!(labels.contains(&"Accept request"));
        let position = target.get();
        frame(vec![
            egui::Event::PointerMoved(position),
            egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed: true,
                modifiers: Default::default(),
            },
        ]);
        frame(vec![egui::Event::PointerButton {
            pos: position,
            button: egui::PointerButton::Primary,
            pressed: false,
            modifiers: Default::default(),
        }]);
        assert_eq!(selected, 1);
    }

    #[test]
    fn selected_step_keeps_incoming_and_outgoing_conditions_visible() {
        let diagram = Diagram::parse(&flow()).unwrap();
        let context = egui::Context::default();
        context.enable_accesskit();
        let id = egui::Id::unique("test_process_selection");
        let input = egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1200.0, 900.0),
            )),
            ..Default::default()
        };
        let output = crate::run_ui_frame(&context, input, |ui| {
            ui.memory_mut(|memory| memory.data.insert_temp(id, 1usize));
            diagram.show(ui, Locale::English, id);
        });
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(
            labels.iter().any(|label| label.contains("retry")),
            "{labels:?}"
        );
        assert!(
            labels.iter().any(|label| label.contains("eligible")),
            "{labels:?}"
        );
        context.memory(|memory| assert_eq!(memory.data.get_temp::<usize>(id), Some(1)));
    }
}
