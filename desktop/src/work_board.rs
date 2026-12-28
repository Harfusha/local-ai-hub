//! Local task discovery over the exact board snapshot returned by the Hub.

use super::{board_density, egui, inspector, records, theme, Value};
use crate::settings::Locale;
#[path = "i18n/work_board.rs"]
mod translations;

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
        State::InProgress => theme::series_color(ui, 2),
        State::Ready => theme::accent(ui),
        State::Blocked => ui.visuals().warn_fg_color,
        State::Completed => theme::status_color(ui, Some(true)),
        State::SourceReady => theme::accent(ui),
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

    fn empty_message(self) -> (&'static str, &'static str) {
        match self {
            Self::Planned => (
                "Nothing queued",
                "Tasks planned for later will appear here.",
            ),
            Self::Ready => ("Nothing waiting to start", "Ready tasks will appear here."),
            Self::InProgress => (
                "No work in progress",
                "Tasks appear here when their reported state changes.",
            ),
            Self::Blocked => (
                "No blockers reported",
                "Tasks needing help will stand out here.",
            ),
            Self::SourceReady => (
                "Nothing awaiting verification",
                "Source-ready tasks will appear here.",
            ),
            Self::Completed => (
                "No completed tasks yet",
                "Finished work appears here, with verification shown separately.",
            ),
            Self::Cancelled => (
                "No cancelled tasks",
                "Cancelled work remains available for reference.",
            ),
            Self::Other => (
                "No unreported states",
                "Tasks with an unrecognized state will appear here.",
            ),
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

    fn tooltip(&self, locale: Locale) -> String {
        let title = if self.title() == "Untitled task" {
            translations::text(locale, "Untitled task")
        } else {
            self.title()
        };
        let mut lines = vec![shorten(title, 500)];
        for (label, field) in [
            ("Plan", "plan_title"),
            ("Task", "task_id"),
            ("Owner", "accountable_role"),
            ("Next step", "next_action"),
            ("Blocker", "blocker"),
            ("Description", "description"),
        ] {
            if let Some(text) = self.text(field) {
                lines.push(format!(
                    "{}: {}",
                    translations::text(locale, label),
                    shorten(text, 500)
                ));
            }
        }
        if self.original["description_truncated"] == true {
            lines.push(
                translations::text(
                    locale,
                    "Description is a loaded preview; open the task for details.",
                )
                .into(),
            );
        }
        lines.join("\n")
    }
}

struct Board<'a> {
    cards: Vec<Card<'a>>,
}

