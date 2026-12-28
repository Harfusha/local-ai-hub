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

const MAX_VACUUM_ROWS: usize = 100;

struct VacuumRow {
    name: String,
    path: Option<String>,
    success: Option<bool>,
    before: Option<u64>,
    after: Option<u64>,
    freed: Option<u64>,
    quick_check: Option<String>,
    checkpoint_busy: bool,
    error: Option<String>,
}

struct VacuumReport {
    rows: Vec<VacuumRow>,
    reported: usize,
    succeeded: usize,
    failed: usize,
    unknown: usize,
    freed_rows: usize,
    freed_total: Option<u64>,
}

fn vacuum_report(value: &Value) -> Option<VacuumReport> {
    let rows = value.pointer("/report/vacuum_results")?.as_array()?;
    let mut report = VacuumReport {
        rows: Vec::new(), reported: rows.len(), succeeded: 0, failed: 0,
        unknown: 0, freed_rows: 0, freed_total: Some(0),
    };
    for (index, row) in rows.iter().enumerate() {
        let raw_path = row["path"].as_str().filter(|path| !path.trim().is_empty());
        let success = raw_path.and_then(|_| row["success"].as_bool());
        match success {
            Some(true) => report.succeeded += 1,
            Some(false) => report.failed += 1,
            None => report.unknown += 1,
        }
        let before = row["initial_size"].as_u64();
        let after = row["final_size"].as_u64();
        // The producer computes max(0, initial_size - final_size). Only a
        // successful row with a consistent byte receipt contributes to freed space.
        let freed = row["freed_bytes"].as_u64().filter(|freed| {
            success == Some(true) && before.zip(after).is_some_and(|(before, after)| before.saturating_sub(after) == *freed)
        });
        if let Some(freed) = freed {
            report.freed_rows += 1;
            report.freed_total = report.freed_total.and_then(|total| total.checked_add(freed));
        }
        if index < MAX_VACUUM_ROWS {
            let path = raw_path.and_then(|path| safe_text(path, 240));
            let name = raw_path.and_then(|path| path.rsplit(['/', '\\']).find(|part| !part.is_empty()))
                .and_then(|name| safe_text(name, 80)).unwrap_or_else(|| "-".into());
            report.rows.push(VacuumRow {
                name, path, success, before, after, freed,
                quick_check: row["quick_check"].as_str().and_then(|value| safe_text(value, 96)),
                checkpoint_busy: row["wal_checkpoint"]["busy"].as_u64().is_some_and(|busy| busy > 0),
                error: row["error"].as_str().and_then(|value| safe_text(value, 240)),
            });
        }
    }
    if report.freed_rows == 0 {
        report.freed_total = None;
    }
    Some(report)
}

fn is_vacuum_result(label: &str, value: &Value) -> bool {
    label == "Optimize offline databases" || value.pointer("/report/vacuum_results").is_some()
}

fn vacuum_size(bytes: Option<u64>) -> String {
    match bytes {
        None => "-".into(),
        Some(bytes) if bytes >= 1024 * 1024 * 1024 => format!("{:.1} GiB", bytes as f64 / (1024.0 * 1024.0 * 1024.0)),
        Some(bytes) if bytes >= 1024 * 1024 => format!("{:.1} MiB", bytes as f64 / (1024.0 * 1024.0)),
        Some(bytes) if bytes >= 1024 => format!("{:.1} KiB", bytes as f64 / 1024.0),
        Some(bytes) => format!("{bytes} B"),
    }
}

