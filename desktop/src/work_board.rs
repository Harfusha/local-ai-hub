//! Local task discovery over the exact board snapshot returned by the Hub.

use super::{board_density, egui, inspector, records, theme, Value};

const MAX_SHOWN_PER_COLUMN: usize = 500;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub(super) enum Filter {
    #[default]
    All,
    Open,
    Blocked,
    Completed,
}

impl Filter {
    fn label(self) -> &'static str {
        match self {
            Self::All => "All",
            Self::Open => "Open",
            Self::Blocked => "Blocked",
            Self::Completed => "Completed",
        }
    }

    fn explanation(self) -> &'static str {
        match self {
            Self::All => "Every loaded task, including cancelled and unreported states.",
            Self::Open => "Planned, ready, in progress, blocked and source-ready tasks.",
            Self::Blocked => "Tasks whose reported work status is blocked.",
            Self::Completed => "Tasks marked complete; verification is shown separately.",
        }
    }

    fn includes(self, state: State) -> bool {
        match self {
            Self::All => true,
            Self::Open => matches!(
                state,
                State::Planned
                    | State::Ready
                    | State::InProgress
                    | State::Blocked
                    | State::SourceReady
            ),
            Self::Blocked => state == State::Blocked,
            Self::Completed => state == State::Completed,
        }
    }
}

fn state_color(ui: &egui::Ui, state: State) -> egui::Color32 {
    match state {
        State::InProgress | State::Ready => theme::accent(ui),
        State::Blocked => ui.visuals().warn_fg_color,
        State::Completed => theme::status_color(ui, Some(true)),
        State::SourceReady => egui::Color32::from_rgb(167, 139, 250),
        State::Cancelled | State::Other | State::Planned => theme::muted(ui),
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
enum State {
    Planned,
    Ready,
    InProgress,
    Blocked,
    SourceReady,
    Completed,
    Cancelled,
    Other,
}

impl State {
    const ORDER: [Self; 8] = [
        Self::Planned,
        Self::Ready,
        Self::InProgress,
        Self::Blocked,
        Self::SourceReady,
        Self::Completed,
        Self::Cancelled,
        Self::Other,
    ];

    fn from_card(card: &Value, column: &str) -> Self {
        if !card.is_object() {
            return Self::Other;
        }
        // Explicit card state wins: the current server places cancelled tasks
        // in the planned column. Never turn that fallback into an open task.
        let state = match card.get("work_status") {
            Some(value) => value.as_str().unwrap_or(""),
            None => column,
        };
        match state.trim().to_ascii_lowercase().as_str() {
            "planned" => Self::Planned,
            "ready" => Self::Ready,
            "in_progress" => Self::InProgress,
            "blocked" => Self::Blocked,
            "source_ready" => Self::SourceReady,
            "done" | "completed" => Self::Completed,
            "cancelled" => Self::Cancelled,
            _ => Self::Other,
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Planned => "Planned",
            Self::Ready => "Ready",
            Self::InProgress => "In progress",
            Self::Blocked => "Blocked",
            Self::SourceReady => "Source ready",
            Self::Completed => "Completed",
            Self::Cancelled => "Cancelled",
            Self::Other => "Other / unreported",
        }
    }
}

struct Card<'a> {
    original: &'a Value,
    safe: Value,
    state: State,
    searchable: String,
}

impl<'a> Card<'a> {
    fn new(original: &'a Value, column: &str) -> Self {
        // Search only human task fields, after applying the same redaction as
        // record details. Revisions, raw deliveries and arbitrary metadata are
        // deliberately not a second searchable copy of the raw JSON.
        let fields = [
            "title",
            "task_id",
            "plan_title",
            "plan_id",
            "description",
            "next_action",
            "blocker",
            "accountable_role",
            "kind",
            "work_phase",
            "acceptance_criteria",
        ]
        .into_iter()
        .filter_map(|key| original.get(key).map(|value| (key.into(), value.clone())))
        .collect();
        let safe = inspector::sanitized_record(&Value::Object(fields));
        let state = State::from_card(original, column);
        let mut parts = vec![state.label().to_owned()];
        if let Some(fields) = safe.as_object() {
            for value in fields.values() {
                if let Some(text) = value.as_str() {
                    parts.push(text.to_owned());
                } else if let Some(items) = value.as_array() {
                    parts.extend(items.iter().filter_map(Value::as_str).map(str::to_owned));
                }
            }
        }
        Self {
            original,
            safe,
            state,
            searchable: parts.join("\n").to_lowercase(),
        }
    }

    fn text(&self, field: &str) -> Option<&str> {
        self.safe[field]
            .as_str()
            .map(str::trim)
            .filter(|text| !text.is_empty())
    }

    fn title(&self) -> &str {
        self.text("title")
            .or_else(|| self.text("task_id"))
            .unwrap_or("Untitled task")
    }

    fn tooltip(&self) -> String {
        let mut lines = vec![shorten(self.title(), 500)];
        for (label, field) in [
            ("Plan", "plan_title"),
            ("Task", "task_id"),
            ("Owner", "accountable_role"),
            ("Next step", "next_action"),
            ("Blocker", "blocker"),
            ("Description", "description"),
        ] {
            if let Some(text) = self.text(field) {
                lines.push(format!("{label}: {}", shorten(text, 500)));
            }
        }
        if self.original["description_truncated"] == true {
            lines.push("Description is a loaded preview; open the task for details.".into());
        }
        lines.join("\n")
    }
}

struct Board<'a> {
    cards: Vec<Card<'a>>,
}