#[derive(Clone)]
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
    fn count_label(&self, locale: Locale) -> String {
        translations::text(locale, "Showing {} of {} loaded tasks")
            .replacen("{}", &self.shown.to_string(), 1)
            .replacen("{}", &self.loaded.to_string(), 1)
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

#[derive(Clone, Default)]
struct LaneViewport {
    first: usize,
    filter: Filter,
    query: String,
    states: Vec<State>,
}

fn visible_lane_count(width: f32, total: usize) -> usize {
    // Reserve 244 points per lane plus its gap. The compact 837-point
    // workspace can show all three common lanes, including blockers.
    (((width + 16.0) / 260.0).floor() as usize)
        .clamp(1, 3)
        .min(total.max(1))
}

fn aligned_lane_start(first: usize, total: usize, visible: usize) -> usize {
    let visible = visible.max(1);
    let last = total.saturating_sub(1) / visible * visible;
    ((first / visible) * visible).min(last)
}

fn board_lanes(projection: &Projection) -> Vec<Column> {
    projection.columns.clone()
}

fn bounded_card_text(
    ui: &mut egui::Ui,
    text: &str,
    size: f32,
    rows: usize,
    color: egui::Color32,
    heading: bool,
) {
    let mut font = if heading {
        egui::TextStyle::Heading
    } else {
        egui::TextStyle::Body
    }
    .resolve(ui.style());
    font.size = size;
    let mut job = egui::text::LayoutJob::simple(text.to_owned(), font, color, ui.available_width());
    job.wrap.max_rows = rows;
    // Columns justify their children. Lay out the text first so long
    // titles and reasons keep natural word spacing inside a full-width card.
    let galley = ui.fonts_mut(|fonts| fonts.layout_job(job));
    ui.add(egui::Label::new(galley).selectable(false))
        .on_hover_text(text);
}

fn render_card(
    ui: &mut egui::Ui,
    card: &Card<'_>,
    locale: Locale,
    compact: bool,
    can_select: bool,
    short: bool,
) -> egui::Response {
    ui.add_enabled_ui(can_select && card.original.is_object(), |ui| {
        let background = ui.painter().add(egui::Shape::Noop);
        let card_frame = egui::Frame::new()
            .inner_margin(if short || compact { 10 } else { 14 })
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.spacing_mut().item_spacing.y = if short || compact { 5.0 } else { 8.0 };
                let title = if card.title() == "Untitled task" {
                    translations::text(locale, "Untitled task")
                } else {
                    card.title()
                };
                bounded_card_text(ui, title, 15.0, 2, ui.visuals().text_color(), true);
                if let Some(plan) = card.text("plan_title").or_else(|| card.text("plan_id")) {
                    bounded_card_text(ui, plan, 11.5, 1, theme::muted(ui), false);
                }
                if card.state == State::Completed {
                    let verification = card.original["verified"].as_bool();
                    let label = match verification {
                        Some(true) => translations::text(locale, "Verified complete"),
                        Some(false) => translations::text(locale, "Marked complete · unverified"),
                        None => translations::text(locale, "Verification not reported"),
                    };
                    bounded_card_text(
                        ui,
                        label,
                        12.0,
                        2,
                        theme::status_color(ui, verification),
                        false,
                    );
                } else {
                    let (label, field, missing) = if card.state == State::Blocked {
                        (
                            translations::text(locale, "Blocker"),
                            "blocker",
                            translations::text(locale, "No blocker detail recorded"),
                        )
                    } else {
                        (
                            translations::text(locale, "Next"),
                            "next_action",
                            translations::text(locale, "No next step recorded"),
                        )
                    };
                    let text = card
                        .text(field)
                        .map(|text| format!("{label}: {text}"))
                        .unwrap_or_else(|| missing.to_owned());
                    let color = if card.state == State::Blocked {
                        ui.visuals().warn_fg_color
                    } else {
                        theme::muted(ui)
                    };
                    let rows = match (card.state, compact) {
                        (State::Blocked, false) => 5,
                        (State::Blocked, true) if !short => 3,
                        (_, true) => 2,
                        _ => 3,
                    };
                    bounded_card_text(ui, &text, 12.5, rows, color, false);
                }
                if let Some(owner) = card.text("accountable_role").filter(|_| !compact) {
                    bounded_card_text(
                        ui,
                        &format!("{} · {owner}", translations::text(locale, "Owner")),
                        11.5,
                        1,
                        theme::muted(ui),
                        false,
                    );
                }
            });
        let response = ui.interact(
            card_frame.response.rect,
            ui.make_persistent_id("open_task"),
            egui::Sense::click(),
        );
        response.widget_info(|| {
            egui::WidgetInfo::selected(egui::Role::Button, ui.is_enabled(), false, card.title())
        });
        let active = response.hovered() || response.has_focus();
        let (surface, border) = theme::card_colors(ui);
        let fill = if active {
            ui.visuals().widgets.hovered.bg_fill
        } else if card.state == State::Blocked {
            if ui.visuals().dark_mode { egui::Color32::from_rgb(70, 53, 38) }
            else { egui::Color32::from_rgb(255, 242, 213) }
        } else {
            surface
        };
        ui.painter().set(
            background,
            egui::Shape::rect_filled(response.rect, 10, fill),
        );
        ui.painter().rect_stroke(
            response.rect,
            10,
            egui::Stroke::new(
                1.0,
                if active {
                    theme::accent(ui)
                } else {
                    border
                },
            ),
            egui::StrokeKind::Inside,
        );
        let rect = response.rect;
        ui.painter().line_segment(
            [egui::pos2(rect.left() + 2.0, rect.top() + 10.0),
             egui::pos2(rect.left() + 2.0, rect.bottom() - 10.0)],
            egui::Stroke::new(3.0, state_color(ui, card.state)),
        );
        response
            .on_hover_cursor(egui::CursorIcon::PointingHand)
            .on_hover_text(card.tooltip(locale))
    })
    .inner
}

fn render_lane(
    ui: &mut egui::Ui,
    column: &Column,
    board: &Board<'_>,
    locale: Locale,
    compact: bool,
    can_select: bool,
    short: bool,
) -> Option<Value> {
    let mut selected = None;
    ui.spacing_mut().item_spacing.y = if short {
        5.0
    } else {
        board_density(compact).2 + 8.0
    };
    let lane_color = state_color(ui, column.state);
    let lane_fill = egui::Color32::from_rgba_unmultiplied(
        lane_color.r(), lane_color.g(), lane_color.b(),
        if ui.visuals().dark_mode { 30 } else { 22 },
    );
    egui::Frame::new()
        .fill(lane_fill)
        .stroke(egui::Stroke::new(1.0, egui::Color32::from_rgba_unmultiplied(
            lane_color.r(), lane_color.g(), lane_color.b(), 80,
        )))
        .corner_radius(8)
        .inner_margin(egui::Margin::symmetric(10, if short { 4 } else { 8 }))
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal(|ui| {
                let (dot, _) = ui.allocate_exact_size(egui::vec2(8.0, 8.0), egui::Sense::hover());
                ui.painter()
                    .circle_filled(dot.center(), 3.5, state_color(ui, column.state));
                ui.label(theme::title(
                    translations::text(locale, column.state.label()),
                    14.0,
                ));
                let shown = column.indices.len().min(MAX_SHOWN_PER_COLUMN);
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(
                        egui::RichText::new(if shown == column.loaded {
                            shown.to_string()
                        } else {
                            format!("{shown}/{}", column.loaded)
                        })
                        .size(12.0)
                        .color(theme::muted(ui)),
                    )
                    .on_hover_text(translations::text(locale, "Shown / loaded in this state"));
                });
            });
    });
    if column.indices.is_empty() {
        ui.add_space(20.0);
        let (title, detail) = column.state.empty_message();
        ui.label(theme::title(translations::text(locale, title), 13.0).color(theme::muted(ui)));
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(locale, detail))
                    .size(12.0)
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        ui.add_space(40.0);
    }
    for index in column.indices.iter().take(MAX_SHOWN_PER_COLUMN) {
        let card = &board.cards[*index];
        if ui
            .push_id(index, |ui| {
                render_card(ui, card, locale, compact, can_select, short)
            })
            .inner
            .clicked()
        {
            selected = Some(card.original.clone());
        }
    }
    selected
}