fn render_vacuum_report(ui: &mut egui::Ui, locale: crate::settings::Locale, value: &Value) {
    let t = |label| translations::text(locale, label);
    ui.add_space(6.0);
    ui.strong(t("Database maintenance results"));
    let Some(report) = vacuum_report(value) else {
        ui.small(t("Per-database results were not reported."));
        return;
    };
    if report.reported == 0 {
        ui.small(t("No database rows were reported."));
        return;
    }
    ui.horizontal_wrapped(|ui| {
        ui.label(format!("{}: {}", t("Reported databases"), report.reported));
        theme::badge(ui, &format!("{}: {}", t("Succeeded"), report.succeeded), if report.succeeded > 0 { theme::status_color(ui, Some(true)) } else { theme::muted(ui) });
        theme::badge(ui, &format!("{}: {}", t("Failed"), report.failed), if report.failed > 0 { ui.visuals().error_fg_color } else { theme::muted(ui) });
        theme::badge(ui, &format!("{}: {}", t("Unknown"), report.unknown), if report.unknown > 0 { ui.visuals().warn_fg_color } else { theme::muted(ui) });
    });
    if report.failed > 0 || report.unknown > 0 {
        ui.colored_label(ui.visuals().warn_fg_color, t("Some database outcomes failed or are unknown. The command response above is separate."));
    }
    if let Some(freed) = report.freed_total {
        ui.label(t("Reported freed space ({}/{} successful rows): {}").replacen("{}", &report.freed_rows.to_string(), 1)
            .replacen("{}", &report.succeeded.to_string(), 1).replace("{}", &vacuum_size(Some(freed))));
    } else {
        ui.small(t("Freed space unavailable."));
    }
    if report.rows.len() < report.reported {
        ui.small(t("Showing {} of {} reported database rows.").replacen("{}", &report.rows.len().to_string(), 1)
            .replace("{}", &report.reported.to_string()));
    }
    let render_name = |ui: &mut egui::Ui, row: &VacuumRow| {
        let response = ui.add(egui::Label::new(egui::RichText::new(&row.name).strong()).wrap());
        if let Some(path) = &row.path { response.on_hover_text(path); }
    };
    let render_status = |ui: &mut egui::Ui, row: &VacuumRow| {
        let (label, color) = match row.success {
            Some(true) => (t("Succeeded"), theme::status_color(ui, Some(true))),
            Some(false) => (t("Failed"), ui.visuals().error_fg_color),
            None => (t("Unknown"), ui.visuals().warn_fg_color),
        };
        ui.colored_label(color, label);
    };
    let render_checks = |ui: &mut egui::Ui, row: &VacuumRow| {
        if let Some(check) = &row.quick_check {
            ui.add(egui::Label::new(format!("{}: {check}", t("Quick check"))).wrap());
        }
        if row.checkpoint_busy { ui.colored_label(ui.visuals().warn_fg_color, t("Checkpoint busy")); }
        if let Some(error) = &row.error {
            ui.add(egui::Label::new(error).wrap());
        }
    };
    if ui.available_width() >= 700.0 {
        egui::Grid::new("vacuum_results").striped(true).min_col_width(70.0).show(ui, |ui| {
            for label in ["Database", "Status", "Before", "After", "Freed"] { ui.strong(t(label)); }
            ui.end_row();
            for row in &report.rows {
                ui.vertical(|ui| { ui.set_max_width(230.0); render_name(ui, row); render_checks(ui, row); });
                render_status(ui, row);
                for bytes in [row.before, row.after, row.freed] { ui.label(vacuum_size(bytes)); }
                ui.end_row();
            }
        });
    } else {
        for row in &report.rows {
            ui.separator();
            ui.horizontal_wrapped(|ui| { render_name(ui, row); render_status(ui, row); });
            ui.horizontal_wrapped(|ui| {
                for (label, bytes) in [("Before", row.before), ("After", row.after), ("Freed", row.freed)] {
                    ui.label(format!("{}: {}", t(label), vacuum_size(bytes)));
                }
            });
            render_checks(ui, row);
        }
    }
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
    let counts = Filter::ALL.map(|filter| {
        let count = context.iter().filter(|entry| filter.matches(entry.outcome)).count();
        let color = match filter {
            Filter::All => ui.visuals().text_color(),
            Filter::Running => Outcome::Running.color(ui),
            Filter::Attention => ui.visuals().warn_fg_color,
            Filter::Completed => Outcome::Completed.color(ui),
        };
        (filter.label(locale), count as u64, color)
    });
    // The All selector is a total, not a fourth group.
    theme::distribution_track(ui, &counts[1..]);
    ui.horizontal_wrapped(|ui| {
        for (filter, (label, count, color)) in Filter::ALL.into_iter().zip(counts) {
            ui.selectable_value(
                &mut state.filter,
                filter,
                egui::RichText::new(format!("{label} ({count})")).color(color),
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
                let vacuum = completed.get(&entry.request_id).filter(|_| !running)
                    .and_then(|result| result.result.as_ref().ok())
                    .filter(|value| is_vacuum_result(&entry.label, value));
                ui.push_id(("activity_result", running, entry.request_id), |ui| {
                    theme::card(ui).inner_margin(12).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            if running {
                                ui.spinner();
                            }
                            let outcome = if vacuum.is_some() {
                                format!("{}: {}", translations::text(locale, "Command response"), entry.outcome.label(locale))
                            } else {
                                entry.outcome.label(locale).to_owned()
                            };
                            ui.colored_label(entry.outcome.color(ui), egui::RichText::new(outcome).strong());
                            ui.small(entry.scope_label(current_scope, locale));
                        });
                        let label = if vacuum.is_some() && entry.label == "Optimize offline databases" {
                            translations::text(locale, "Optimize offline databases")
                        } else { &entry.label };
                        ui.add(egui::Label::new(egui::RichText::new(label).strong()).wrap());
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
                            Outcome::Completed if entry.summary.is_none() && vacuum.is_none() => {
                                ui.small(translations::text(locale, "The operation reported success."));
                            }
                            Outcome::Failed if entry.summary.is_none() => {
                                ui.small(translations::text(locale, "The operation reported a failure. Inspect its details for the reason."));
                            }
                            _ => {}
                        }
                        if let Some(value) = vacuum {
                            render_vacuum_report(ui, locale, value);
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

fn preferences_id() -> egui::Id {
    egui::Id::unique("activity_center_preferences")
}

pub(super) fn open_all(ctx: &egui::Context, open: &mut bool) {
    // This explicit action promises the whole list, even after a filtered visit.
    // Ordinary status-bar opens continue to restore the previous filters.
    ctx.data_mut(|data| data.insert_temp(preferences_id(), State::default()));
    *open = true;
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
    let state_id = preferences_id();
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

    #[test]
    fn explicit_full_list_discards_previous_search_scope_and_outcome_filters() {
        let ctx = egui::Context::default();
        let filtered = State {
            query: "old query".into(),
            current_only: true,
            filter: Filter::Attention,
        };
        ctx.data_mut(|data| data.insert_temp(preferences_id(), filtered));
        let mut open = false;
        open_all(&ctx, &mut open);
        assert!(open);
        let shown = ctx.data_mut(|data| data.get_temp::<State>(preferences_id()).unwrap());
        assert!(!shown.is_filtered());
    }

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
    fn vacuum_results_preserve_unknown_sizes_and_sum_only_consistent_successes() {
        let response = json!({"success":true,"report":{"vacuum_results":[
            {"path":"C:\\fixture\\valid.sqlite3","success":true,"initial_size":3072,"final_size":2048,"freed_bytes":1024,"quick_check":"ok"},
            {"path":"/fixture/failed.sqlite3","success":false,"initial_size":100,"final_size":0,"freed_bytes":100,"error":"failure --token secret-marker"},
            {"path":"/fixture/unknown.sqlite3","success":"true","initial_size":-1,"final_size":"0","freed_bytes":25},
            {"success":true,"initial_size":10,"final_size":0,"freed_bytes":10},
            {"path":"/fixture/inconsistent.sqlite3","success":true,"initial_size":100,"final_size":90,"freed_bytes":100},
            {"path":"/fixture/grew.sqlite3","success":true,"initial_size":100,"final_size":150,"freed_bytes":0,"wal_checkpoint":{"busy":1}}
        ]}});
        let report = vacuum_report(&response).expect("wrapped CLI report");
        assert_eq!((report.reported, report.succeeded, report.failed, report.unknown), (6, 3, 1, 2));
        assert_eq!((report.freed_rows, report.freed_total), (2, Some(1024)));
        assert_eq!(report.rows[0].name, "valid.sqlite3");
        assert_eq!(report.rows[1].name, "failed.sqlite3");
        assert!(!report.rows[1].error.as_ref().unwrap().contains("secret-marker"));
        assert_eq!((report.rows[1].freed, report.rows[2].before, report.rows[2].after, report.rows[4].freed), (None, None, None, None));
        assert_eq!(report.rows[5].freed, Some(0));
        assert!(report.rows[5].checkpoint_busy);
        assert_eq!(vacuum_size(None), "-");
        assert_eq!(vacuum_size(Some(0)), "0 B");
        assert_eq!(vacuum_size(Some(1024)), "1.0 KiB");
        assert!(vacuum_report(&json!({"report":{}})).is_none());
        assert!(is_vacuum_result("Optimize offline databases", &json!({"report":{}})));
        assert!(!is_vacuum_result("Other operation", &json!({"report":{}})));
        let no_rows = vacuum_report(&json!({"report":{"vacuum_results":[]}})).unwrap();
        assert_eq!(no_rows.freed_total, None);
    }

    #[test]
    fn vacuum_result_table_is_bounded_and_reports_all_returned_rows() {
        let rows: Vec<_> = (0..MAX_VACUUM_ROWS + 4).map(|i| json!({"path":format!("/fixture/{i}.sqlite3"),"success":true,
            "initial_size":1,"final_size":0,"freed_bytes":1})).collect();
        let report = vacuum_report(&json!({"report":{"vacuum_results":rows}})).unwrap();
        assert_eq!(report.rows.len(), MAX_VACUUM_ROWS);
        assert_eq!(report.reported, MAX_VACUUM_ROWS + 4);
        assert_eq!(report.freed_total, Some((MAX_VACUUM_ROWS + 4) as u64));
    }

    #[test]
    fn vacuum_summary_is_visible_before_technical_details_in_both_locales() {
        for (locale, width, header, response_label, warning) in [
            (crate::settings::Locale::English, 440.0, "Database maintenance results", "Command response: Completed",
             "Some database outcomes failed or are unknown. The command response above is separate."),
            (crate::settings::Locale::Czech, 1000.0, "Výsledky údržby databází", "Výsledek příkazu: Dokončeno",
             "Některé databázové operace selhaly nebo jejich výsledek není znám. Výsledek příkazu výše je samostatný."),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let mut done = result(1, 1, Ok(json!({"success":true,"report":{"vacuum_results":[
                {"path":"/fixture/visible.sqlite3","success":true,"initial_size":2048,"final_size":1024,"freed_bytes":1024},
                {"path":"/fixture/failed.sqlite3","success":false}
            ]}})));
            done.label = "Optimize offline databases".into();
            let mut completed = BTreeMap::from([(1, done)]);
            let mut state = State::default();
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(width, 1200.0))),
                ..Default::default()
            }, |ui| render_entries(locale, ui, &mut state, &[], &mut completed, 1));
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
            for expected in [header, response_label, warning, "visible.sqlite3", "failed.sqlite3"] {
                assert!(labels.contains(&expected), "missing {expected}: {labels:?}");
            }
        }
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
