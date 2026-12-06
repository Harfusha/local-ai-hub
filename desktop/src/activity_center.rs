//! Read-only activity review. Dismissal changes session retention only; it never
//! cancels a request, retries a mutation, or applies an old response to a view.
use super::{inspector, result_outcome_unknown, theme, Completed, RunningOperation};
use eframe::egui;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[path = "i18n/activity_center.rs"]
mod translations;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Outcome {
    Running,
    Completed,
    Failed,
    Unknown,
    Unreported,
}

impl Outcome {
    fn from_result(result: &Result<Value, String>) -> Self {
        match result {
            result if result_outcome_unknown(result) => Self::Unknown,
            Ok(value) => match value.get("success").and_then(Value::as_bool) {
                Some(true) => Self::Completed,
                Some(false) => Self::Failed,
                None => Self::Unreported,
            },
            Err(_) => Self::Failed,
        }
    }

    fn label(self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::Running => translations::text(locale, "Running"),
            Self::Completed => translations::text(locale, "Completed"),
            Self::Failed => translations::text(locale, "Failed"),
            Self::Unknown => translations::text(locale, "Outcome unknown"),
            Self::Unreported => translations::text(locale, "Outcome not reported"),
        }
    }

    fn color(self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Running => ui.visuals().hyperlink_color,
            Self::Completed => theme::status_color(ui, Some(true)),
            Self::Failed => ui.visuals().error_fg_color,
            Self::Unknown | Self::Unreported => ui.visuals().warn_fg_color,
        }
    }

    fn needs_attention(self) -> bool {
        matches!(self, Self::Failed | Self::Unknown | Self::Unreported)
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum Filter {
    #[default]
    All,
    Running,
    Attention,
    Completed,
}

impl Filter {
    const ALL: [Self; 4] = [Self::All, Self::Running, Self::Attention, Self::Completed];

    fn label(self, locale: crate::settings::Locale) -> &'static str {
        match self {
            Self::All => translations::text(locale, "All"),
            Self::Running => translations::text(locale, "Running"),
            Self::Attention => translations::text(locale, "Needs attention"),
            Self::Completed => translations::text(locale, "Completed"),
        }
    }

    fn matches(self, outcome: Outcome) -> bool {
        match self {
            Self::All => true,
            Self::Running => outcome == Outcome::Running,
            Self::Attention => outcome.needs_attention(),
            Self::Completed => outcome == Outcome::Completed,
        }
    }
}

#[derive(Clone, Default)]
struct State {
    filter: Filter,
    query: String,
    current_only: bool,
}

impl State {
    fn is_filtered(&self) -> bool {
        self.filter != Filter::All || !self.query.trim().is_empty() || self.current_only
    }

    fn clear(&mut self) {
        *self = Self::default();
    }
}

#[derive(Debug)]
struct Entry {
    request_id: u64,
    scope_id: u64,
    label: String,
    summary: Option<String>,
    outcome: Outcome,
}

fn safe_text(text: &str, limit: usize) -> Option<String> {
    let value = inspector::sanitized_record(&json!(text));
    let text = value
        .as_str()?
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if text.is_empty() {
        return None;
    }
    let mut chars = text.chars();
    let mut result: String = chars.by_ref().take(limit).collect();
    if chars.next().is_some() {
        result.push('…');
    }
    Some(result)
}

fn result_summary(result: &Result<Value, String>) -> Option<String> {
    match result {
        Ok(value) => [
            "/safe_message",
            "/redacted_message",
            "/error/safe_message",
            "/error/message",
            "/error",
            "/message",
            "/summary",
            "/detail",
            "/reason",
        ]
        .iter()
        .filter_map(|path| value.pointer(path).and_then(Value::as_str))
        .find_map(|text| safe_text(text, 240)),
        Err(error) => safe_text(error, 240),
    }
}

impl Entry {
    fn running(operation: &RunningOperation, locale: crate::settings::Locale) -> Self {
        Self {
            request_id: operation.request_id,
            scope_id: operation.scope_id,
            label: safe_text(&operation.label, 160)
                .unwrap_or_else(|| translations::text(locale, "Background operation").into()),
            summary: None,
            outcome: Outcome::Running,
        }
    }

    fn completed(completed: &Completed, locale: crate::settings::Locale) -> Self {
        Self {
            request_id: completed.request_id,
            scope_id: completed.scope_id,
            label: safe_text(&completed.label, 160)
                .unwrap_or_else(|| translations::text(locale, "Background operation").into()),
            summary: result_summary(&completed.result),
            outcome: Outcome::from_result(&completed.result),
        }
    }