struct Column {
    state: State,
    indices: Vec<usize>,
    loaded: usize,
}

struct Projection {
    columns: Vec<Column>,
    loaded: usize,
    matching: usize,
    shown: usize,
}

impl Projection {
    fn count_label(&self) -> String {
        format!("Showing {} of {} loaded tasks", self.shown, self.loaded)
    }
}

impl<'a> Board<'a> {
    fn new(snapshot: &'a Value) -> Option<Self> {
        let cards = records::board_columns(snapshot)?
            .into_iter()
            .flat_map(|(column, cards)| cards.iter().map(move |card| Card::new(card, column)))
            .collect();
        Some(Self { cards })
    }

    fn project(&self, filter: Filter, query: &str) -> Projection {
        let terms: Vec<String> = query.split_whitespace().map(str::to_lowercase).collect();
        let mut projection = Projection {
            columns: Vec::new(),
            loaded: self.cards.len(),
            matching: 0,
            shown: 0,
        };
        for state in State::ORDER {
            if !filter.includes(state) {
                continue;
            }
            let loaded = self.cards.iter().filter(|card| card.state == state).count();
            // Filter the full loaded snapshot before applying the display cap,
            // so a matching task beyond the first 500 remains discoverable.
            let indices: Vec<usize> = self
                .cards
                .iter()
                .enumerate()
                .filter(|(_, card)| {
                    card.state == state && terms.iter().all(|term| card.searchable.contains(term))
                })
                .map(|(index, _)| index)
                .collect();
            if !indices.is_empty() {
                projection.matching += indices.len();
                projection.shown += indices.len().min(MAX_SHOWN_PER_COLUMN);
                projection.columns.push(Column {
                    state,
                    indices,
                    loaded,
                });
            }
        }
        projection
    }
}

fn shorten(text: &str, limit: usize) -> String {
    let mut chars = text.chars();
    let mut result: String = chars.by_ref().take(limit).collect();
    if chars.next().is_some() {
        result.push('…');
    }
    result
}

pub(super) struct BoardResponse {
    pub(super) selected: Option<Value>,
    pub(super) query_changed: bool,
}