fn show_selected_plan_progress(snapshot: &Value, total: usize) -> bool {
    total > 0
        && matches!(
            snapshot["plan_filter"].as_str(),
            Some(plan_id) if !plan_id.trim().is_empty()
        )
}

fn render_counts(
    ui: &mut egui::Ui,
    snapshot: &Value,
    projection: &Projection,
    locale: Locale,
    short: bool,
) {
    let label = if short {
        format!(
            "{}/{} {}",
            projection.shown,
            projection.loaded,
            translations::text(locale, "loaded")
        )
    } else {
        projection.count_label(locale)
    };
    ui.label(egui::RichText::new(label).size(12.0).strong()).on_hover_text(
        translations::text(locale, "{}. Counts cover tasks already loaded for the selected plans. Search includes task and plan names, descriptions, blockers and next steps.")
            .replacen("{}", &projection.count_label(locale), 1),
    );
    if let Some((total, declared, verified)) = records::progress(snapshot) {
        if show_selected_plan_progress(snapshot, total) {
            theme::meter(ui, verified as f32 / total as f32,
                Some(&format!("{} {verified}/{total}", translations::text(locale, "Verified"))),
                if short { 112.0 } else { 150.0 }, theme::accent(ui))
            .on_hover_text(
                translations::text(locale, "{declared} marked complete. {} awaiting verification. Counts cover loaded tasks.")
                    .replace("{declared}", &declared.to_string())
                    .replacen("{}", &declared.saturating_sub(verified).to_string(), 1),
            );
        } else {
            let completion = if short {
                translations::text(locale, "{declared} complete · {verified} verified")
                    .replace("{declared}", &declared.to_string())
                    .replace("{verified}", &verified.to_string())
            } else {
                translations::text(locale, "{declared} marked complete · {verified} verified")
                    .replace("{declared}", &declared.to_string())
                    .replace("{verified}", &verified.to_string())
            };
            let response = if short {
                ui.small(completion)
            } else {
                let color = if verified < declared { ui.visuals().warn_fg_color } else { theme::muted(ui) };
                theme::badge(ui, &completion, color)
            };
            response.on_hover_text(translations::text(locale, "Completion counts cover the loaded board before local filtering. A completed plan status is separate from reported verification."));
        }
    }
}

fn pager_button(ui: &mut egui::Ui, previous: bool, short: bool, locale: Locale) -> egui::Response {
    let label = if previous {
        translations::text(locale, "Previous columns")
    } else {
        translations::text(locale, "Next columns")
    };
    if !short {
        return theme::quiet_button(ui, label);
    }
    let response = ui.add(
        egui::Button::new(if previous { "‹" } else { "›" })
            .frame(false)
            .min_size(egui::vec2(26.0, 26.0)),
    );
    response.widget_info(|| {
        egui::WidgetInfo::selected(egui::Role::Button, ui.is_enabled(), false, label)
    });
    response.on_hover_text(label)
}

/// Returns the unmodified observed card; the caller owns selection, repository
/// scope, revision fences and detail-request dispatch.
pub(super) fn render(
    ui: &mut egui::Ui,
    snapshot: &Value,
    locale: Locale,
    filter: &mut Filter,
    query: &mut String,
    compact: &mut bool,
    can_select: bool,
) -> Option<BoardResponse> {
    ui.scope(|ui| render_contents(ui, snapshot, locale, filter, query, compact, can_select))
        .inner
}