    fn scope_label(&self, current_scope: u64, locale: crate::settings::Locale) -> &'static str {
        if self.scope_id == current_scope {
            translations::text(locale, "Current workspace")
        } else {
            translations::text(locale, "Previous workspace")
        }
    }

    fn matches_context(
        &self,
        state: &State,
        current_scope: u64,
        locale: crate::settings::Locale,
    ) -> bool {
        if state.current_only && self.scope_id != current_scope {
            return false;
        }
        let text = format!(
            "{} {} {} {}",
            self.label,
            self.summary.as_deref().unwrap_or_default(),
            self.outcome.label(locale),
            self.scope_label(current_scope, locale),
        )
        .to_lowercase();
        state
            .query
            .to_lowercase()
            .split_whitespace()
            .all(|word| text.contains(word))
    }
}

fn dismiss_completed(completed: &mut BTreeMap<u64, Completed>, request_ids: &[u64]) {
    // Recheck the retained outcome instead of trusting a previous projection.
    // Failure, missing outcome and uncertainty are deliberately not batch-cleared.
    for request_id in request_ids {
        if completed
            .get(request_id)
            .is_some_and(|result| Outcome::from_result(&result.result) == Outcome::Completed)
        {
            completed.remove(request_id);
        }
    }
}

fn render_entries(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    state: &mut State,
    operations: &[RunningOperation],
    completed: &mut BTreeMap<u64, Completed>,
    current_scope: u64,
) {
    let entries: Vec<_> = operations
        .iter()
        .rev()
        .map(|operation| Entry::running(operation, locale))
        .chain(
            completed
                .values()
                .rev()
                .map(|result| Entry::completed(result, locale)),
        )
        .collect();
    let total = entries.len();
    ui.label(translations::text(
        locale,
        "Review work that continues while you move around the Hub.",
    ));
    ui.small(translations::text(locale, "This session keeps up to 32 background results. Dismissing a result only removes it from this list."));
    ui.add_space(4.0);
    ui.horizontal_wrapped(|ui| {
        let label = ui.label(translations::text(locale, "Search activity"));
        ui.add(
            egui::TextEdit::singleline(&mut state.query)
                .hint_text(translations::text(locale, "Operation, outcome or message…"))
                .desired_width((ui.available_width() - 8.0).clamp(160.0, 380.0)),
        )
        .labelled_by(label.id);
        ui.checkbox(
            &mut state.current_only,
            translations::text(locale, "Current workspace only"),
        );
    });
    let context: Vec<_> = entries
        .iter()
        .filter(|entry| entry.matches_context(state, current_scope, locale))
        .collect();
    ui.horizontal_wrapped(|ui| {
        for filter in Filter::ALL {
            let count = context
                .iter()
                .filter(|entry| filter.matches(entry.outcome))
                .count();
            ui.selectable_value(
                &mut state.filter,
                filter,
                format!("{} ({count})", filter.label(locale)),
            );
        }
    });
    let shown: Vec<_> = context
        .into_iter()
        .filter(|entry| state.filter.matches(entry.outcome))
        .collect();
    let shown_completed: Vec<_> = shown
        .iter()
        .filter(|entry| entry.outcome == Outcome::Completed)
        .map(|entry| entry.request_id)
        .collect();
    let mut clear_completed = false;
    ui.horizontal_wrapped(|ui| {
        ui.small(if locale == crate::settings::Locale::Czech {
            format!("Zobrazeno {} z {} aktivit relace", shown.len(), total)
        } else {
            format!("Showing {} of {} session activities", shown.len(), total)
        });
        if !shown_completed.is_empty()
            && ui
                .small_button(if locale == crate::settings::Locale::Czech {
                    format!("Skrýt zobrazené dokončené ({})", shown_completed.len())
                } else {
                    format!("Dismiss shown completed ({})", shown_completed.len())
                })
                .on_hover_text(translations::text(
                    locale,
                    "Remove only these successful results from this session list.",
                ))
                .clicked()
        {
            clear_completed = true;
        }
        if state.is_filtered()
            && ui
                .small_button(translations::text(locale, "Clear filters"))
                .clicked()
        {
            state.clear();
        }
    });
    ui.separator();
    let mut dismiss = BTreeSet::new();
    let max_height =
        (ui.ctx().input(|input| input.content_rect().height()) - 260.0).clamp(120.0, 560.0);
    egui::ScrollArea::vertical()
        .id_salt("activity_result_cards")
        .max_height(max_height)
        .auto_shrink([false, true])
        .show(ui, |ui| {
            if shown.is_empty() {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    if total == 0 {
                        ui.strong(translations::text(locale, "No background activity yet"));
                        ui.label(translations::text(locale, "You can leave a view while an operation runs. Its result will be kept here."));
                    } else {
                        ui.strong(translations::text(locale, "No activity matches these filters"));
                        ui.label(translations::text(locale, "Change the outcome filter or search, or include previous workspaces."));
                        if ui.button(translations::text(locale, "Show all activity")).clicked() {
                            state.clear();
                        }
                    }
                });
            }
            let mut previous_group = None;
            for entry in shown {
                let running = entry.outcome == Outcome::Running;
                if previous_group != Some(running) {
                    if previous_group.is_some() {
                        ui.add_space(6.0);
                    }
                    theme::section(ui, translations::text(locale, if running { "IN PROGRESS" } else { "RETAINED RESULTS" }));
                    previous_group = Some(running);
                }
                ui.push_id(("activity_result", running, entry.request_id), |ui| {
                    theme::card(ui).inner_margin(12).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            if running {
                                ui.spinner();
                            }
                            ui.colored_label(entry.outcome.color(ui), egui::RichText::new(entry.outcome.label(locale)).strong());
                            ui.small(entry.scope_label(current_scope, locale));
                        });
                        ui.add(egui::Label::new(egui::RichText::new(&entry.label).strong()).wrap());
                        if let Some(summary) = &entry.summary {
                            ui.add(egui::Label::new(summary).wrap());
                        }
                        match entry.outcome {
                            Outcome::Running => {
                                ui.small(translations::text(locale, "Waiting for this operation to return. You can keep working in another view."));
                            }
                            Outcome::Unknown => {
                                ui.small(translations::text(locale, "Check the current state before repeating this operation; its effect is not confirmed."));
                            }
                            Outcome::Unreported => {
                                ui.small(translations::text(locale, "A response arrived without an explicit success or failure outcome."));
                            }
                            Outcome::Completed if entry.summary.is_none() => {
                                ui.small(translations::text(locale, "The operation reported success."));
                            }
                            Outcome::Failed if entry.summary.is_none() => {
                                ui.small(translations::text(locale, "The operation reported a failure. Inspect its details for the reason."));
                            }
                            _ => {}
                        }
                        if let Some(result) = completed.get(&entry.request_id).filter(|_| !running) {
                            egui::CollapsingHeader::new(translations::text(locale, "Result details"))
                                .id_salt("activity_result_details")
                                .show(ui, |ui| match &result.result {
                                    Ok(value) => inspector::render_record(ui, locale, &entry.label, value),
                                    Err(error) => inspector::render_record(ui, locale, &entry.label, &json!({"error":error})),
                                });
                            if ui.small_button(translations::text(locale, "Dismiss result")).on_hover_text(translations::text(locale, "Remove this retained result from the session list.")).clicked() {
                                dismiss.insert(entry.request_id);
                            }
                        }
                    });
                    ui.add_space(6.0);
                });
            }
        });
    if clear_completed {
        dismiss_completed(completed, &shown_completed);
    }
    for request_id in dismiss {
        completed.remove(&request_id);
    }
}