/// Returns the unmodified observed card; the caller owns selection, repository
/// scope, revision fences and detail-request dispatch.
pub(super) fn render(
    ui: &mut egui::Ui,
    snapshot: &Value,
    filter: &mut Filter,
    query: &mut String,
    compact: &mut bool,
    can_select: bool,
) -> Option<BoardResponse> {
    let board = Board::new(snapshot)?;
    let mut response = BoardResponse {
        selected: None,
        query_changed: false,
    };
    ui.push_id("work_board_filters", |ui| {
        ui.horizontal_wrapped(|ui| {
            for choice in [
                Filter::All,
                Filter::Open,
                Filter::Blocked,
                Filter::Completed,
            ] {
                ui.selectable_value(filter, choice, choice.label())
                    .on_hover_text(choice.explanation());
            }
            ui.checkbox(compact, "Compact cards");
            if (*filter != Filter::All || !query.trim().is_empty())
                && ui.small_button("Clear filters").clicked()
            {
                *filter = Filter::All;
                response.query_changed = !query.is_empty();
                query.clear();
            }
        });
    });
    let projection = board.project(*filter, query);
    ui.horizontal_wrapped(|ui| {
        ui.small(projection.count_label()).on_hover_text(
            "Counts cover tasks already loaded for the selected plans. Search includes task and plan names, descriptions, blockers and next steps.",
        );
        if let Some((_, declared, verified)) = records::progress(snapshot) {
            ui.small(format!("{declared} marked complete · {verified} verified"))
                .on_hover_text("Completion counts cover the loaded board before local filtering. A completed plan status is separate from reported verification.");
        }
    });
    if projection.shown < projection.matching {
        ui.small(format!(
            "{} tasks match; showing at most {MAX_SHOWN_PER_COLUMN} per column. Narrow the search to find another task.",
            projection.matching,
        ));
    }
    // A distribution of observed states, not a claim of verified completion.
    if projection.loaded > 0 {
        let (rect, response) =
            ui.allocate_exact_size(egui::vec2(ui.available_width(), 5.0), egui::Sense::hover());
        let mut x = rect.left();
        for state in State::ORDER {
            let count = board
                .cards
                .iter()
                .filter(|card| card.state == state)
                .count();
            if count == 0 {
                continue;
            }
            let width = rect.width() * count as f32 / projection.loaded as f32;
            ui.painter().rect_filled(
                egui::Rect::from_min_size(
                    egui::pos2(x, rect.top()),
                    egui::vec2(width, rect.height()),
                ),
                2,
                state_color(ui, state),
            );
            x += width;
        }
        response.on_hover_text("Distribution of reported states across all loaded tasks. Verification is shown separately on each completed task.");
        ui.add_space(10.0);
    }
    if projection.matching == 0 {
        ui.add_space(12.0);
        if projection.loaded == 0 {
            theme::empty_state(
                ui,
                "No tasks loaded in this board.",
                "Create a task or adjust the plan filters above.",
            );
        } else {
            theme::empty_state(
                ui,
                "No tasks match these filters.",
                "Try another task or plan name, or clear these filters.",
            );
            ui.push_id("work_board_empty", |ui| {
                if ui.button("Clear filters").clicked() {
                    *filter = Filter::All;
                    response.query_changed = !query.is_empty();
                    query.clear();
                }
            });
        }
        return Some(response);
    }
    let (base_width, minimum_title_chars, item_spacing) = board_density(*compact);
    let visible_columns = projection.columns.len().clamp(1, 3) as f32;
    let gaps = (visible_columns - 1.0) * ui.spacing().item_spacing.x;
    let column_width =
        ((ui.available_width() - gaps) / visible_columns - 22.0).max(base_width + 16.0);
    let title_chars = ((column_width / 6.0) as usize * if *compact { 1 } else { 2 })
        .clamp(minimum_title_chars, 220);
    egui::ScrollArea::both().id_salt("kanban").show(ui, |ui| {
        ui.horizontal_top(|ui| {
            for column in projection.columns {
                ui.push_id(column.state, |ui| {
                    egui::Frame::new()
                        .fill(ui.visuals().faint_bg_color)
                        .corner_radius(12)
                        .inner_margin(10)
                        .show(ui, |ui| {
                            ui.vertical(|ui| {
                                ui.set_width(column_width);
                                ui.set_min_height(220.0);
                                ui.spacing_mut().item_spacing.y = item_spacing.max(8.0);
                                let shown = column.indices.len().min(MAX_SHOWN_PER_COLUMN);
                                ui.horizontal(|ui| {
                                    theme::badge(
                                        ui,
                                        column.state.label(),
                                        state_color(ui, column.state),
                                    );
                                    ui.with_layout(
                                        egui::Layout::right_to_left(egui::Align::Center),
                                        |ui| {
                                            ui.small(format!("{shown}/{}", column.loaded))
                                                .on_hover_text("Shown / loaded in this state");
                                        },
                                    );
                                });
                                ui.add_space(4.0);
                                for index in column.indices.into_iter().take(MAX_SHOWN_PER_COLUMN) {
                                    let card = &board.cards[index];
                                    ui.push_id(index, |ui| {
                                        theme::card(ui).inner_margin(12).show(ui, |ui| {
                                            ui.set_width((column_width - 24.0).max(100.0));
                                            if ui
                                                .add_enabled_ui(
                                                    can_select && card.original.is_object(),
                                                    |ui| {
                                                        ui.add_sized(
                                                            [
                                                                ui.available_width(),
                                                                if *compact { 32.0 } else { 44.0 },
                                                            ],
                                                            egui::Button::new(
                                                                egui::RichText::new(shorten(
                                                                    card.title(),
                                                                    title_chars,
                                                                ))
                                                                .size(14.0)
                                                                .strong(),
                                                            )
                                                            .frame(false)
                                                            .wrap(),
                                                        )
                                                    },
                                                )
                                                .inner
                                                .on_hover_text(card.tooltip())
                                                .clicked()
                                            {
                                                response.selected = Some(card.original.clone());
                                            }
                                            if let Some(plan) = card
                                                .text("plan_title")
                                                .or_else(|| card.text("plan_id"))
                                            {
                                                ui.add(
                                                    egui::Label::new(
                                                        egui::RichText::new(plan).small().weak(),
                                                    )
                                                    .truncate(),
                                                )
                                                .on_hover_text(plan);
                                            }
                                            if card.state == State::Completed {
                                                let verification =
                                                    card.original["verified"].as_bool();
                                                theme::badge(
                                                    ui,
                                                    match verification {
                                                        Some(true) => "Verified complete",
                                                        Some(false) => {
                                                            "Marked complete · unverified"
                                                        }
                                                        None => "Verification not reported",
                                                    },
                                                    theme::status_color(ui, verification),
                                                );
                                            } else {
                                                let (label, field) = if card.state == State::Blocked
                                                {
                                                    ("Blocker", "blocker")
                                                } else {
                                                    ("Next", "next_action")
                                                };
                                                if let Some(text) = card.text(field) {
                                                    let label = egui::Label::new(
                                                        egui::RichText::new(format!(
                                                            "{label}: {}",
                                                            if *compact {
                                                                text.to_owned()
                                                            } else {
                                                                shorten(text, 180)
                                                            }
                                                        ))
                                                        .small(),
                                                    );
                                                    ui.add(if *compact {
                                                        label.truncate()
                                                    } else {
                                                        label.wrap()
                                                    })
                                                    .on_hover_text(text);
                                                }
                                            }
                                            if !*compact {
                                                if let Some(owner) = card.text("accountable_role") {
                                                    ui.add_space(4.0);
                                                    ui.small(format!("Owner · {owner}"));
                                                }
                                            }
                                        });
                                    });
                                }
                            })
                        });
                });
            }
        });
    });
    Some(response)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn populated_columns_use_the_workspace_and_compact_cards_keep_next_steps() {
        let snapshot = json!({"columns":{
            "planned":[{"title":"Planned task","next_action":"Start the review"}],
            "in_progress":[{"title":"Active task","next_action":"Check the result"}],
            "blocked":[{"title":"Blocked task","blocker":"Needs evidence"}]
        }});
        for mut compact in [true, false] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut filter = Filter::All;
            let mut query = String::new();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1100.0, 700.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    ui.set_width(1000.0);
                    render(ui, &snapshot, &mut filter, &mut query, &mut compact, true);
                },
            );
            let update = output.platform_output.accesskit_update.unwrap();
            for title in ["Planned task", "Active task", "Blocked task"] {
                let bounds = update
                    .nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(title)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap();
                assert!(
                    bounds.x1 - bounds.x0 > 230.0,
                    "Column should use its available share: {bounds:?}"
                );
                assert!(bounds.x1 <= 1008.0, "Three columns should fit: {bounds:?}");
            }
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&"Next: Start the review"));
            assert!(labels.contains(&"Blocker: Needs evidence"));
        }
    }

    #[test]
    fn state_filters_use_reported_work_status_without_inventing_verification() {
        let snapshot = json!({"columns": {
            "planned": [
                {"title":"Open", "work_status":"planned"},
                {"title":"Cancelled", "work_status":"cancelled"},
                {"title":"Future state", "work_status":"future_state"},
                {"title":"Legacy grouped card"}
            ],
            "blocked": [{"title":"Waiting", "work_status":"blocked"}],
            "done": [{"work_status":"completed", "verified":false}, {"work_status":"done", "verified":true}]
        }});
        let board = Board::new(&snapshot).unwrap();
        assert_eq!(board.project(Filter::All, "").matching, 7);
        assert_eq!(board.project(Filter::Open, "").matching, 3);
        assert_eq!(board.project(Filter::Blocked, "").matching, 1);
        assert_eq!(board.project(Filter::Completed, "").matching, 2);
        assert_eq!(board.project(Filter::Open, "Cancelled").matching, 0);
        assert_eq!(
            board.project(Filter::All, "Future state").columns[0].state,
            State::Other
        );
        assert_eq!(
            board.project(Filter::All, "Cancelled").columns[0].state,
            State::Cancelled
        );
    }

    #[test]
    fn human_search_matches_words_across_safe_fields_and_ignores_raw_metadata() {
        let snapshot = json!({"columns":{"blocked":[{
            "title":"PŘÍPRAVA release", "plan_title":"Desktop rollout", "task_id":"task-12",
            "next_action":"Ask reviewer", "blocker":"Waiting for signoff",
            "accountable_role":"maintainer", "acceptance_criteria":["Keyboard navigation works"],
            "description":"password=hidden-fixture-secret", "plan_file_revision":"private-revision-marker",
            "arbitrary_metadata":"hidden-metadata-marker"
        }]}});
        let board = Board::new(&snapshot).unwrap();
        for query in [
            "příprava DESKTOP",
            "signoff reviewer",
            "maintainer task-12",
            "keyboard navigation",
        ] {
            assert_eq!(board.project(Filter::All, query).matching, 1, "{query}");
        }
        for query in [
            "hidden-fixture-secret",
            "private-revision-marker",
            "hidden-metadata-marker",
            "plan_file_revision",
        ] {
            assert_eq!(board.project(Filter::All, query).matching, 0, "{query}");
        }
    }

    #[test]
    fn search_precedes_display_limit_and_counts_only_loaded_cards() {
        let cards: Vec<Value> = (0..601)
            .map(|index| json!({"title":format!("Task {index}"),"work_status":"planned"}))
            .collect();
        let snapshot =
            json!({"columns":{"planned":cards},"total_items":999999,"counts":{"planned":999999}});
        let board = Board::new(&snapshot).unwrap();
        let all = board.project(Filter::All, "");
        assert_eq!((all.loaded, all.matching, all.shown), (601, 601, 500));
        assert_eq!(all.count_label(), "Showing 500 of 601 loaded tasks");
        let found = board.project(Filter::Open, "task 600");
        assert_eq!((found.loaded, found.matching, found.shown), (601, 1, 1));
        assert_eq!(board.cards[found.columns[0].indices[0]].title(), "Task 600");
        assert_eq!(board.project(Filter::Blocked, "").matching, 0);
    }

    #[test]
    fn malformed_board_is_not_an_empty_success() {
        assert!(Board::new(&json!({"success":false,"error":"unavailable"})).is_none());
        assert!(Board::new(&json!({"columns":{"planned":null}})).is_none());
        let empty = json!({"columns":{"planned":[]}});
        assert_eq!(
            Board::new(&empty).unwrap().project(Filter::All, "").loaded,
            0
        );
    }

    #[test]
    fn empty_result_clear_action_restores_the_loaded_board() {
        let snapshot = json!({"columns":{"planned":[{"title":"Available task"}]}});
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut filter = Filter::Blocked;
        let mut query = "no matching words".to_owned();
        let mut compact = true;
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            render(ui, &snapshot, &mut filter, &mut query, &mut compact, false);
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| node.value() == Some("No tasks match these filters.")));
        let bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Clear filters"))
                .then(|| node.bounds().unwrap())
            })
            .unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let input = egui::RawInput {
            events: vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
            ..Default::default()
        };
        let mut cleared = false;
        let output = crate::run_ui_frame(&ctx, input, |ui| {
            let response =
                render(ui, &snapshot, &mut filter, &mut query, &mut compact, false).unwrap();
            cleared = response.query_changed;
            assert!(response.selected.is_none());
        });
        assert!(cleared);
        assert!(query.is_empty());
        assert_eq!(filter, Filter::All);
        assert!(output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .any(|(_, node)| node.value() == Some("Showing 1 of 1 loaded tasks")));
    }

    #[test]
    fn selection_preserves_observed_identity_and_confirmation_disable() {
        let original = json!({"title":"Open this task", "work_status":"blocked", "plan_id":"plan-a", "task_id":"task-b", "plan_file_revision":"observed-revision", "blocker":"Review needed"});
        let snapshot = json!({"columns":{"blocked":[original.clone()]}});
        for enabled in [true, false] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut filter = Filter::All;
            let mut query = String::new();
            let mut compact = true;
            let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                render(
                    ui,
                    &snapshot,
                    &mut filter,
                    &mut query,
                    &mut compact,
                    enabled,
                );
            });
            let tree = output.platform_output.accesskit_update.unwrap();
            let bounds = tree
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button
                        && node.label() == Some("Open this task"))
                    .then(|| node.bounds().unwrap())
                })
                .unwrap();
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let mut selected = None;
            let input = egui::RawInput {
                events: vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed: true,
                        modifiers: egui::Modifiers::NONE,
                    },
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
                ..Default::default()
            };
            let _ = crate::run_ui_frame(&ctx, input, |ui| {
                selected = render(
                    ui,
                    &snapshot,
                    &mut filter,
                    &mut query,
                    &mut compact,
                    enabled,
                )
                .unwrap()
                .selected;
            });
            assert_eq!(selected, enabled.then(|| original.clone()));
        }
    }
}