fn render_contents(
    ui: &mut egui::Ui,
    snapshot: &Value,
    locale: Locale,
    filter: &mut Filter,
    query: &mut String,
    compact: &mut bool,
    can_select: bool,
) -> Option<BoardResponse> {
    let short = ui
        .ctx()
        .input(|input| input.content_rect().height() < 650.0);
    if short {
        ui.spacing_mut().item_spacing = egui::vec2(8.0, 4.0);
        ui.spacing_mut().button_padding.y = 3.0;
        ui.spacing_mut().interact_size.y = 26.0;
    }
    let board = Board::new(snapshot)?;
    let mut response = BoardResponse {
        selected: None,
        query_changed: false,
    };
    theme::card(ui).inner_margin(if short { 6 } else { 10 }).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.push_id("work_board_filters", |ui| {
            ui.horizontal_wrapped(|ui| {
                for choice in [
                    Filter::All,
                    Filter::Open,
                    Filter::Blocked,
                    Filter::Completed,
                ] {
                    if theme::tab(
                        ui,
                        translations::text(locale, choice.label()),
                        *filter == choice,
                    )
                    .on_hover_text(translations::text(locale, choice.explanation()))
                    .clicked()
                    {
                        *filter = choice;
                    }
                }
                ui.checkbox(compact, translations::text(locale, "Compact cards"));
                if (*filter != Filter::All || !query.trim().is_empty())
                    && ui
                        .small_button(translations::text(locale, "Clear filters"))
                        .clicked()
                {
                    *filter = Filter::All;
                    response.query_changed = !query.is_empty();
                    query.clear();
                }
            });
        });
    });
    let projection = board.project(*filter, query);
    let counts_rendered = projection.loaded > 0 && (!short || projection.matching == 0);
    if counts_rendered {
        ui.horizontal_wrapped(|ui| render_counts(ui, snapshot, &projection, locale, short));
    }
    if !short && projection.columns.len() > 1 {
        let parts = projection.columns.iter().map(|column| (
            translations::text(locale, column.state.label()),
            column.indices.len() as u64,
            state_color(ui, column.state),
        )).collect::<Vec<_>>();
        theme::distribution_track(ui, &parts);
    }
    if projection.shown < projection.matching {
        ui.small(format!(
            "{} {} {} {}",
            projection.matching,
            translations::text(locale, "tasks match; showing at most"),
            MAX_SHOWN_PER_COLUMN,
            translations::text(
                locale,
                "per column. Narrow the search to find another task."
            ),
        ));
    }
    if projection.matching == 0 {
        ui.add_space(8.0);
        if projection.loaded == 0 {
            theme::empty_state(
                ui,
                translations::text(locale, "No tasks loaded in this board."),
                translations::text(locale, "Use Manage plans above to create a plan or add its first task."),
            );
        } else {
            theme::empty_state(
                ui,
                translations::text(locale, "No tasks match these filters."),
                translations::text(
                    locale,
                    "Change the task status or search, or clear these filters.",
                ),
            );
            return Some(response);
        }
    }
    let lanes = board_lanes(&projection);
    if lanes.is_empty() {
        return Some(response);
    }
    let visible = visible_lane_count((ui.available_width() - 16.0).max(1.0), lanes.len());
    let viewport_id = ui.make_persistent_id("work_board_lane_viewport");
    let mut viewport = ui
        .data_mut(|data| data.get_temp::<LaneViewport>(viewport_id))
        .unwrap_or_default();
    let states: Vec<_> = lanes.iter().map(|column| column.state).collect();
    if viewport.filter != *filter || viewport.query != *query || viewport.states != states {
        viewport = LaneViewport {
            first: 0,
            filter: *filter,
            query: query.clone(),
            states,
        };
    }
    let last = lanes.len().saturating_sub(1) / visible * visible;
    // Keep the first visible lane as the anchor when the window changes size,
    // then snap to the corresponding group for the new page width.
    viewport.first = aligned_lane_start(viewport.first, lanes.len(), visible);
    if visible == 1 && lanes.len() > 1 {
        ui.horizontal_wrapped(|ui| {
            if !counts_rendered {
                render_counts(ui, snapshot, &projection, locale, short);
            }
            for (index, column) in lanes.iter().enumerate() {
                let label = format!(
                    "{} ({})",
                    translations::text(locale, column.state.label()),
                    column.indices.len()
                );
                if theme::tab(ui, &label, index == viewport.first).clicked() {
                    viewport.first = index;
                }
            }
        });
        ui.add_space(if short { 2.0 } else { 6.0 });
    } else if lanes.len() > visible || !counts_rendered {
        ui.horizontal_wrapped(|ui| {
            if !counts_rendered {
                render_counts(ui, snapshot, &projection, locale, short);
            }
            if lanes.len() <= visible {
                return;
            }
            // Keep the chart legend and paging controls in one toolbar.
            // Jumping to a state always selects the group containing it.
            if !short {
                for (index, column) in lanes.iter().enumerate() {
                    let label = format!("{} · {}", translations::text(locale, column.state.label()),
                        column.indices.len());
                    let in_view = (viewport.first..viewport.first + visible).contains(&index);
                    let text = egui::RichText::new(label).size(12.0).color(state_color(ui, column.state));
                    if ui.add(egui::Button::new(text).selected(in_view)).clicked() {
                        viewport.first = aligned_lane_start(index, lanes.len(), visible);
                    }
                }
            }
            // Nested enabled scopes cannot wrap their own buttons as a unit.
            // Move the entire pager to the next line before it expands the
            // parent UI and changes the width of the lanes below.
            if ui.available_rect_before_wrap().width() < if short { 190.0 } else { 420.0 } {
                ui.end_row();
            }
            let columns_label = translations::text(locale, "Columns {}–{} of {}")
                .replacen("{}", &(viewport.first + 1).to_string(), 1)
                .replacen(
                    "{}",
                    &(viewport.first + visible).min(lanes.len()).to_string(),
                    1,
                )
                .replacen("{}", &lanes.len().to_string(), 1);
            ui.label(
                egui::RichText::new(columns_label)
                    .size(12.0)
                    .color(theme::muted(ui)),
            );
            if ui
                .add_enabled_ui(viewport.first > 0, |ui| {
                    pager_button(ui, true, short, locale)
                })
                .inner
                .clicked()
            {
                viewport.first = viewport.first.saturating_sub(visible);
            }
            if ui
                .add_enabled_ui(viewport.first < last, |ui| {
                    pager_button(ui, false, short, locale)
                })
                .inner
                .clicked()
            {
                viewport.first = (viewport.first + visible).min(last);
            }
        });
        ui.add_space(if short { 2.0 } else { 6.0 });
    }
    ui.data_mut(|data| data.insert_temp(viewport_id, viewport.clone()));
    ui.spacing_mut().item_spacing.x = 16.0;
    ui.columns(visible, |columns| {
        for (ui, column) in columns.iter_mut().zip(lanes.iter().skip(viewport.first)) {
            ui.push_id(column.state, |ui| {
                if let Some(selected) =
                    render_lane(ui, column, &board, locale, *compact, can_select, short)
                {
                    response.selected = Some(selected);
                }
            });
        }
    });
    Some(response)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn lane_pages_end_at_aligned_partial_page_and_resize_keeps_the_anchor_group() {
        let total = 5;
        let visible = 2;
        let mut first = aligned_lane_start(0, total, visible);
        let mut pages = vec![first];
        let last = (total - 1) / visible * visible;
        while first < last {
            first = (first + visible).min(last);
            pages.push(first);
        }
        assert_eq!(pages, [0, 2, 4]);

        let mut reverse = vec![first];
        while first > 0 {
            first = first.saturating_sub(visible);
            reverse.push(first);
        }
        assert_eq!(reverse, [4, 2, 0]);
        assert_eq!(aligned_lane_start(4, total, 3), 3);
        assert_eq!(aligned_lane_start(2, total, 3), 0);
    }

    #[test]
    fn compact_full_window_shows_the_first_task_next_step_inside_its_actual_clip() {
        let mut app = crate::Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-board-layout-test-installation".into();
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Plan board").unwrap();
        app.snapshot_view = "Plan board".into();
        let title = "Review the project workspace and keep the next action easy to find";
        let next = "Check the rendered UI and verify that the key actions are visible";
        app.snapshot = Some(json!({"success": true, "columns": {
            "planned": [{"title": title, "plan_title": "Desktop release", "next_action": next}],
            "in_progress": [{"title": "Polish the task editor", "next_action": "Review the draft workflow"}],
            "blocked": [{"title": "Resolve remaining evidence", "blocker": "Verification receipt missing"}]
        }}));
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut crate::Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app);
        let output = frame(&mut app);
        let update = output.platform_output.accesskit_update.as_ref().unwrap();
        for label in [
            title,
            "All",
            "Open",
            "Blocked",
            "Completed",
            "Next columns",
            "Previous columns",
        ] {
            let bounds = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                bounds.x1 <= 800.0 && bounds.y1 <= 444.0,
                "The first card and all board controls must fit at 800×500: {label} {bounds:?}"
            );
        }
        let text = format!("Next: {next}");
        let next_bounds = update
            .nodes
            .iter()
            .find(|(_, node)| node.value().or_else(|| node.label()) == Some(text.as_str()))
            .and_then(|(_, node)| node.bounds())
            .expect("Next step is accessible in the first viewport");
        assert!(
            next_bounds.y1 <= 444.0,
            "Next step needs useful space below the board chrome: {next_bounds:?}"
        );
        let painted = output
            .shapes
            .iter()
            .find_map(|clipped| {
                if let egui::Shape::Text(shape) = &clipped.shape {
                    if shape.galley.job.text == text {
                        return Some((
                            clipped.clip_rect,
                            shape.galley.rect.translate(shape.pos.to_vec2()),
                        ));
                    }
                }
                None
            })
            .expect("Next step must be painted, not merely present in the accessibility tree");
        assert!(
            painted.0.contains_rect(painted.1),
            "Next step must be fully inside the visible clip: {painted:?}"
        );
    }

    #[test]
    fn plan_board_uses_the_main_page_scroll_for_long_lanes() {
        let titles: Vec<_> = (0..18)
            .map(|index| format!("Long board task {index:02}"))
            .collect();
        let tasks: Vec<_> = titles
            .iter()
            .map(|title| json!({"title":title,"next_action":"Continue the task"}))
            .collect();
        let mut app = crate::Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-board-scroll-test-installation".into();
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Plan board").unwrap();
        app.snapshot_view = "Plan board".into();
        app.snapshot = Some(json!({"success":true,"columns":{"planned":tasks}}));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut crate::Desktop, events| {
            crate::run_ui_frame(
                &ctx,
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
        };
        let _ = frame(&mut app, vec![]);
        let top = frame(&mut app, vec![]);
        let nodes = top
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter();
        assert!(nodes
            .clone()
            .any(|(_, node)| node.label() == Some("Long board task 00")));

        let _ = frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(egui::pos2(700.0, 350.0)),
                egui::Event::MouseWheel {
                    unit: egui::MouseWheelUnit::Point,
                    delta: egui::vec2(0.0, -2_000.0),
                    phase: egui::TouchPhase::Move,
                    source: egui::MouseWheelSource::Wheel,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        let mut bottom = frame(&mut app, vec![]);
        for _ in 0..12 {
            let visible = bottom
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::Button && node.label() == Some("Long board task 17")
                })
                .and_then(|(_, node)| node.bounds())
                .is_some_and(|bounds| bounds.y0 >= 0.0 && bounds.y1 <= 444.0);
            if visible {
                break;
            }
            bottom = frame(&mut app, vec![]);
        }
        let last = bottom
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("Long board task 17")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("last task remains accessible");
        assert!(
            last.y0 >= 0.0 && last.y1 <= 444.0,
            "last lane card should enter the main page viewport: {last:?}"
        );
    }

    #[test]
    fn responsive_lane_navigation_uses_exact_groups_and_search_returns_to_its_match() {
        let titles = [
            "Task planned",
            "Task ready",
            "Task active",
            "Task blocked",
            "Task complete",
        ];
        let snapshot = json!({"columns": {
            "planned": [{"title": titles[0]}],
            "ready": [{"title": titles[1]}],
            "in_progress": [{"title": titles[2]}],
            "blocked": [{"title": titles[3]}],
            "completed": [{"title": titles[4], "verified": false}]
        }});
        for (width, expected_visible) in [(420.0, 1), (680.0, 2), (806.0, 3), (1040.0, 3)] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut compact = true;
            let mut filter = Filter::All;
            let mut query = String::new();
            let mut frame = |filter: &mut Filter, query: &mut String, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width + 40.0, 700.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| {
                        ui.set_width(width);
                        assert!(render(
                            ui,
                            &snapshot,
                            Locale::English,
                            filter,
                            query,
                            &mut compact,
                            true
                        )
                        .unwrap()
                        .selected
                        .is_none());
                    },
                )
            };
            let mut seen = std::collections::HashSet::new();
            let mut page_titles = Vec::new();
            let mut page_card_widths = Vec::new();
            if expected_visible == 1 {
                for (state, title) in [
                    ("Planned", titles[0]),
                    ("Ready", titles[1]),
                    ("In progress", titles[2]),
                    ("Blocked", titles[3]),
                    ("Completed", titles[4]),
                ] {
                    let output = frame(&mut filter, &mut query, vec![]);
                    let update = output.platform_output.accesskit_update.unwrap();
                    let state_button = update
                        .nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(format!("{state} (1)").as_str())
                        })
                        .map(|(_, node)| node)
                        .unwrap_or_else(|| panic!("Missing direct state option: {state}"));
                    let bounds = state_button.bounds().unwrap();
                    let pos = egui::pos2(
                        ((bounds.x0 + bounds.x1) / 2.0) as f32,
                        ((bounds.y0 + bounds.y1) / 2.0) as f32,
                    );
                    for pressed in [true, false] {
                        let _ = frame(
                            &mut filter,
                            &mut query,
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
                    let output = frame(&mut filter, &mut query, vec![]);
                    let update = output.platform_output.accesskit_update.unwrap();
                    assert!(update.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(title)
                    }));
                    seen.insert(title.to_owned());
                }
            } else {
            for _ in 0..6 {
                let _ = frame(&mut filter, &mut query, vec![]);
                let output = frame(&mut filter, &mut query, vec![]);
                let update = output.platform_output.accesskit_update.unwrap();
                let mut cards: Vec<_> = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label().is_some_and(|label| titles.contains(&label))
                    })
                    .collect();
                // AccessKit traversal order is not a promise of the visual
                // left-to-right order across sibling columns. Compare the
                // page as the user sees it, using each card's x coordinate.
                cards.sort_by(|(_, a), (_, b)| {
                    a.bounds()
                        .unwrap()
                        .x0
                        .total_cmp(&b.bounds().unwrap().x0)
                });
                assert!(
                    !cards.is_empty() && cards.len() <= expected_visible,
                    "Wrong lane count at width {width}"
                );
                page_titles.push(
                    cards
                        .iter()
                        .map(|(_, node)| node.label().unwrap().to_owned())
                        .collect::<Vec<_>>(),
                );
                page_card_widths.push(
                    cards
                        .iter()
                        .map(|(_, node)| {
                            let bounds = node.bounds().unwrap();
                            bounds.x1 - bounds.x0
                        })
                        .collect::<Vec<_>>(),
                );
                for (_, node) in cards {
                    let bounds = node.bounds().unwrap();
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width) + 0.5,
                        "Card overflows its viewport at width {width}: {bounds:?}"
                    );
                    seen.insert(node.label().unwrap().to_owned());
                }
                let next = update
                    .nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some("Next columns")
                    })
                    .map(|(_, node)| node)
                    .unwrap();
                if next.is_disabled() {
                    break;
                }
                let bounds = next.bounds().unwrap();
                let pos = egui::pos2(
                    ((bounds.x0 + bounds.x1) / 2.0) as f32,
                    ((bounds.y0 + bounds.y1) / 2.0) as f32,
                );
                for pressed in [true, false] {
                    let _ = frame(
                        &mut filter,
                        &mut query,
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
            }
            assert_eq!(
                seen.len(),
                titles.len(),
                "Every state remains reachable at width {width}"
            );
            if width == 680.0 {
                assert_eq!(page_titles[0], [titles[0], titles[1]]);
                assert_eq!(page_titles[1], [titles[2], titles[3]]);
                assert_eq!(page_titles[2], [titles[4]]);
                assert!(
                    (page_card_widths[1][0] - page_card_widths[2][0]).abs() < 0.5,
                    "Last page should keep the same card width"
                );

                let output = frame(&mut filter, &mut query, vec![]);
                let update = output.platform_output.accesskit_update.unwrap();
                let previous = update
                    .nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some("Previous columns")
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap();
                let pos = egui::pos2(
                    ((previous.x0 + previous.x1) / 2.0) as f32,
                    ((previous.y0 + previous.y1) / 2.0) as f32,
                );
                for pressed in [true, false] {
                    let _ = frame(
                        &mut filter,
                        &mut query,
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
                let output = frame(&mut filter, &mut query, vec![]);
                let update = output.platform_output.accesskit_update.unwrap();
                let mut returned: Vec<_> = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label().is_some_and(|label| titles.contains(&label))
                    })
                    .map(|(_, node)| (node.bounds().unwrap().x0, node.label().unwrap()))
                    .collect();
                returned.sort_by(|a, b| a.0.total_cmp(&b.0));
                let returned: Vec<_> = returned.into_iter().map(|(_, label)| label).collect();
                assert_eq!(returned, [titles[2], titles[3]]);
            } else if expected_visible == 3 {
                assert_eq!(page_titles[0], [titles[0], titles[1], titles[2]]);
                assert_eq!(page_titles[1], [titles[3], titles[4]]);
                assert!(
                    (page_card_widths[0][0] - page_card_widths[1][0]).abs() < 0.5,
                    "Last page should preserve the original column width"
                );
            }
            query = titles[0].into();
            let output = frame(&mut filter, &mut query, vec![]);
            let update = output.platform_output.accesskit_update.unwrap();
            assert!(update
                .nodes
                .iter()
                .any(|(_, node)| node.role() == egui::accesskit::Role::Button
                    && node.label() == Some(titles[0])));
            assert!(!update
                .nodes
                .iter()
                .any(|(_, node)| node.label() == Some("Next columns")));
        }
    }

    #[test]
    fn card_titles_wrap_to_two_lines_without_appending_empty_lanes() {
        let title = "A task title with enough useful words to need two readable lines in a narrow board column";
        let snapshot = json!({"columns": {"planned": [{"title": title,
            "next_action": "Review the evidence and confirm the current project state before continuing"}]}});
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut filter = Filter::All;
        let mut query = String::new();
        let mut compact = true;
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(400.0, 700.0),
                )),
                ..Default::default()
            },
            |ui| {
                ui.set_width(320.0);
                render(
                    ui,
                    &snapshot,
                    Locale::English,
                    &mut filter,
                    &mut query,
                    &mut compact,
                    true,
                );
            },
        );
        let painted = output.shapes.iter().find_map(|clipped| match &clipped.shape {
            egui::Shape::Text(shape) if shape.galley.job.text == title => Some(&shape.galley),
            _ => None,
        }).expect("Board title should be painted");
        assert!(!painted.job.justify, "Long task titles must keep natural spacing");
        let update = output.platform_output.accesskit_update.unwrap();
        let title_bounds = update
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() != egui::accesskit::Role::Button
                    && node.value().or_else(|| node.label()) == Some(title)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        assert!(
            title_bounds.y1 - title_bounds.y0 > 25.0,
            "Title should use a second line: {title_bounds:?}"
        );
        assert!(
            title_bounds.y1 - title_bounds.y0 < 50.0,
            "Title should remain bounded to two lines: {title_bounds:?}"
        );
        assert!(!update.nodes.iter().any(|(_, node)| {
            matches!(
                node.value().or_else(|| node.label()),
                Some("No work in progress" | "No blockers reported")
            )
        }));
    }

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
                    render(
                        ui,
                        &snapshot,
                        Locale::English,
                        &mut filter,
                        &mut query,
                        &mut compact,
                        true,
                    );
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
    fn selected_plan_progress_requires_a_plan_and_loaded_tasks() {
        let snapshot = json!({"plan_filter":"plan-a", "columns":{"planned":[{}]}});
        assert!(show_selected_plan_progress(&snapshot, 1));
        assert!(!show_selected_plan_progress(&snapshot, 0));
        assert!(!show_selected_plan_progress(
            &json!({"plan_filter":"  "}),
            1
        ));
        assert!(!show_selected_plan_progress(&json!({}), 1));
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
        assert_eq!(
            all.count_label(Locale::English),
            "Showing 500 of 601 loaded tasks"
        );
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
    fn empty_board_points_to_plan_management_without_claiming_zero_counts() {
        let snapshot = json!({"columns":{
            "planned":[],"ready":[],"in_progress":[],"blocked":[],"done":[]
        }});
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut filter = Filter::All;
        let mut query = String::new();
        let mut compact = false;
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 600.0),
                )),
                ..Default::default()
            },
            |ui| {
                render(
                    ui,
                    &snapshot,
                    Locale::English,
                    &mut filter,
                    &mut query,
                    &mut compact,
                    false,
                );
            },
        );
        let labels = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect::<Vec<_>>();
        assert!(labels.contains(&"No tasks loaded in this board.".to_owned()));
        assert!(labels.contains(
            &"Use Manage plans above to create a plan or add its first task.".to_owned()
        ));
        assert!(!labels.iter().any(|label| {
            label == "0/0 loaded"
                || label == "0 complete · 0 verified"
                || label == "0 marked complete · 0 verified"
        }));
    }

    #[test]
    fn state_filter_with_no_matches_offers_the_clear_path() {
        let snapshot = json!({
            "columns":{"planned":[{"title":"Available task","work_status":"planned"}]}
        });
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut filter = Filter::Blocked;
        let mut query = String::new();
        let mut compact = true;
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 600.0),
                )),
                ..Default::default()
            },
            |ui| {
                render(
                    ui,
                    &snapshot,
                    Locale::English,
                    &mut filter,
                    &mut query,
                    &mut compact,
                    false,
                );
            },
        );
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        assert!(nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("No tasks match these filters.")
        }));
        assert!(nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value())
                == Some("Change the task status or search, or clear these filters.")
        }));
        assert_eq!(nodes.iter().filter(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Clear filters")
        }).count(), 1, "single clear action should remain with the filter controls");
    }

    #[test]
    fn empty_result_clear_action_restores_the_loaded_board() {
        for (height, expected_count) in [
            (500.0, "1/1 loaded"),
            (700.0, "Showing 1 of 1 loaded tasks"),
        ] {
            let snapshot = json!({"columns":{"planned":[{"title":"Available task"}]}});
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut filter = Filter::Blocked;
            let mut query = "no matching words".to_owned();
            let mut compact = true;
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, height),
                    )),
                    ..Default::default()
                },
                |ui| {
                    render(
                        ui,
                        &snapshot,
                        Locale::English,
                        &mut filter,
                        &mut query,
                        &mut compact,
                        false,
                    );
                },
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            assert!(tree
                .nodes
                .iter()
                .any(|(_, node)| node.value() == Some("No tasks match these filters.")));
            let clear_buttons = tree
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some("Clear filters")
                })
                .collect::<Vec<_>>();
            assert_eq!(clear_buttons.len(), 1, "one clear action per empty filter result");
            let bounds = clear_buttons[0].1.bounds().unwrap();
            let empty_state_bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label().or_else(|| node.value())
                        == Some("No tasks match these filters.")
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap();
            assert!(bounds.y1 <= empty_state_bounds.y0, "clear action stays with filters above empty state");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, height),
                )),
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
            let _ = crate::run_ui_frame(&ctx, input, |ui| {
                let response = render(
                    ui,
                    &snapshot,
                    Locale::English,
                    &mut filter,
                    &mut query,
                    &mut compact,
                    false,
                )
                .unwrap();
                cleared = response.query_changed;
                assert!(response.selected.is_none());
            });
            assert!(cleared);
            assert!(query.is_empty());
            assert_eq!(filter, Filter::All);
            // The empty-state action changes the filter after this frame's
            // projection was drawn. Verify the next rendered result, not an
            // incidental ordering of the two Clear filters accessibility nodes.
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, height),
                    )),
                    ..Default::default()
                },
                |ui| {
                    render(
                        ui,
                        &snapshot,
                        Locale::English,
                        &mut filter,
                        &mut query,
                        &mut compact,
                        false,
                    );
                },
            );
            assert!(output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| node.value() == Some(expected_count)));
        }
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
                    Locale::English,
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
            let pos = egui::pos2((bounds.x1 - 8.0) as f32, (bounds.y1 - 8.0) as f32);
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
                    Locale::English,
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