pub(super) fn render(
    locale: crate::settings::Locale,
    ctx: &egui::Context,
    open: &mut bool,
    operations: &[RunningOperation],
    completed: &mut BTreeMap<u64, Completed>,
    current_scope: u64,
) {
    if !*open {
        return;
    }
    // Only presentation preferences live in egui memory. Request identity and
    // result ownership are always taken from the Desktop's current collections.
    let state_id = egui::Id::unique("activity_center_preferences");
    let mut state = ctx.data_mut(|data| data.get_temp::<State>(state_id).unwrap_or_default());
    let available = ctx.input(|input| input.content_rect());
    egui::Window::new(translations::text(locale, "Operations"))
        .open(open)
        .collapsible(false)
        .resizable(true)
        .default_width(700.0)
        .min_width(280.0)
        .max_width((available.width() - 32.0).max(280.0))
        .max_height((available.height() - 32.0).max(260.0))
        .show(ctx, |ui| {
            render_entries(locale, ui, &mut state, operations, completed, current_scope)
        });
    ctx.data_mut(|data| data.insert_temp(state_id, state));
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    fn result(request_id: u64, scope_id: u64, result: Result<Value, String>) -> Completed {
        Completed {
            request_id,
            scope_id,
            view_id: 1,
            label: "Save settings".into(),
            result,
            probe: false,
            live: false,
        }
    }

    fn running(request_id: u64, scope_id: u64) -> RunningOperation {
        let (_, receiver) = mpsc::channel();
        RunningOperation {
            request_id,
            scope_id,
            key: "mutation:settings".into(),
            conflict_scope: "workspace".into(),
            label: "Save settings".into(),
            mutating: true,
            lifecycle_restart: false,
            receiver,
        }
    }

    #[test]
    fn reported_outcomes_keep_missing_and_unknown_distinct_from_failure() {
        let cases = [
            (Ok(json!({"success":true})), Outcome::Completed),
            (Ok(json!({"success":false})), Outcome::Failed),
            (
                Ok(json!({"success":false,"outcome_unknown":true})),
                Outcome::Unknown,
            ),
            (
                Ok(json!({"success":true,"outcome_unknown":true})),
                Outcome::Unknown,
            ),
            (
                Ok(json!({"success":false,"error_type":"outcome_unknown"})),
                Outcome::Unknown,
            ),
            (Ok(json!({"success":"true"})), Outcome::Unreported),
            (Ok(json!({"status":"completed"})), Outcome::Unreported),
            (
                Err("Transport error: outcome unknown".into()),
                Outcome::Unknown,
            ),
            (
                Err("OUTCOME UNKNOWN after connection loss".into()),
                Outcome::Unknown,
            ),
            (Err("Hub is not reachable".into()), Outcome::Failed),
        ];
        for (response, expected) in cases {
            assert_eq!(Outcome::from_result(&response), expected);
            assert_eq!(
                Filter::Completed.matches(expected),
                expected == Outcome::Completed
            );
        }
        assert!(Filter::Attention.matches(Outcome::Unknown));
        assert!(Filter::Attention.matches(Outcome::Unreported));
        assert!(!Filter::Attention.matches(Outcome::Running));
    }

    #[test]
    fn summary_and_search_do_not_project_credentials_or_arbitrary_response_fields() {
        let done = result(
            1,
            4,
            Ok(json!({
                "success":false,
                "message":"Launch failed --token secret-token-marker",
                "token":"secret-raw-field-marker",
                "arbitrary":"hidden-arbitrary-marker"
            })),
        );
        let entry = Entry::completed(&done, crate::settings::Locale::English);
        assert!(!entry
            .summary
            .as_ref()
            .unwrap()
            .contains("secret-token-marker"));
        for query in [
            "secret-token-marker",
            "secret-raw-field-marker",
            "hidden-arbitrary-marker",
        ] {
            assert!(!entry.matches_context(
                &State {
                    query: query.into(),
                    ..State::default()
                },
                4,
                crate::settings::Locale::English
            ));
        }
        assert!(entry.matches_context(
            &State {
                query: "SAVE failed".into(),
                ..State::default()
            },
            4,
            crate::settings::Locale::English
        ));
        let encoded = result(
            2,
            4,
            Err("{\"token\":\"encoded-secret\",\"message\":\"failure\"}".into()),
        );
        assert!(Entry::completed(&encoded, crate::settings::Locale::English)
            .summary
            .is_none());
    }

    #[test]
    fn scoped_filters_match_exact_scope_and_search_words_across_safe_fields() {
        let mut done = result(
            7,
            12,
            Ok(json!({"success":true,"message":"PŘÍPRAVA complete"})),
        );
        done.label = "Prepare release".into();
        let entry = Entry::completed(&done, crate::settings::Locale::English);
        let state = State {
            query: "příprava RELEASE".into(),
            current_only: true,
            ..State::default()
        };
        assert!(entry.matches_context(&state, 12, crate::settings::Locale::English));
        assert!(!entry.matches_context(&state, 13, crate::settings::Locale::English));
        assert!(entry.matches_context(
            &State {
                current_only: false,
                ..state
            },
            13,
            crate::settings::Locale::English
        ));
        assert_eq!(
            entry.scope_label(13, crate::settings::Locale::English),
            "Previous workspace"
        );
        let active = Entry::running(&running(9, 12), crate::settings::Locale::English);
        assert_eq!(active.outcome, Outcome::Running);
        assert!(Filter::Running.matches(active.outcome));
    }

    #[test]
    fn bulk_dismissal_preserves_failed_unknown_unreported_and_unselected_results() {
        let mut retained = BTreeMap::from([
            (1, result(1, 1, Ok(json!({"success":true})))),
            (2, result(2, 1, Ok(json!({"success":false})))),
            (3, result(3, 1, Err("outcome unknown".into()))),
            (4, result(4, 1, Ok(json!({"message":"received"})))),
            (5, result(5, 2, Ok(json!({"success":true})))),
            (
                6,
                result(6, 2, Ok(json!({"success":true,"outcome_unknown":true}))),
            ),
        ]);
        dismiss_completed(&mut retained, &[1, 2, 3, 4, 6, 99]);
        assert_eq!(
            retained.keys().copied().collect::<Vec<_>>(),
            vec![2, 3, 4, 5, 6]
        );
    }

    #[test]
    fn activity_copy_is_bounded_without_splitting_unicode() {
        let value = safe_text(&format!("{}\n detail", "ě".repeat(250)), 240).unwrap();
        assert_eq!(value.chars().count(), 241);
        assert!(value.ends_with('…'));
        assert_eq!(
            safe_text("  two\n words\t", 240).as_deref(),
            Some("two words")
        );
    }

    #[test]
    fn rendered_bulk_action_dismisses_only_visible_successes_and_keeps_running_work() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let operations = vec![running(30, 2)];
        let mut completed = BTreeMap::from([
            (1, result(1, 2, Ok(json!({"success":true})))),
            (2, result(2, 3, Ok(json!({"success":true})))),
            (3, result(3, 2, Err("outcome unknown".into()))),
        ]);
        let mut state = State {
            current_only: true,
            ..State::default()
        };
        let output = crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
            render_entries(
                crate::settings::Locale::English,
                ui,
                &mut state,
                &operations,
                &mut completed,
                2,
            );
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Dismiss shown completed (1)"))
                .then(|| node.bounds().unwrap())
            })
            .expect("scoped dismissal button");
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
        let _ = crate::run_ui_frame(&ctx, input, |ui| {
            render_entries(
                crate::settings::Locale::English,
                ui,
                &mut state,
                &operations,
                &mut completed,
                2,
            );
        });
        assert_eq!(completed.keys().copied().collect::<Vec<_>>(), vec![2, 3]);
        assert_eq!(operations.len(), 1);
        assert_eq!(operations[0].request_id, 30);
    }

    #[test]
    fn compact_window_keeps_search_filters_and_long_result_cards_inside_the_viewport() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let mut completed = BTreeMap::from([
            (
                1,
                result(
                    1,
                    2,
                    Ok(json!({"success":true,"message":"Saved the requested settings."})),
                ),
            ),
            (
                2,
                result(
                    2,
                    2,
                    Err("Request returned without a confirmed response; outcome unknown".into()),
                ),
            ),
        ]);
        completed.get_mut(&1).unwrap().label = "A long operation title ".repeat(24);
        let operations = vec![running(3, 2)];
        let mut open = true;
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 500.0),
            )),
            ..Default::default()
        };
        // Native windows settle their initial size after the first layout pass.
        let _ = crate::run_ui_frame(&ctx, input(), |_| {
            render(
                crate::settings::Locale::English,
                &ctx,
                &mut open,
                &operations,
                &mut completed,
                2,
            );
        });
        let output = crate::run_ui_frame(&ctx, input(), |_| {
            render(
                crate::settings::Locale::English,
                &ctx,
                &mut open,
                &operations,
                &mut completed,
                2,
            );
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        for expected in [
            "All (3)",
            "Running (1)",
            "Needs attention (1)",
            "Completed (1)",
            "Dismiss shown completed (1)",
        ] {
            let node = tree
                .nodes
                .iter()
                .find_map(|(_, node)| (node.label() == Some(expected)).then_some(node))
                .unwrap_or_else(|| panic!("missing visible activity action {expected}"));
            let bounds = node.bounds().unwrap();
            assert!(
                bounds.x0 >= 0.0 && bounds.y0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 500.0,
                "{expected} lies outside compact viewport: {bounds:?}"
            );
        }
        let window = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Window && node.label() == Some("Operations"))
                    .then_some(node)
            })
            .expect("accessible activity window");
        let bounds = window.bounds().unwrap();
        assert!(
            bounds.x0 >= 0.0 && bounds.y0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 500.0,
            "activity window overflow: {bounds:?}"
        );
    }
}
