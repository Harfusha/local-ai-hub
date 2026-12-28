use super::super::*;
use std::time::{Duration, Instant};

#[path = "i18n/requests.rs"]
mod translations;

#[derive(Clone, Copy, PartialEq, Eq)]
enum RequestPanel {
    Filters,
    Options,
}

const REQUEST_SEARCH_DEBOUNCE: Duration = Duration::from_millis(250);

#[derive(Clone)]
struct PendingRequestSearch {
    scope_id: u64,
    view_id: u64,
    query: String,
    changed_at: Instant,
    dispatched_request: Option<u64>,
}

fn schedule_request_search(
    pending: &mut Option<PendingRequestSearch>,
    scope_id: u64,
    view_id: u64,
    query: &str,
    now: Instant,
) {
    *pending = Some(PendingRequestSearch {
        scope_id,
        view_id,
        query: query.to_owned(),
        changed_at: now,
        dispatched_request: None,
    });
}

fn request_search_dispatch_due(
    pending: &mut Option<PendingRequestSearch>,
    scope_id: u64,
    view_id: u64,
    query: &str,
    now: Instant,
) -> bool {
    let Some(search) = pending.as_ref() else {
        return false;
    };
    if search.scope_id != scope_id || search.view_id != view_id || search.query != query {
        *pending = None;
        return false;
    }
    search.dispatched_request.is_none()
        && now.duration_since(search.changed_at) >= REQUEST_SEARCH_DEBOUNCE
}

#[derive(Clone)]
struct RecoveryJournalActionDraft {
    view_id: u64,
    applied: String,
    value: String,
}

fn canonical_recovery_journal_action(value: &str) -> Option<&str> {
    // Match Python str.strip(), including the four additional C0 separators.
    let action = value.trim_matches(|ch: char| {
        ch.is_whitespace() || matches!(ch, '\u{001c}'..='\u{001f}')
    });
    (action.chars().count() <= 128 && !action.contains('\0')).then_some(action)
}

pub(crate) fn request_history_filter_count(
    fields: &records::RequestFields,
    search: &str,
    status: &str,
    action: &str,
    period: &str,
) -> usize {
    fields.active_count()
        + [
            !search.trim().is_empty(),
            status != "all",
            !action.trim().is_empty(),
            !period.trim().is_empty(),
        ]
        .into_iter()
        .filter(|active| *active)
        .count()
}

pub(crate) fn request_history_active_filter_label(
    locale: crate::settings::Locale,
    count: usize,
) -> String {
    format!("{}: {count}", translations::text(locale, "Active filters"))
}

fn async_job_scope_label(locale: crate::settings::Locale, repository: &str) -> String {
    let repository = repository.trim();
    if repository.is_empty() {
        translations::text(locale, "No repository selected").into()
    } else {
        format!(
            "{}: {repository}",
            translations::text(locale, "Inventory is limited to the selected repository")
        )
    }
}

fn async_job_time_label(
    locale: crate::settings::Locale,
    field: &str,
    label: &'static str,
    value: &serde_json::Value,
    now_epoch_seconds: Option<f64>,
) -> String {
    let relative = records::localized_relative_time(locale, field, value, now_epoch_seconds)
        .unwrap_or_else(|| records::display(value));
    let relative = if locale == crate::settings::Locale::Czech {
        relative.to_lowercase()
    } else {
        relative
    };
    format!("{}: {relative}", translations::text(locale, label))
}

pub(crate) fn known_request_action_label(
    locale: crate::settings::Locale,
    action: &str,
) -> Option<&'static str> {
    translations::known_request_action_label(locale, action)
}

fn endpoint_traffic_success_text(locale: crate::settings::Locale, item: &Value) -> String {
    let success = item["success_rate"].as_f64()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value));
    let unknown = records::endpoint_unknown_outcomes(item);
    let label = if unknown.is_some() { "known-outcome success" } else { "success" };
    let mut text = success.map_or_else(
        || translations::text(locale, "success unknown").into(),
        |value| format!("{} {value:.1}%", translations::text(locale, label)),
    );
    if let Some(unknown) = unknown {
        text.push_str(&format!(" · {unknown} {}", translations::text(locale, "unknown outcomes")));
    }
    text
}

fn render_endpoint_benchmark_group(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    latency_table: bool,
    heading: &'static str,
    empty: &'static str,
    rows: &[&Value],
) {
    let title_label = egui::Label::new(theme::title(translations::text(locale, heading), 15.0))
        .halign(egui::Align::Min);
    let title_response = ui.add(title_label);
    if latency_table {
        let explanation = translations::text(
            locale,
            "p95 is the time within which 95% of requests finished.",
        );
        let accessible_heading = format!("{} · {explanation}", translations::text(locale, heading));
        title_response
            .on_hover_text(explanation)
            .widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Label,
                    ui.is_enabled(),
                    accessible_heading.as_str(),
                )
            });
    }
    if rows.is_empty() {
        ui.weak(translations::text(locale, empty));
        return;
    }
    let width = ui.available_width().min(ui.clip_rect().width());
    let wide = width >= 360.0;
    let name_width = if wide {
        (width * 0.4).clamp(150.0, 180.0)
    } else {
        width
    };
    let measurement = |item: &Value| {
        if latency_table {
            item["p95_ms"].as_f64().filter(|ms| ms.is_finite() && *ms >= 0.0)
        } else {
            item["calls"].as_u64().map(|n| n as f64)
        }
    };
    let peak = rows.iter().filter_map(|row| measurement(row)).reduce(f64::max).filter(|n| *n > 0.0);
    for (index, item) in rows.iter().enumerate() {
        let kind = match item["type"].as_str() {
            Some("endpoint") => "HTTP",
            Some("mcp") => "MCP",
            _ => translations::text(locale, "Unknown type"),
        };
        let name = item["name"]
            .as_str()
            .unwrap_or_else(|| translations::text(locale, "Unnamed endpoint"));
        let name = format!("{kind} · {name}");
        let (main_value, supporting_value) = if latency_table {
            (
                format!("p95 {}", endpoint_latency_ms(locale, item, "p95_ms")),
                format!(
                    "p50 {} · p99 {}",
                    endpoint_latency_ms(locale, item, "p50_ms"),
                    endpoint_latency_ms(locale, item, "p99_ms"),
                ),
            )
        } else {
            let calls = item["calls"].as_u64().unwrap_or_default();
            let success_text = endpoint_traffic_success_text(locale, item);
            (
                format!("{calls} {}", translations::text(locale, "calls")),
                success_text,
            )
        };

        // add_sized centers short labels inside each cell. Anchor the two
        // columns at fixed starts so successive ranks can be scanned vertically.
        ui.scope(|ui| {
            ui.spacing_mut().item_spacing.y = 2.0;
            ui.spacing_mut().interact_size.y = 18.0;
            let name_span = if wide { name_width } else { width * 0.56 };
            let name_cell = |ui: &mut egui::Ui| {
                ui.set_width(name_span);
                ui.add(egui::Label::new(egui::RichText::new(&name).strong()).truncate())
                    .on_hover_text(&name);
                if let Some((observed, max)) = measurement(item).zip(peak) {
                    let color = theme::series_color(ui, if latency_table { 1 } else { 2 });
                    theme::progress_track(ui, (observed / max) as f32, name_span, color);
                }
            };
            ui.horizontal_top(|ui| {
                ui.allocate_ui_with_layout(
                    egui::vec2(name_span, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    name_cell,
                );
                ui.vertical(|ui| {
                    ui.add(egui::Label::new(egui::RichText::new(main_value).strong()).wrap());
                    if wide {
                        ui.small(&supporting_value);
                    }
                });
            });
            if !wide {
                ui.small(supporting_value);
            }
        });
        if index + 1 < rows.len() {
            ui.add_space(4.0);
        }
    }
}

fn request_action_counts(snapshot: &Value) -> (usize, BTreeMap<String, usize>) {
    let Some(table) = records::records("Requests", snapshot) else {
        return (0, BTreeMap::new());
    };
    let total = table.values.len();
    let counts = table
        .values
        .into_iter()
        .filter_map(|row| row.get("action").and_then(Value::as_str))
        .filter(|action| !action.is_empty())
        .fold(BTreeMap::new(), |mut counts, action| {
            *counts.entry(action.to_owned()).or_default() += 1;
            counts
        });
    (total, counts)
}

fn request_page_outcomes(snapshot: &Value) -> [u64; 3] {
    let mut counts = [0; 3];
    if let Some(table) = records::records("Requests", snapshot) {
        for row in table.values {
            counts[match records::request_outcome_label(row) {
                "Succeeded" => 0,
                "Failed" => 1,
                _ => 2,
            }] += 1;
        }
    }
    counts
}

fn request_page_summary(ui: &mut egui::Ui, locale: crate::settings::Locale, snapshot: &Value) {
    let [succeeded, failed, unknown] = request_page_outcomes(snapshot);
    let parts = [
        (translations::text(locale, "Completed"), succeeded, theme::status_color(ui, Some(true))),
        (translations::text(locale, "Failed"), failed, ui.visuals().error_fg_color),
        (translations::text(locale, "Unknown"), unknown, theme::muted(ui)),
    ];
    let width = ui.available_size_before_wrap().x;
    if width < 310.0 { return; }
    // Reserve the chart height in this horizontal row so its top aligns with the search field.
    ui.allocate_ui_with_layout(egui::vec2(width.min(395.0), 32.0),
        egui::Layout::top_down(egui::Align::Min), |ui| {
            ui.spacing_mut().interact_size.y = 18.0;
            ui.spacing_mut().item_spacing.y = 2.0;
            ui.horizontal_wrapped(|ui| {
                ui.small(match locale {
                    crate::settings::Locale::English => "Loaded page",
                    crate::settings::Locale::Czech => "Načtená stránka",
                });
                for &(label, count, color) in &parts {
                    if count > 0 {
                        ui.label(egui::RichText::new(format!("{label} {count}")).small().strong().color(color));
                    }
                }
            });
            theme::distribution_track(ui, &parts);
        });
}

fn request_action_label(locale: crate::settings::Locale, action: &str) -> String {
    translations::request_action_label(locale, action)
}

const TRACE_SEARCH_SCOPE_NOTICE: &str = "Filters, including the selected request ID, apply before paging.";
const TRACE_ACTION_FILTER_HELP: &str = "Action matches exactly; HTTP traces use the request path.";
const TRACE_ACCESS_POLICY: &str = "Full inputs and outputs are captured only when detailed telemetry is enabled. Stored details appear as recorded; local access only; separate local retention policy.";

fn trace_duration_range(ui: &mut egui::Ui, locale: crate::settings::Locale, items: &[Value]) {
    let measured = items.iter()
        .filter_map(|row| row["duration_ms"].as_f64())
        .filter(|ms| ms.is_finite() && *ms >= 0.0);
    let Some((low, high)) = measured.map(|ms| (ms, ms))
        .reduce(|(lo, hi), (ms, _)| (lo.min(ms), hi.max(ms))) else { return };
    if low == high { return; }
    let label = match locale {
        crate::settings::Locale::English => "Loaded times",
        crate::settings::Locale::Czech => "Časy na stránce",
    };
    let range = if low >= 1000.0 {
        format!("{:.1}–{:.1} s", low / 1000.0, high / 1000.0)
    } else {
        format!("{low:.0}–{high:.0} ms")
    };
    theme::badge(ui, &format!("{label} · {range}"), theme::series_color(ui, 2));
}

fn trace_content_label(field: &str, locale: crate::settings::Locale) -> &'static str {
    match field {
        "request" => translations::text(locale, "Request input"),
        "effective_payload" => translations::text(locale, "Effective input"),
        "output" => translations::text(locale, "Operation output"),
        "response" => translations::text(locale, "Response output"),
        _ if field.starts_with("event:") => translations::text(locale, "Event payload"),
        _ => translations::text(locale, "Unknown field"),
    }
}

fn endpoint_latency_ms(locale: crate::settings::Locale, item: &Value, key: &str) -> String {
    records::endpoint_latency_value(key, item).map_or_else(
        || translations::text(locale, "unknown").into(),
        |value| format!("{value} ms"),
    )
}

fn work_item_request(job: bool, id: &str, action: &str, answer: &str) -> Option<Value> {
    if id.trim().is_empty() || id.trim() != id || id.chars().count() > 200 {
        return None;
    }
    let mut args = json!({"id": id, "action": action});
    match (job, action) {
        (_, "status") | (true, "result") | (false, "get") => {}
        (_, "cancel") => args["confirmed"] = json!(true),
        (false, "continue") if !answer.trim().is_empty() => {
            args["answer"] = json!(answer);
            args["confirmed"] = json!(true);
        }
        _ => return None,
    }
    Some(request(if job { "async_job" } else { "work_order" }, args))
}

fn async_job_retry_request(job_id: &str, root: &str) -> Option<Value> {
    if root.trim().is_empty()
        || job_id.trim().is_empty() || job_id.trim() != job_id || job_id.chars().count() > 200
    {
        return None;
    }
    Some(request(
        "async_job",
        json!({"action":"retry","id":job_id,"root":root,"confirmed":true}),
    ))
}

fn work_order_status_label(locale: crate::settings::Locale, status: &str) -> &'static str {
    let label = match status {
        "" => "All states",
        "queued" => "Queued",
        "planning" => "Planning",
        "executing" => "In progress",
        "integrating" => "Integrating",
        "verifying" => "Verifying",
        "needs_agent" => "Needs an agent",
        "partial" => "Partial",
        "complete" => "Completed",
        "failed" => "Failed",
        "cancelled" => "Cancelled",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

fn endpoint_scope_label(locale: crate::settings::Locale, scope: &str) -> &str {
    match scope {
        "all" => translations::text(locale, "All"),
        "active" => translations::text(locale, "Active"),
        "unused" => translations::text(locale, "Unused"),
        "slow" => translations::text(locale, "Slow"),
        "failing" => translations::text(locale, "Failing"),
        _ => translations::text(locale, "Unknown"),
    }
}

fn endpoint_sort_label(locale: crate::settings::Locale, key: &str) -> String {
    if matches!(
        key,
        "name" | "type" | "calls" | "success_rate" | "p50_ms" | "p95_ms" | "p99_ms"
    ) {
        records::localized_column_label(locale, key)
    } else {
        translations::text(locale, "Unknown").into()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum EndpointSummaryAction {
    All,
    Active,
    Unused,
    Slow,
    Failing,
}

fn endpoint_count(snapshot: &Value, key: &str) -> Option<u64> {
    if snapshot["success"] == false
        || snapshot["available"] == false
        || snapshot["outcome_unknown"] == true
    {
        return None;
    }
    if key == "active_count" {
        return snapshot[key].as_u64().or_else(|| {
            snapshot["total_items"]
                .as_u64()?
                .checked_sub(snapshot["unused_count"].as_u64()?)
        });
    }
    snapshot[key].as_u64()
}

fn render_endpoint_summary(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
    all_projects: bool,
    selected_scope: &str,
    enabled: bool,
) -> Option<EndpointSummaryAction> {
    let Some(snapshot) = snapshot else {
        ui.weak(translations::text(locale, "Endpoint totals are loading."));
        return None;
    };
    if snapshot["success"] == false {
        ui.weak(translations::text(
            locale,
            "Endpoint totals could not be loaded.",
        ));
        return None;
    }
    if snapshot["available"] == false || snapshot["outcome_unknown"] == true {
        ui.weak(translations::text(
            locale,
            "Endpoint totals are unavailable.",
        ));
        return None;
    }
    let scope_label = translations::text(
        locale,
        if all_projects {
            "All projects"
        } else {
            "Current repository"
        },
    );
    let period_label = translations::text(
        locale,
        if snapshot["window"] == "stored_since_reset" {
            "Stored since reset"
        } else {
            "Count window unavailable"
        },
    );
    let monitoring_note = translations::text(locale, "Counts include manual reads.");
    let missing_counts = ["total_items", "active_count", "failing_count", "slow_count", "unused_count"]
        .iter().all(|key| endpoint_count(snapshot, key).is_none());
    let scope_period = ui.horizontal_wrapped(|ui| {
        ui.strong(scope_label);
        ui.weak("·");
        ui.label(period_label);
        ui.weak("·");
        ui.label(monitoring_note);
        if missing_counts {
            ui.weak(translations::text(locale, "Endpoint totals are unavailable."));
        }
    });
    scope_period.response.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::Label,
            true,
            format!(
                "{} · {scope_label} · {period_label} · {monitoring_note}",
                translations::text(locale, "Endpoint totals")
            ),
        )
    });

    let mut selected = None;
    ui.horizontal_wrapped(|ui| {
        ui.spacing_mut().item_spacing.x = 4.0;
        for (action, scope, key) in [
            (EndpointSummaryAction::All, "all", "total_items"),
            (EndpointSummaryAction::Active, "active", "active_count"),
            (EndpointSummaryAction::Failing, "failing", "failing_count"),
            (EndpointSummaryAction::Slow, "slow", "slow_count"),
            (EndpointSummaryAction::Unused, "unused", "unused_count"),
        ] {
            let label = endpoint_scope_label(locale, scope);
            let title = match endpoint_count(snapshot, key) {
                Some(count) => format!("{label} · {count}"),
                None if missing_counts => label.to_owned(),
                None => format!("{label} · {}", translations::text(locale, "Unavailable")),
            };
            let response = ui.add_enabled(
                enabled,
                egui::Button::new(title).selected(selected_scope == scope),
            );
            // Slow and failing can overlap. Compare each filter to the full inventory.
            if let (Some(n), Some(total)) = (endpoint_count(snapshot, key), endpoint_count(snapshot, "total_items")) {
                if total > 0 && n <= total && scope != "all" {
                    let color = match scope {
                        "failing" => ui.visuals().error_fg_color,
                        "slow" => ui.visuals().warn_fg_color,
                        "unused" => theme::muted(ui),
                        _ => theme::accent(ui),
                    };
                    let rect = response.rect.shrink2(egui::vec2(6.0, 2.0));
                    let start = rect.left_bottom();
                    let ratio = n as f64 / total as f64;
                    response.clone().on_hover_text(format!("{label} · {n} / {total}  ({:.1}%)", ratio * 100.0));
                    let width = rect.width() * ratio as f32;
                    if width > 0.0 {
                        ui.painter().line_segment([start, start + egui::vec2(width, 0.0)],
                            egui::Stroke::new(2.0, color));
                    }
                }
            }
            if response.clicked() {
                selected = Some(action);
            }
        }
    });
    selected
}

fn apply_endpoint_summary_action(
    action: EndpointSummaryAction,
    scope: &mut String,
    sort: &mut String,
    descending: &mut bool,
) {
    match action {
        EndpointSummaryAction::All | EndpointSummaryAction::Active => {
            *scope = if action == EndpointSummaryAction::Active { "active" } else { "all" }.into();
            *sort = "calls".into();
            *descending = true;
        }
        EndpointSummaryAction::Unused => {
            *scope = "unused".into();
            *sort = "calls".into();
            *descending = true;
        }
        EndpointSummaryAction::Slow => {
            *scope = "slow".into();
            *sort = "p95_ms".into();
            *descending = true;
        }
        EndpointSummaryAction::Failing => {
            *scope = "failing".into();
            *sort = "success_rate".into();
            *descending = false;
        }
    }
}

fn request_state_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "done" | "complete" | "completed" | "Succeeded" => theme::status_color(ui, Some(true)),
        "running" | "executing" | "integrating" | "verifying" | "planning" => theme::accent(ui),
        "failed" | "Failed" | "Error" => ui.visuals().error_fg_color,
        "cancelled" | "expired" | "outcome_unknown" | "Outcome unknown" | "needs_agent" => {
            ui.visuals().warn_fg_color
        }
        _ => theme::muted(ui),
    }
}

fn retained_result_outcome(result: &Result<Value, String>) -> &'static str {
    match result {
        result if result_outcome_unknown(result) => "Outcome unknown",
        Ok(value) if value["success"] == true => "Succeeded",
        Ok(value) if value["success"] == false => "Failed",
        Ok(_) => "Response received",
        Err(_) => "Error",
    }
}

#[cfg(test)]
fn retained_result_summary(result: &Result<Value, String>) -> String {
    retained_result_summary_locale(result, crate::settings::Locale::English)
}

fn model_admission_message(value: &Value) -> Option<&'static str> {
    if value["operation_not_started"] != true {
        return None;
    }
    match value["error_code"].as_str()? {
        "basalt_model_pack_missing" => Some("Model not started. The configured Basalt model pack is missing."),
        "basalt_executable_missing" => Some("Model not started. The configured Basalt executable is missing."),
        "basalt_python_missing" => Some("Model not started. The configured Basalt Python executable is missing."),
        "basalt_model_files_unavailable" => Some("Model not started. The configured Basalt files are unavailable."),
        "basalt_native_identity_unverified" | "basalt_experimental_identity_missing" =>
            Some("Model not started. The configured Basalt identity could not be verified."),
        "model_retired_on_host" | "model_retired" => Some("Model not started. This model is retired on this host."),
        _ => None,
    }
}

fn retained_result_summary_locale(
    result: &Result<Value, String>,
    locale: crate::settings::Locale,
) -> String {
    match result {
        result if result_outcome_unknown(result) => translations::text(
            locale,
            "The operation outcome could not be confirmed. Refresh to verify its current state.",
        )
        .into(),
        Err(_) => translations::text(
            locale,
            "The operation failed. Refresh to retry or verify its current state.",
        )
        .into(),
        Ok(value) if value["success"] == false && model_admission_message(value).is_some() => {
            translations::text(locale, model_admission_message(value).unwrap()).into()
        }
        Ok(value) if value["success"] == false => translations::text(
            locale,
            "The service reported a failure. Refresh to inspect the current state.",
        )
        .into(),
        Ok(value) => {
            for key in ["total", "count", "created", "updated"] {
                if let Some(count) = value.get(key).and_then(Value::as_u64) {
                    return format!("{key}: {count}");
                }
            }
            translations::text(
                locale,
                "Response received. No additional safe summary is available.",
            )
            .into()
        }
    }
}

impl Desktop {
    fn fence_request_search_read(&mut self) {
        // Retained rows are useful while typing, but their cursor is not
        // authority for the latest search (including A → B → A).
        self.request_history_page_authority = None;
        // Reserve a newer read identity so an older query cannot win during debounce.
        self.next_request_id = self.next_request_id.wrapping_add(1);
        self.latest_view_read = Some((self.scope_id, self.view_id, self.next_request_id));
    }

    pub(crate) fn submit_request_history_refresh(&mut self, ctx: &egui::Context, payload: Value) {
        let pending_id = egui::Id::unique(("request_history_search_debounce", self.scope_id));
        let pending = ctx.data_mut(|data| {
            let pending = data.get_temp::<PendingRequestSearch>(pending_id).filter(|search| {
                search.scope_id == self.scope_id
                    && search.view_id == self.view_id
                    && search.query == self.filter.trim()
            });
            if pending.is_none() {
                data.remove::<PendingRequestSearch>(pending_id);
            }
            pending
        });
        if pending.as_ref().is_some_and(|search| search.dispatched_request.is_none()) {
            let (key, mutating) = request_operation_key(&payload);
            // An earlier A read can still be in flight after A → B → A. It
            // has lost result ownership; wait for its exact key to retire
            // rather than dropping the latest, independently requested A.
            if !self.can_edit_context()
                || self.operation_conflicts_in_scope(&key, mutating, &self.repo)
            {
                return;
            }
        }
        let previous_request_id = self.next_request_id;
        self.submit(ctx, "Requests".into(), payload);
        if self.next_request_id != previous_request_id {
            self.request_history_page_authority = None;
            if let Some(mut pending) = pending {
                pending.dispatched_request = Some(self.next_request_id);
                ctx.data_mut(|data| data.insert_temp(pending_id, pending));
            }
        }
    }

    fn request_history_page_is_current(&self) -> bool {
        self.snapshot_view == "Requests"
            && self.response_error.is_none()
            && !self.current_read_is_pending()
            && self.request_history_page_authority.as_ref().is_some_and(|authority| {
                authority.matches(self.telemetry_before, self.telemetry_limit, &self.filter)
            })
    }

    pub(crate) fn reset_request_history_controls(&mut self, ctx: &egui::Context) {
        let page_changed = self.telemetry_before != 0 || !self.telemetry_page_back.is_empty();
        let filters_changed = request_history_filter_count(
            &self.request_fields,
            &self.filter,
            &self.request_status,
            &self.request_action,
            &self.request_period,
        ) > 0;
        let pending_id = egui::Id::unique(("request_history_search_debounce", self.scope_id));
        ctx.data_mut(|data| data.remove::<PendingRequestSearch>(pending_id));
        self.reset_request_filters();
        if page_changed || filters_changed {
            self.fence_request_search_read();
            ctx.data_mut(|data| {
                data.insert_temp(
                    pending_id,
                    PendingRequestSearch {
                        scope_id: self.scope_id,
                        view_id: self.view_id,
                        query: String::new(),
                        changed_at: Instant::now(),
                        dispatched_request: None,
                    },
                );
            });
            self.refresh(ctx);
        } else {
            self.refilter();
        }
    }

    pub(crate) fn request_action_title(&self, action: &str) -> String {
        translations::known_request_action_label(self.locale, action)
            .unwrap_or_else(|| {
                let fallback = if action.trim().is_empty() {
                    "Request"
                } else {
                    "Other action"
                };
                translations::text(self.locale, fallback)
            })
            .to_owned()
    }

    fn render_retained_results(&mut self, ui: &mut egui::Ui) {
        if self.background_results.is_empty() {
            return;
        }
        if self.background_results.len() > 8 {
            let all = translations::text(self.locale, "Open all results ({})")
                .replace("{}", &self.background_results.len().to_string());
            ui.horizontal_wrapped(|ui| {
                if ui.button(all).clicked() {
                    crate::activity_center::open_all(ui.ctx(), &mut self.shell.results_open);
                }
                ui.small(translations::text(
                    self.locale,
                    "Preview: up to eight results, problems first.",
                ));
            });
        }
        let title = translations::text(self.locale, "Retained background results ({})")
            .replace("{}", &self.background_results.len().to_string());
        if self.background_results.values().all(|result| {
            retained_result_outcome(&result.result) == "Succeeded"
        }) {
            egui::CollapsingHeader::new(title)
                .id_salt("retained_successes")
                .show(ui, |ui| self.retained_result_rows(ui));
        } else {
            ui.strong(title);
            self.retained_result_rows(ui);
        }
    }

    fn retained_result_rows(&self, ui: &mut egui::Ui) {
        let newest_first = self.background_results.values().rev();
        let problems = newest_first
            .clone()
            .filter(|result| retained_result_outcome(&result.result) != "Succeeded");
        let successes = newest_first
            .filter(|result| retained_result_outcome(&result.result) == "Succeeded");
        for result in problems.chain(successes).take(8) {
            let outcome = retained_result_outcome(&result.result);
            let scope = if result.scope_id != self.scope_id {
                translations::text(self.locale, "previous repository scope")
            } else if result.view_id == self.view_id {
                translations::text(self.locale, "current view")
            } else {
                translations::text(self.locale, "previous view")
            };
            theme::card(ui).inner_margin(12).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.strong(&result.label);
                    theme::badge(
                        ui,
                        translations::text(self.locale, outcome),
                        request_state_color(ui, outcome),
                    );
                    ui.small(scope);
                });
                ui.add(
                    egui::Label::new(retained_result_summary_locale(
                        &result.result,
                        self.locale,
                    ))
                    .wrap(),
                );
            });
        }
        ui.add_space(12.0);
    }

    pub(super) fn select_endpoint_group(&mut self, action: EndpointSummaryAction) {
        self.filter.clear();
        self.endpoint_type = "all".into();
        apply_endpoint_summary_action(
            action,
            &mut self.endpoint_scope,
            &mut self.endpoint_sort,
            &mut self.endpoint_desc,
        );
    }

    pub(crate) fn endpoint_rankings_id(scope_id: u64, scope: &str) -> egui::Id {
        egui::Id::unique(("endpoint_rankings", scope_id, scope))
    }

    pub(super) fn open_endpoint_group(&mut self, ctx: &egui::Context, action: EndpointSummaryAction) {
        let (page, view) = view_destination("Endpoint analytics").expect("Endpoint analytics");
        self.open_destination(ctx, page, view);
        if self.current() == "Endpoint analytics" {
            self.select_endpoint_group(action);
            ctx.data_mut(|data| {
                data.insert_temp(
                    Self::endpoint_rankings_id(self.scope_id, &self.endpoint_scope),
                    false,
                )
            });
        }
    }

    pub(crate) fn render_endpoint_benchmarks(&self, ui: &mut egui::Ui) {
        let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|snapshot| {
                self.snapshot_view == "Endpoint analytics"
                    && snapshot["success"] != false
                    && snapshot["outcome_unknown"] != true
                    && records::records("Endpoint analytics", snapshot)
                        .is_some_and(|table| table.present)
            })
        else {
            return;
        };
        let latency = records::endpoint_latency_rows(
            snapshot,
            &self.endpoint_type,
            &self.endpoint_scope,
            &self.filter,
        );
        let traffic = records::endpoint_traffic_rows(
            snapshot,
            &self.endpoint_type,
            &self.endpoint_scope,
            &self.filter,
        );
        ui.separator();
        if ui.available_width() >= 560.0 {
            ui.columns(2, |columns| {
                render_endpoint_benchmark_group(
                    &mut columns[0],
                    self.locale,
                    true,
                    "Latency · highest p95",
                    "No endpoints in this scope with measured p95 latency.",
                    &latency,
                );
                render_endpoint_benchmark_group(
                    &mut columns[1],
                    self.locale,
                    false,
                    "Traffic · most calls",
                    "No endpoints in this scope with measured calls.",
                    &traffic,
                );
            });
        } else {
            render_endpoint_benchmark_group(
                ui,
                self.locale,
                true,
                "Latency · highest p95",
                "No endpoints in this scope with measured p95 latency.",
                &latency,
            );
            ui.add_space(6.0);
            render_endpoint_benchmark_group(
                ui,
                self.locale,
                false,
                "Traffic · most calls",
                "No endpoints in this scope with measured calls.",
                &traffic,
            );
        }
    }

    pub(super) fn requests(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.render_retained_results(ui);
        if self.current() == "Recovery journal" {
            ui.small(translations::text(
                self.locale,
                "Retained request metadata. Request payloads and response bodies are never listed.",
            ));
            let previous_state = self.recovery_journal_state.clone();
            let previous_action = self.recovery_journal_action.clone();
            let previous_period = self.recovery_journal_since_seconds;
            let draft_id = egui::Id::unique(("recovery_journal_action_draft", self.scope_id));
            let mut draft = ctx.data(|data| data.get_temp::<RecoveryJournalActionDraft>(draft_id))
                .filter(|draft| draft.view_id == self.view_id && draft.applied == self.recovery_journal_action)
                .unwrap_or_else(|| RecoveryJournalActionDraft {
                    view_id: self.view_id,
                    applied: self.recovery_journal_action.clone(),
                    value: self.recovery_journal_action.clone(),
                });
            let can_read = self.can_edit_context()
                && !self.operations.iter().any(|operation| {
                    operation.scope_id == self.scope_id
                        && operation.key.starts_with("recovery_journal_inventory:")
                });
            let mut apply_action = false;
            ui.horizontal_wrapped(|ui| {
                ui.add_enabled_ui(can_read, |ui| {
                    egui::ComboBox::from_label(translations::text(
                        self.locale,
                        "Recovery journal state",
                    ))
                    .selected_text(if self.recovery_journal_state.is_empty() {
                        translations::text(self.locale, "All states")
                    } else {
                        &self.recovery_journal_state
                    })
                    .show_ui(ui, |ui| {
                        for state in ["", "running", "done", "failed", "abandoned"] {
                            ui.selectable_value(
                                &mut self.recovery_journal_state,
                                state.into(),
                                if state.is_empty() {
                                    translations::text(self.locale, "All states")
                                } else {
                                    state
                                },
                            );
                        }
                    });
                });
                let label = ui.label(translations::text(self.locale, "Exact action"));
                let input_id = egui::Id::unique(("recovery_journal_action_input", self.scope_id));
                let enter_pressed = ctx.memory(|memory| memory.has_focus(input_id))
                    && ui.input(|input| input.key_pressed(egui::Key::Enter));
                ui.add(
                    egui::TextEdit::singleline(&mut draft.value)
                        .id(input_id)
                        .char_limit(128)
                        .hint_text(translations::text(self.locale, "Exact action")),
                )
                .labelled_by(label.id);
                let changed = draft.value != self.recovery_journal_action;
                let can_apply = can_read && changed
                    && canonical_recovery_journal_action(&draft.value).is_some();
                apply_action = ui.add_enabled(
                    can_apply,
                    egui::Button::new(translations::text(self.locale, "Apply action filter")),
                ).clicked()
                    || (can_apply && enter_pressed);
                if ui.add_enabled(
                    can_read && (!draft.value.is_empty() || !self.recovery_journal_action.is_empty()),
                    egui::Button::new(translations::text(self.locale, "Clear action filter")),
                ).clicked() {
                    draft.value.clear();
                    apply_action = true;
                }
                ui.add_enabled_ui(can_read, |ui| {
                    egui::ComboBox::from_label(translations::text(
                        self.locale,
                        "Recovery journal period",
                    ))
                    .selected_text(match self.recovery_journal_since_seconds {
                        3600 => translations::text(self.locale, "Last hour"),
                        86400 => translations::text(self.locale, "Last 24 hours"),
                        604800 => translations::text(self.locale, "Last 7 days"),
                        2592000 => translations::text(self.locale, "Last 30 days"),
                        _ => translations::text(self.locale, "All time"),
                    })
                    .show_ui(ui, |ui| {
                        for (seconds, label) in [
                            (0, translations::text(self.locale, "All time")),
                            (3600, translations::text(self.locale, "Last hour")),
                            (86400, translations::text(self.locale, "Last 24 hours")),
                            (604800, translations::text(self.locale, "Last 7 days")),
                            (2592000, translations::text(self.locale, "Last 30 days")),
                        ] {
                            ui.selectable_value(
                                &mut self.recovery_journal_since_seconds,
                                seconds,
                                label,
                            );
                        }
                    });
                });
            });
            if apply_action {
                if let Some(action) = canonical_recovery_journal_action(&draft.value) {
                    self.recovery_journal_action = action.to_owned();
                    draft.applied.clone_from(&self.recovery_journal_action);
                    draft.value.clone_from(&self.recovery_journal_action);
                }
            }
            if draft.value != self.recovery_journal_action {
                ui.small(format!("{} {}",
                    translations::text(self.locale, "Action filter not applied. Current query:"),
                    if self.recovery_journal_action.is_empty() {
                        translations::text(self.locale, "All actions")
                    } else {
                        &self.recovery_journal_action
                    },
                ));
                if canonical_recovery_journal_action(&draft.value).is_none() {
                    ui.small(translations::text(self.locale, "Enter a valid exact action (up to 128 characters)."));
                }
            }
            ctx.data_mut(|data| data.insert_temp(draft_id, draft));
            ui.horizontal_wrapped(|ui| {
                let next = self
                    .snapshot
                    .as_ref()
                    .filter(|snapshot| self.snapshot_view == "Recovery journal"
                        && snapshot["success"] == true
                        && snapshot["offset"].as_i64() == Some(self.recovery_journal_offset)
                        && snapshot["has_more"] == true)
                    .and_then(|snapshot| snapshot["next_offset"].as_i64())
                    .filter(|offset| *offset > self.recovery_journal_offset && *offset <= i32::MAX as i64);
                let newer = ui
                    .add_enabled(
                        can_read && self.recovery_journal_offset > 0,
                        egui::Button::new(translations::text(self.locale, "Newer requests")),
                    )
                    .clicked();
                let older = ui
                    .add_enabled(
                        can_read && next.is_some(),
                        egui::Button::new(translations::text(self.locale, "Older requests")),
                    )
                    .clicked();
                if previous_state != self.recovery_journal_state
                    || previous_action != self.recovery_journal_action
                    || previous_period != self.recovery_journal_since_seconds
                {
                    self.recovery_journal_offset = 0;
                    self.clear_response();
                    self.refresh(ctx);
                } else if newer {
                    self.recovery_journal_offset =
                        (self.recovery_journal_offset - self.recovery_journal_limit).max(0);
                    self.clear_response();
                    self.refresh(ctx);
                } else if older {
                    self.recovery_journal_offset = next.expect("enabled only with next offset");
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
        }
        if self.current() == "Requests" {
            if self.snapshot_view == "Requests"
                && self
                    .snapshot
                    .as_ref()
                    .is_some_and(|snapshot| snapshot["enabled"] == false)
            {
                let mut open_settings = false;
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "Request history is off."));
                    open_settings = theme::quiet_button(
                        ui,
                        translations::text(self.locale, "Open telemetry settings"),
                    )
                    .clicked();
                });
                ui.small(translations::text(
                    self.locale,
                    "Request history can contain sensitive data. Review recording settings before enabling it.",
                ));
                if open_settings {
                    self.open_telemetry_settings(ctx);
                    return;
                }
                if self.snapshot.as_ref().map(request_action_counts).unwrap_or_default().0 == 0 {
                    return;
                }
            }
            let active_filter_count = request_history_filter_count(
                &self.request_fields,
                &self.filter,
                &self.request_status,
                &self.request_action,
                &self.request_period,
            );
            let (request_count, action_counts) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Requests")
                .map(request_action_counts)
                .unwrap_or_default();
            let reset_with_loaded_count = !self.raw_view && ui.available_width() < 640.0;
            let can_reset_request_filters = active_filter_count > 0
                || self.telemetry_before != 0
                || !self.telemetry_page_back.is_empty();
            let mut action_choice_selected = false;
            let mut status_choice_selected = false;
            let mut period_choice_selected = false;
            ui.horizontal_wrapped(|ui| {
                ui.spacing_mut().item_spacing.x = 4.0;
                ui.spacing_mut().button_padding.x = 5.0;
                ui.selectable_value(
                    &mut self.request_status,
                    "all".into(),
                    translations::text(self.locale, "All"),
                );
                ui.selectable_value(
                    &mut self.request_status,
                    "failed".into(),
                    translations::text(self.locale, "Failures"),
                );
                let action_name = translations::text(self.locale, "Actions on this page");
                let action_value = if self.request_action.is_empty() {
                        format!(
                            "{} ({request_count})",
                            translations::text(self.locale, "All actions")
                        )
                    } else {
                        request_action_label(self.locale, &self.request_action)
                    };
                let action_control = egui::ComboBox::from_id_salt(("request_action_filter", self.scope_id))
                    .selected_text(action_value.clone())
                    .show_ui(ui, |ui| {
                        let all_actions = ui.selectable_value(
                            &mut self.request_action,
                            String::new(),
                            format!(
                                "{} ({request_count})",
                                translations::text(self.locale, "All actions")
                            ),
                        );
                        if all_actions.clicked() {
                            action_choice_selected = true;
                            ui.close();
                        }
                        for (action, count) in &action_counts {
                            let option = ui.selectable_value(
                                &mut self.request_action,
                                action.clone(),
                                format!("{} ({count})", request_action_label(self.locale, action)),
                            );
                            if option.clicked() {
                                action_choice_selected = true;
                                ui.close();
                            }
                        }
                    })
                    .response
                    .on_hover_text(action_name);
                action_control.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::ComboBox,
                        ui.is_enabled(),
                        format!("{action_name}: {action_value}"),
                    )
                });
                if action_choice_selected {
                    // Closing an action option can drop keyboard focus. Keep
                    // the next Tab on the adjacent HTTP status selector.
                    action_control.request_focus();
                }
                let status_name = translations::text(self.locale, "Request status");
                let status_value = match self.request_status.as_str() {
                    "outcome_unknown" => translations::text(self.locale, "Outcome unknown").to_owned(),
                    "all" => translations::text(self.locale, "All HTTP statuses").to_owned(),
                    "failed" => translations::text(self.locale, "Failures").to_owned(),
                    "2xx" | "4xx" | "5xx" => self.request_status.clone(),
                    _ => translations::text(self.locale, "Other statuses").to_owned(),
                };
                let status_control = egui::ComboBox::from_id_salt(("request_status", self.scope_id))
                    .selected_text(status_value.clone())
                    .show_ui(ui, |ui| {
                        let all_statuses = ui.selectable_value(
                            &mut self.request_status,
                            "all".into(),
                            translations::text(self.locale, "All HTTP statuses"),
                        );
                        if all_statuses.clicked() {
                            status_choice_selected = true;
                            ui.close();
                        }
                        for status in ["failed", "outcome_unknown", "2xx", "4xx", "5xx"] {
                            let option = ui.selectable_value(
                                &mut self.request_status,
                                status.into(),
                                match status {
                                    "failed" => translations::text(self.locale, "Failures"),
                                    "outcome_unknown" => translations::text(self.locale, "Outcome unknown"),
                                    _ => status,
                                },
                            );
                            if option.clicked() {
                                status_choice_selected = true;
                                ui.close();
                            }
                        }
                    })
                    .response
                    .on_hover_text(status_name);
                status_control.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::ComboBox,
                        ui.is_enabled(),
                        format!("{status_name}: {status_value}"),
                    )
                });
                if status_choice_selected {
                    status_control.request_focus();
                }
                let period_name = translations::text(self.locale, "Time period");
                let period_value = translations::text(
                        self.locale,
                        records::request_period_label(&self.request_period),
                    );
                let period_control = egui::ComboBox::from_id_salt(("request_period", self.scope_id))
                    .selected_text(period_value)
                    .show_ui(ui, |ui| {
                        for (period, label) in records::REQUEST_PERIODS {
                            let option = ui.selectable_value(
                                &mut self.request_period,
                                period.into(),
                                translations::text(self.locale, label),
                            );
                            if option.clicked() {
                                period_choice_selected = true;
                                ui.close();
                            }
                        }
                    })
                    .response
                    .on_hover_text(period_name);
                period_control.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::ComboBox,
                        ui.is_enabled(),
                        format!("{period_name}: {period_value}"),
                    )
                });
                if period_choice_selected {
                    period_control.request_focus();
                }
                if !reset_with_loaded_count && can_reset_request_filters {
                    let reset = ui.button(translations::text(self.locale, "Reset filters"));
                    reset.widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Button,
                            ui.is_enabled(),
                            translations::text(self.locale, "Reset filters"),
                        )
                    });
                    if reset.clicked() {
                        self.reset_request_history_controls(ctx);
                    }
                }
            });
            let previous = self.telemetry_limit;
            let filter_count = self.request_fields.active_count();
            let filter_title = translations::text(self.locale, "Model, project, agent and route");
            let filter_title = if filter_count == 0 {
                filter_title.to_owned()
            } else {
                format!("{filter_title} ({filter_count})")
            };
            let filter_visible_title = translations::text(self.locale, "More filters");
            let filter_visible_title = if filter_count == 0 {
                filter_visible_title.to_owned()
            } else {
                format!("{filter_visible_title} ({filter_count})")
            };
            let panel_id = egui::Id::unique(("request_history_panel", self.scope_id));
            let mut active = ui.data(|data| data.get_temp::<RequestPanel>(panel_id));
            ui.horizontal_wrapped(|ui| {
                if !self.raw_view {
                    let search_name = translations::text(self.locale, "Search requests");
                    let search_label = ui
                        .label(translations::text(self.locale, "Search"))
                        .on_hover_text(search_name);
                    search_label.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), search_name)
                    });
                    let search_id = egui::Id::unique(("request_history_search", self.scope_id));
                    let response = ui
                        .add(
                            egui::TextEdit::singleline(&mut self.filter)
                                .id(search_id)
                                .char_limit(200)
                                .hint_text(translations::text(
                                    self.locale,
                                    "Search retained requests by ID, route, model, project, agent, or error…",
                                ))
                                .desired_width(240.0),
                        )
                        .labelled_by(search_label.id);
                    if self.can_edit_context()
                        && ctx.input_mut(|input| {
                            input.consume_key(egui::Modifiers::COMMAND, egui::Key::F)
                        })
                    {
                        response.request_focus();
                    }
                    if response.changed() {
                        self.refilter();
                        self.reset_telemetry_paging();
                        self.fence_request_search_read();
                        let pending_id = egui::Id::unique((
                            "request_history_search_debounce",
                            self.scope_id,
                        ));
                        ctx.data_mut(|data| {
                            let mut pending = data.get_temp::<PendingRequestSearch>(pending_id);
                            schedule_request_search(
                                &mut pending,
                                self.scope_id,
                                self.view_id,
                                self.filter.trim(),
                                Instant::now(),
                            );
                            data.insert_temp(
                                pending_id,
                                pending.expect("search scheduler creates pending state"),
                            );
                        });
                        ctx.request_repaint_after(REQUEST_SEARCH_DEBOUNCE);
                    }
                    let pending_id = egui::Id::unique((
                        "request_history_search_debounce",
                        self.scope_id,
                    ));
                    let now = Instant::now();
                    let dispatch_search = ctx.data_mut(|data| {
                        let mut pending = data.get_temp::<PendingRequestSearch>(pending_id);
                        if pending.as_ref().is_some_and(|search| {
                            search.dispatched_request.is_some_and(|request| {
                                !self.operations.iter().any(|operation| operation.request_id == request)
                            })
                        }) {
                            pending = None;
                        }
                        let dispatch = request_search_dispatch_due(
                            &mut pending,
                            self.scope_id,
                            self.view_id,
                            self.filter.trim(),
                            now,
                        );
                        if let Some(pending) = pending {
                            data.insert_temp(pending_id, pending);
                        } else {
                            data.remove::<PendingRequestSearch>(pending_id);
                        }
                        dispatch
                    });
                    if dispatch_search {
                        self.refresh(ctx);
                    }
                    let search_pending = ctx.data(|data| {
                        data.get_temp::<PendingRequestSearch>(pending_id).is_some()
                    });
                    if search_pending {
                        ui.small(translations::text(
                            self.locale,
                            "Updating search across retained history…",
                        ));
                    }
                }
                for (panel, label, full_label) in [
                    (
                        RequestPanel::Filters,
                        filter_visible_title.as_str(),
                        filter_title.as_str(),
                    ),
                    (
                        RequestPanel::Options,
                        translations::text(self.locale, "Sort & page"),
                        translations::text(self.locale, "Sorting, page size and ID"),
                    ),
                ] {
                    let response = ui.add(egui::Button::new(label).selected(active == Some(panel)));
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), full_label)
                    });
                    if response.on_hover_text(full_label).clicked() {
                        active = (active != Some(panel)).then_some(panel);
                        ui.data_mut(|data| match active {
                            Some(value) => { data.insert_temp(panel_id, value); }
                            None => data.remove::<RequestPanel>(panel_id),
                        });
                    }
                }
                if request_count > 1 && !self.raw_view && ui.available_size_before_wrap().x >= 310.0 {
                    if let Some(snapshot) = self.snapshot.as_ref() {
                        request_page_summary(ui, self.locale, snapshot);
                    }
                }
            });
            if !self.raw_view {
                ui.add(
                    egui::Label::new(egui::RichText::new(translations::text(
                        self.locale,
                        "Search covers retained history; other filters apply to the loaded page.",
                    )).small().color(theme::muted(ui)))
                    .wrap(),
                );
            }
            if active == Some(RequestPanel::Filters) {
                let fields = &mut self.request_fields;
                let columns = if ui.available_width() >= 760.0 {
                    4
                } else if ui.available_width() >= 400.0 {
                    2
                } else {
                    1
                };
                let mut inputs = [
                    ("Model contains", &mut fields.model),
                    ("Project or path contains", &mut fields.project),
                    ("Agent contains", &mut fields.agent),
                    ("Route or action contains", &mut fields.route),
                ];
                for row in inputs.chunks_mut(columns) {
                    ui.columns(columns, |cells| {
                        for (cell, (key, term)) in cells.iter_mut().zip(row) {
                            cell.spacing_mut().item_spacing.y = 3.0;
                            let label = cell.small(translations::text(self.locale, key));
                            cell.add(egui::TextEdit::singleline(*term).desired_width(cell.available_width()))
                                .labelled_by(label.id);
                        }
                    });
                }
            } else if active == Some(RequestPanel::Options) {
                if !self.shell.expanded_actions
                    && ui.small_button(translations::text(self.locale, "Expand workspace")).clicked()
                {
                    self.shell.expanded_actions = true;
                }
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_label(translations::text(self.locale, "Request sort"))
                        .selected_text(records::localized_column_label(
                            self.locale,
                            &self.request_sort,
                        ))
                        .show_ui(ui, |ui| {
                            for key in ["created_at", "duration_ms", "status_code", "action"] {
                                ui.selectable_value(
                                    &mut self.request_sort,
                                    key.into(),
                                    records::localized_column_label(self.locale, key),
                                );
                            }
                        });
                    ui.checkbox(
                        &mut self.request_desc,
                        translations::text(self.locale, "Descending"),
                    );
                    egui::ComboBox::from_label(translations::text(self.locale, "Request page size"))
                        .selected_text(format!(
                            "{} {}",
                            self.telemetry_limit,
                            translations::text(self.locale, "rows")
                        ))
                        .show_ui(ui, |ui| {
                            for limit in [50, 100, 250] {
                                ui.selectable_value(
                                    &mut self.telemetry_limit,
                                    limit,
                                    format!("{} {}", limit, translations::text(self.locale, "rows")),
                                );
                            }
                        });
                });
                ui.horizontal_wrapped(|ui| {
                    let label = ui.label(translations::text(self.locale, "Exact action"));
                    ui.text_edit_singleline(&mut self.request_action)
                        .labelled_by(label.id);
                });
                ui.horizontal_wrapped(|ui| {
                    let label = ui.label(translations::text(
                        self.locale,
                        "Selected request (click a row or enter its ID)",
                    ));
                    ui.text_edit_singleline(&mut self.entity)
                        .labelled_by(label.id);
                    if ui
                        .add_enabled(
                            !self.entity.trim().is_empty(),
                            egui::Button::new(translations::text(self.locale, "Find linked traces")),
                        )
                        .clicked()
                    {
                        self.open_request_trace_search(ctx, self.entity.clone());
                    }
                });
            }
            if previous != self.telemetry_limit {
                self.reset_telemetry_paging();
                self.clear_response();
                self.refresh(ctx);
                return;
            }
            let reported_next = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Requests")
                .filter(|v| v["has_more"] == true)
                .and_then(|v| v["next_cursor"].as_i64())
                .filter(|next| {
                    *next > 0 && (self.telemetry_before == 0 || *next < self.telemetry_before)
                });
            let next = reported_next.filter(|_| self.request_history_page_is_current());
            if reported_next.is_some() && next.is_none() {
                ui.small(translations::text(self.locale, "Older pages require results for the current search."));
            }
            if reported_next.is_some() || self.telemetry_before != 0 || !self.telemetry_page_back.is_empty() {
                ui.horizontal_wrapped(|ui| {
                    let newest = self.telemetry_before != 0
                        && ui.button(translations::text(self.locale, "Newest requests")).clicked();
                    let newer = ui
                        .add_enabled(
                            !self.telemetry_page_back.is_empty(),
                            egui::Button::new(translations::text(self.locale, "Newer requests")),
                        )
                        .clicked();
                    let older = ui
                        .add_enabled(
                            next.is_some(),
                            egui::Button::new(translations::text(self.locale, "Older requests")),
                        )
                        .clicked();
                    if newest {
                        self.reset_telemetry_paging();
                        self.clear_response();
                        self.refresh(ctx);
                    } else if newer {
                        if self.telemetry_page_newer() {
                            self.clear_response();
                            self.refresh(ctx);
                        }
                    } else if older {
                        self.telemetry_page_older(next.expect("enabled only with cursor"));
                        self.clear_response();
                        self.refresh(ctx);
                    }
                });
            }
        }
        if self.current() == "Telemetry history" {
            ui.small(translations::text(
                self.locale,
                "Search covers retained history; other filters apply to the loaded page.",
            ));
            ui.horizontal_wrapped(|ui| {
                let previous = self.telemetry_limit;
                egui::ComboBox::from_label(translations::text(self.locale, "Telemetry page size"))
                    .selected_text(format!(
                        "{} {}",
                        self.telemetry_limit,
                        translations::text(self.locale, "rows")
                    ))
                    .show_ui(ui, |ui| {
                        for limit in [50, 100, 250] {
                            ui.selectable_value(
                                &mut self.telemetry_limit,
                                limit,
                                format!("{} {}", limit, translations::text(self.locale, "rows")),
                            );
                        }
                    });
                let next = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Telemetry history")
                    .filter(|v| v["has_more"] == true)
                    .and_then(|v| v["next_cursor"].as_i64())
                    .filter(|next| {
                        *next > 0 && (self.telemetry_before == 0 || *next < self.telemetry_before)
                    });
                let newest = ui
                    .button(translations::text(self.locale, "Latest"))
                    .clicked();
                let newer = ui
                    .add_enabled(
                        !self.telemetry_page_back.is_empty(),
                        egui::Button::new(translations::text(self.locale, "Newer")),
                    )
                    .clicked();
                let older = ui
                    .add_enabled(
                        next.is_some(),
                        egui::Button::new(translations::text(self.locale, "Older")),
                    )
                    .clicked();
                if newest || previous != self.telemetry_limit {
                    self.reset_telemetry_paging();
                    self.clear_response();
                    self.refresh(ctx);
                } else if newer {
                    if self.telemetry_page_newer() {
                        self.clear_response();
                        self.refresh(ctx);
                    }
                } else if older {
                    self.telemetry_page_older(next.expect("enabled only with cursor"));
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
            return;
        }
        if matches!(self.current(), "Async jobs" | "Work orders") {
            let async_job = self.current() == "Async jobs";
            let panel = egui::Id::unique(("work_item_detail", self.scope_id, self.current()));
            let open = ui.data_mut(|d| d.get_temp::<bool>(panel)).unwrap_or(false)
                || (!async_job && !self.reason.is_empty());
            let locale = self.locale;
            let t = |key| translations::text(locale, key);
            if open {
                let draft = !async_job && !self.reason.is_empty();
                if ui.add_enabled_ui(!draft, |ui| theme::quiet_button(ui, t("Back to inventory"))).inner.clicked() {
                    ui.data_mut(|d| d.insert_temp(panel, false));
                    if self.snapshot_view != self.current() {
                        self.clear_response();
                        self.refresh(ctx);
                    }
                    return;
                }
                let id_label = t(if async_job { "Async job ID" } else { "Work order ID" });
                if ui.add_enabled_ui(!draft, |ui| {
                    let label = ui.label(id_label);
                    ui.text_edit_singleline(&mut self.entity).labelled_by(label.id)
                }).inner.changed() {
                    self.view_id = self.view_id.wrapping_add(1);
                    if self.snapshot_view != self.current() {
                        self.clear_response();
                    }
                }
                let valid = !self.entity.trim().is_empty() && self.entity == self.entity.trim()
                    && self.entity.chars().count() <= 200;
                if !valid {
                    ui.small(t("Enter an exact ID to load its status."));
                    return;
                }
                let mut selected = None;
                ui.horizontal_wrapped(|ui| {
                    if ui.button(t("Status")).clicked() {
                        selected = Some(("Status", "status"));
                    }
                    if ui.button(t("Result")).clicked() {
                        selected = Some(("Result", if async_job { "result" } else { "get" }));
                    }
                });
                if !async_job {
                    let label = ui.label(t("Answer for continuation"));
                    ui.text_edit_multiline(&mut self.reason).labelled_by(label.id);
                    ui.horizontal_wrapped(|ui| {
                        if ui.add_enabled(!self.reason.trim().is_empty(), egui::Button::new(t("Continue"))).clicked() {
                            selected = Some(("Continue", "continue"));
                        }
                        if !self.reason.is_empty() && theme::quiet_button(ui, t("Discard answer")).clicked() {
                            self.reason.clear();
                        }
                    });
                    ui.small(t("Continuing requires an answer. Discard it before changing the work order."));
                }
                ui.separator();
                if ui.button(t("Request cancellation")).clicked() {
                    selected = Some(("Cancel", "cancel"));
                }
                if let Some((title, action)) = selected {
                    let Some(payload) = work_item_request(async_job, &self.entity, action, &self.reason) else {
                        return;
                    };
                    if matches!(action, "cancel" | "continue") {
                        self.confirm(&format!("{} · {}", t(title), self.entity), payload);
                    } else {
                        self.submit(ctx, title.into(), payload);
                    }
                    return;
                }
                if self.snapshot_view != self.current() {
                    if let Some(value) = self.snapshot.as_ref() {
                        inspector::render_record(ui, self.locale, &self.snapshot_view, value);
                    }
                }
                return;
            }
            if theme::quiet_button(ui, t("Open by ID")).clicked() {
                ui.data_mut(|d| d.insert_temp(panel, true));
                return;
            }
            if async_job {
                ui.small(async_job_scope_label(self.locale, &self.repo));
                let previous_state = self.async_job_state.clone();
                let previous_action = self.async_job_action.clone();
                let previous_period = self.async_job_since_seconds;
                let previous_limit = self.async_job_limit;
                let previous_sort = self.async_job_sort.clone();
                let previous_descending = self.async_job_descending;
                let options_id = egui::Id::unique(("async_job_list_options", self.scope_id));
                let mut options_open = ui
                    .data(|data| data.get_temp::<bool>(options_id))
                    .unwrap_or(false);
                let options_name = translations::text(self.locale, "List options");
                ui.horizontal_wrapped(|ui| {
                    let state_name = translations::text(self.locale, "State");
                    let state_value = if self.async_job_state.is_empty() {
                        translations::text(self.locale, "All states").to_owned()
                    } else {
                        translations::async_job_state_label(self.locale, &self.async_job_state)
                    };
                    let state_control = egui::ComboBox::from_id_salt(("async_job_state", self.scope_id))
                        .selected_text(state_value.clone())
                        .show_ui(ui, |ui| {
                            for state in [
                                "",
                                "queued",
                                "running",
                                "done",
                                "failed",
                                "cancelled",
                                "expired",
                                "outcome_unknown",
                            ] {
                                ui.selectable_value(
                                    &mut self.async_job_state,
                                    state.into(),
                                    if state.is_empty() {
                                        translations::text(self.locale, "All states").to_owned()
                                    } else {
                                        translations::async_job_state_label(self.locale, state)
                                    },
                                );
                            }
                        })
                        .response
                        .on_hover_text(state_name);
                    state_control.widget_info(|| egui::WidgetInfo::labeled(
                            egui::Role::ComboBox,
                            ui.is_enabled(),
                            format!("{state_name}: {state_value}"),
                        ));
                    let action_name = translations::text(self.locale, "Action");
                    let action_value = if self.async_job_action.is_empty() {
                        translations::text(self.locale, "All actions").to_owned()
                    } else {
                        translations::async_job_action_label(self.locale, &self.async_job_action)
                    };
                    let action_control = egui::ComboBox::from_id_salt(("async_job_action", self.scope_id))
                        .selected_text(action_value.clone())
                        .show_ui(ui, |ui| {
                            for action in [
                                "",
                                "delegate",
                                "reason",
                                "review",
                                "review_diff",
                                "second_opinion",
                                "compress",
                                "route",
                                "batch",
                                "speculative_lint",
                                "rag_index",
                            ] {
                                ui.selectable_value(
                                    &mut self.async_job_action,
                                    action.into(),
                                    if action.is_empty() {
                                        translations::text(self.locale, "All actions").to_owned()
                                    } else {
                                        translations::async_job_action_label(self.locale, action)
                                    },
                                );
                            }
                        })
                        .response
                        .on_hover_text(action_name);
                    action_control.widget_info(|| egui::WidgetInfo::labeled(
                            egui::Role::ComboBox,
                            ui.is_enabled(),
                            format!("{action_name}: {action_value}"),
                        ));
                    let period_name = translations::text(self.locale, "Period");
                    let period_value = match self.async_job_since_seconds {
                        3600 => translations::text(self.locale, "Last hour"),
                        86400 => translations::text(self.locale, "Last 24 hours"),
                        604800 => translations::text(self.locale, "Last 7 days"),
                        2592000 => translations::text(self.locale, "Last 30 days"),
                        _ => translations::text(self.locale, "All time"),
                    };
                    let period_control = egui::ComboBox::from_id_salt(("async_job_period", self.scope_id))
                        .selected_text(period_value)
                        .show_ui(ui, |ui| {
                            for (seconds, label) in [
                                (0, translations::text(self.locale, "All time")),
                                (3600, translations::text(self.locale, "Last hour")),
                                (86400, translations::text(self.locale, "Last 24 hours")),
                                (604800, translations::text(self.locale, "Last 7 days")),
                                (2592000, translations::text(self.locale, "Last 30 days")),
                            ] {
                                ui.selectable_value(
                                    &mut self.async_job_since_seconds,
                                    seconds,
                                    label,
                                );
                            }
                        })
                        .response;
                    let period_control = period_control.on_hover_text(period_name);
                    period_control.widget_info(|| egui::WidgetInfo::labeled(
                            egui::Role::ComboBox,
                            ui.is_enabled(),
                            format!("{period_name}: {period_value}"),
                        ));
                let marker = if options_open { "▾" } else { "▸" };
                let options_button = ui
                    .button(format!("{marker} {options_name}"))
                    .on_hover_text(options_name);
                options_button.widget_info(|| egui::WidgetInfo::labeled(
                        egui::Role::Button,
                        ui.is_enabled(),
                        options_name,
                    ));
                if options_button.clicked() {
                    options_open = !options_open;
                    ui.data_mut(|data| data.insert_temp(options_id, options_open));
                }
                });
                if options_open {
                    ui.scope(|ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            egui::ComboBox::from_label(translations::text(
                                self.locale,
                                "Async job page size",
                            ))
                            .selected_text(format!(
                                "{} {}",
                                self.async_job_limit,
                                translations::text(self.locale, "rows")
                            ))
                            .show_ui(ui, |ui| {
                                for limit in [25, 50, 100] {
                                    ui.selectable_value(
                                        &mut self.async_job_limit,
                                        limit,
                                        format!(
                                            "{} {}",
                                            limit,
                                            translations::text(self.locale, "rows")
                                        ),
                                    );
                                }
                            });
                            egui::ComboBox::from_label(translations::text(
                                self.locale,
                                "Async job sort",
                            ))
                            .selected_text(match self.async_job_sort.as_str() {
                                "updated_at" => translations::text(self.locale, "Last updated"),
                                "state" => translations::text(self.locale, "State"),
                                "action" => translations::text(self.locale, "Action"),
                                _ => translations::text(self.locale, "Created"),
                            })
                            .show_ui(ui, |ui| {
                                for (sort, label) in [
                                    ("created_at", translations::text(self.locale, "Created")),
                                    (
                                        "updated_at",
                                        translations::text(self.locale, "Last updated"),
                                    ),
                                    ("state", translations::text(self.locale, "State")),
                                    ("action", translations::text(self.locale, "Action")),
                                ] {
                                    ui.selectable_value(&mut self.async_job_sort, sort.into(), label);
                                }
                            });
                            ui.checkbox(
                                &mut self.async_job_descending,
                                translations::text(self.locale, "Descending"),
                            );
                        });
                    });
                }
                let next_offset = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Async jobs")
                    .filter(|snapshot| snapshot["has_more"] == true)
                    .and_then(|snapshot| snapshot["next_offset"].as_i64())
                    .filter(|offset| *offset > self.async_job_offset);
                let page_count = self
                    .snapshot
                    .as_ref()
                    .filter(|snapshot| {
                        self.snapshot_view == "Async jobs" && snapshot["success"] == true
                    })
                    .and_then(|snapshot| snapshot["async_jobs"].as_array())
                    .map(Vec::len);
                ui.horizontal_wrapped(|ui| {
                    if let Some(count) = page_count {
                        ui.small(format!("{} · {count}", t("On this page")));
                    }
                    let mut first = false;
                    let mut newer = false;
                    let mut older = false;
                    let mut reset = false;
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        reset = ui
                            .button(translations::text(self.locale, "Reset filters"))
                            .clicked();
                        older = ui
                            .add_enabled(
                                next_offset.is_some(),
                                egui::Button::new(t("Next page")),
                            )
                            .clicked();
                        newer = ui
                            .add_enabled(
                                self.async_job_offset > 0,
                                egui::Button::new(t("Previous page")),
                            )
                            .clicked();
                        first = self.async_job_offset > 0 && ui.button(t("First page")).clicked();
                    });
                    if reset {
                        self.reset_async_job_filters();
                        self.clear_response();
                        self.refresh(ctx);
                    } else if first
                        || previous_state != self.async_job_state
                        || previous_action != self.async_job_action
                        || previous_period != self.async_job_since_seconds
                        || previous_limit != self.async_job_limit
                        || previous_sort != self.async_job_sort
                        || previous_descending != self.async_job_descending
                    {
                        self.async_job_offset = 0;
                        self.clear_response();
                        self.refresh(ctx);
                    } else if newer {
                        self.async_job_offset =
                            (self.async_job_offset - self.async_job_limit).max(0);
                        self.clear_response();
                        self.refresh(ctx);
                    } else if older {
                        self.async_job_offset = next_offset.expect("enabled only with next offset");
                        self.clear_response();
                        self.refresh(ctx);
                    }
                });
                let Some(jobs) = self
                    .snapshot
                    .as_ref()
                    .filter(|value| self.snapshot_view == "Async jobs" && value["success"] == true)
                    .and_then(|snapshot| snapshot["async_jobs"].as_array())
                    .cloned()
                else {
                    if self.current_read_is_pending() { ui.spinner(); }
                    else { ui.label(t("Inventory unavailable. Refresh to load this page.")); }
                    return;
                };
                let now_epoch_seconds = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .ok()
                    .map(|duration| duration.as_secs_f64());
                let mut linked_task = None;
                let mut retry_job = None;
                if jobs.is_empty() {
                    theme::empty_state(
                        ui,
                        translations::text(self.locale, "No jobs on this page"),
                        translations::text(
                            self.locale,
                            "Adjust the state or action filter, or return to the newest jobs.",
                        ),
                    );
                }
                for (index, job) in jobs.into_iter().enumerate() {
                    let job_id = job["job_id"].as_str().unwrap_or("").to_owned();
                    let task_id = job["task_id"].as_str().unwrap_or("").to_owned();
                    ui.push_id((&job_id, index), |ui| {
                        let frame = if ui.available_width() >= 740.0 {
                            theme::card(ui).inner_margin(egui::Margin::symmetric(12, 8))
                        } else {
                            ui.separator();
                            egui::Frame::new()
                        };
                        frame.show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.horizontal_wrapped(|ui| {
                                let action = job["action"].as_str().map(|name| translations::async_job_action_label(locale, name))
                                    .unwrap_or_else(|| t("Unknown action").to_owned());
                                let state = job["state"].as_str().unwrap_or("");
                                theme::badge(ui, &translations::async_job_state_label(locale, state), request_state_color(ui, state));
                                ui.add(egui::Label::new(egui::RichText::new(action).strong()).wrap())
                                    .on_hover_text(&job_id);
                                let updated = async_job_time_label(
                                    locale,
                                    "updated_at",
                                    "Updated",
                                    &job["updated_at"],
                                    now_epoch_seconds,
                                );
                                ui.small(updated).on_hover_text(format!(
                                    "{}: {}",
                                    translations::text(locale, "Updated"),
                                    records::display(&job["updated_at"])
                                ));
                                if job["progress_available"] == true {
                                    if let Some(progress) =
                                        job["progress_percent"].as_f64().filter(|value| {
                                            value.is_finite() && (0.0..=100.0).contains(value)
                                        })
                                    {
                                        let bar_width = ui.available_width().clamp(48.0, 88.0);
                                        theme::meter(ui, progress as f32 / 100.0, None, bar_width, theme::accent(ui))
                                        .on_hover_text(format!("{progress:.0}%"));
                                        ui.small(format!("{progress:.0}%"));
                                    } else {
                                        ui.small(translations::text(
                                            self.locale,
                                            "Progress unavailable",
                                        ));
                                    }
                                } else if job["state"] == "running" {
                                    ui.small(translations::text(self.locale, "Progress unavailable"));
                                }
                                if !job_id.is_empty() && ui.button(t("Open details")).clicked() {
                                    self.entity = job_id.clone();
                                    ui.data_mut(|d| d.insert_temp(panel, true));
                                }
                            });
                            ui.horizontal_wrapped(|ui| {
                                let created = async_job_time_label(
                                    locale,
                                    "created_at",
                                    "Created",
                                    &job["created_at"],
                                    now_epoch_seconds,
                                );
                                ui.small(created).on_hover_text(format!(
                                    "{}: {}",
                                    translations::text(locale, "Created"),
                                    records::display(&job["created_at"])
                                ));
                                ui.small(format!(
                                    "{} {}",
                                    translations::text(locale, "Attempt"),
                                    records::display(&job["attempts"])
                                ));
                                if job["cancel_requested"] == true {
                                    theme::badge(
                                        ui,
                                        translations::text(self.locale, "Cancellation requested"),
                                        ui.visuals().warn_fg_color,
                                    );
                                }
                                if job["error_available"] == true {
                                    theme::badge(
                                        ui,
                                        translations::text(self.locale, "Error recorded"),
                                        ui.visuals().error_fg_color,
                                    );
                                }
                                if job["state"] == "failed" && !records::can_retry_async_job(&job) {
                                    ui.small(t("Retry requires a review rejected by a full queue and marked safe to retry."));
                                }
                                let exact_retry_id = !job_id.trim().is_empty()
                                    && job_id.trim() == job_id
                                    && job_id.chars().count() <= 200;
                                if exact_retry_id && records::can_retry_async_job(&job)
                                    && ui
                                        .add_enabled(
                                            self.can_edit_context() && !self.repo.trim().is_empty(),
                                            egui::Button::new(translations::text(
                                                self.locale,
                                                "Retry safe review",
                                            )),
                                        )
                                        .clicked()
                                {
                                    retry_job = Some(job_id.clone());
                                }
                                if !task_id.is_empty()
                                    && ui
                                        .button(translations::text(self.locale, "Open task"))
                                        .clicked()
                                {
                                    linked_task =
                                        Some((self.repo.clone(), self.scope_id, task_id.clone()));
                                }
                            });
                        })
                    });
                }
                if let Some((root, scope_id, task_id)) = linked_task {
                    self.open_linked_task(ctx, &root, scope_id, &task_id);
                    return;
                }
                if let Some(job_id) = retry_job {
                    if let Some(payload) = async_job_retry_request(&job_id, &self.repo) {
                        self.confirm(
                            &format!(
                                "{} · {}",
                                translations::text(self.locale, "Retry safe review"),
                                job_id
                            ),
                            payload,
                        );
                    }
                }
            }
            if !async_job {
                ui.small(format!(
                    "{}: {}",
                    translations::text(
                        self.locale,
                        "Inventory is limited to the selected repository"
                    ),
                    self.repo
                ));
                let previous_status = self.work_order_status.clone();
                let previous_limit = self.work_order_limit;
                let previous_sort = self.work_order_sort.clone();
                let previous_descending = self.work_order_descending;
                ui.horizontal_wrapped(|ui| {
                    let status = ui.label(t("Work order status"));
                    egui::ComboBox::from_id_salt("work_order_status")
                    .selected_text(work_order_status_label(
                        self.locale,
                        &self.work_order_status,
                    ))
                    .show_ui(ui, |ui| {
                        for status in [
                            "",
                            "queued",
                            "planning",
                            "executing",
                            "integrating",
                            "verifying",
                            "needs_agent",
                            "partial",
                            "complete",
                            "failed",
                            "cancelled",
                        ] {
                            ui.selectable_value(
                                &mut self.work_order_status,
                                status.into(),
                                work_order_status_label(self.locale, status),
                            );
                        }
                    }).response.labelled_by(status.id);
                    let size = ui.label(t("Work order page size"));
                    egui::ComboBox::from_id_salt("work_order_page_size")
                    .selected_text(format!(
                        "{} {}",
                        self.work_order_limit,
                        translations::text(self.locale, "rows")
                    ))
                    .show_ui(ui, |ui| {
                        for limit in [25, 50, 100] {
                            ui.selectable_value(
                                &mut self.work_order_limit,
                                limit,
                                format!("{} {}", limit, translations::text(self.locale, "rows")),
                            );
                        }
                    }).response.labelled_by(size.id);
                });
                ui.horizontal_wrapped(|ui| {
                    let order = ui.label(t("Work order sort"));
                    egui::ComboBox::from_id_salt("work_order_sort")
                        .selected_text(match self.work_order_sort.as_str() {
                            "updated_at" => translations::text(self.locale, "Last updated"),
                            "state" => translations::text(self.locale, "State"),
                            _ => translations::text(self.locale, "Created"),
                        })
                        .show_ui(ui, |ui| {
                            ui.selectable_value(
                                &mut self.work_order_sort,
                                "created_at".into(),
                                translations::text(self.locale, "Created"),
                            );
                            ui.selectable_value(
                                &mut self.work_order_sort,
                                "updated_at".into(),
                                translations::text(self.locale, "Last updated"),
                            );
                            ui.selectable_value(
                                &mut self.work_order_sort,
                                "state".into(),
                                translations::text(self.locale, "State"),
                            );
                        }).response.labelled_by(order.id);
                    ui.checkbox(
                        &mut self.work_order_descending,
                        translations::text(self.locale, "Descending"),
                    );
                });
                ui.horizontal_wrapped(|ui| {
                    let next_offset = self
                        .snapshot
                        .as_ref()
                        .filter(|_| self.snapshot_view == "Work orders")
                        .filter(|snapshot| snapshot["has_more"] == true)
                        .and_then(|snapshot| snapshot["next_offset"].as_i64())
                        .filter(|offset| *offset > self.work_order_offset);
                    let newest = self.work_order_offset > 0 && ui.button(t("First page")).clicked();
                    let newer = ui
                        .add_enabled(
                            self.work_order_offset > 0,
                            egui::Button::new(t("Previous page")),
                        )
                        .clicked();
                    let older = ui
                        .add_enabled(
                            next_offset.is_some(),
                            egui::Button::new(t("Next page")),
                        )
                        .clicked();
                    let reset = ui
                        .button(translations::text(self.locale, "Reset filters"))
                        .clicked();
                    if reset {
                        self.reset_work_order_filters();
                        self.clear_response();
                        self.refresh(ctx);
                    } else if newest
                        || previous_limit != self.work_order_limit
                        || previous_status != self.work_order_status
                        || previous_sort != self.work_order_sort
                        || previous_descending != self.work_order_descending
                    {
                        self.work_order_offset = 0;
                        self.clear_response();
                        self.refresh(ctx);
                    } else if newer {
                        self.work_order_offset =
                            (self.work_order_offset - self.work_order_limit).max(0);
                        self.clear_response();
                        self.refresh(ctx);
                    } else if older {
                        self.work_order_offset =
                            next_offset.expect("enabled only with next offset");
                        self.clear_response();
                        self.refresh(ctx);
                    }
                });
                let Some(orders) = self
                    .snapshot
                    .as_ref()
                    .filter(|value| self.snapshot_view == "Work orders" && value["success"] == true)
                    .and_then(|snapshot| snapshot["work_orders"].as_array())
                    .cloned()
                else {
                    if self.current_read_is_pending() { ui.spinner(); }
                    else { ui.label(t("Inventory unavailable. Refresh to load this page.")); }
                    return;
                };
                ui.small(format!("{} · {}", t("On this page"), orders.len()));
                let mut linked_task = None;
                if orders.is_empty() {
                    theme::empty_state(
                        ui,
                        translations::text(self.locale, "No work orders on this page"),
                        translations::text(
                            self.locale,
                            "Adjust the status filter or return to the newest work orders.",
                        ),
                    );
                }
                for (index, order) in orders.into_iter().enumerate() {
                    let work_id = order["work_id"].as_str().unwrap_or("").to_owned();
                    let task_id = order["task_id"].as_str().unwrap_or("").to_owned();
                    ui.push_id((&work_id, index), |ui| {
                        ui.separator();
                        ui.scope(|ui| {
                            ui.set_min_width(ui.available_width());
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(
                                    order["goal"]
                                        .as_str()
                                        .or_else(|| order["title"].as_str())
                                        .unwrap_or(translations::text(self.locale, "Work order")),
                                );
                                let state = order["state"].as_str().unwrap_or("Unknown state");
                                theme::badge(ui, work_order_status_label(locale, state), request_state_color(ui, state)).on_hover_text(state);
                                ui.small(format!(
                                    "{} {}",
                                    translations::text(self.locale, "Updated"),
                                    records::display(&order["updated_at"])
                                ));
                            });
                            ui.horizontal_wrapped(|ui| {
                                if !work_id.is_empty() && ui.button(t("Open details")).on_hover_text(&work_id).clicked() {
                                    self.entity = work_id.clone();
                                    ui.data_mut(|d| d.insert_temp(panel, true));
                                }
                                if !async_job
                                    && !task_id.is_empty()
                                    && ui
                                        .button(translations::text(self.locale, "Open task"))
                                        .clicked()
                                {
                                    linked_task =
                                        Some((self.repo.clone(), self.scope_id, task_id.clone()));
                                }
                            });
                        })
                    });
                }
                if let Some((root, scope_id, task_id)) = linked_task {
                    self.open_linked_task(ctx, &root, scope_id, &task_id);
                    return;
                }
            }
            return;
        }
        if self.current() == "Endpoint analytics" {
            let summary_action = render_endpoint_summary(
                ui,
                self.locale,
                self.snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Endpoint analytics"),
                self.repo.trim().is_empty(),
                &self.endpoint_scope,
                true,
            );
            if let Some(action) = summary_action {
                apply_endpoint_summary_action(
                    action,
                    &mut self.endpoint_scope,
                    &mut self.endpoint_sort,
                    &mut self.endpoint_desc,
                );
                if action == EndpointSummaryAction::Unused {
                    ui.data_mut(|data| {
                        data.insert_temp(
                            Self::endpoint_rankings_id(self.scope_id, "unused"),
                            false,
                        )
                    });
                }
            }
            let endpoint_content_width = ui.available_width();
            let compact_endpoint_filters = endpoint_content_width < 620.0;
            let narrow_endpoint_sort = endpoint_content_width < 850.0;
            let short_sort_label = narrow_endpoint_sort;
            let ranking_id = Self::endpoint_rankings_id(self.scope_id, &self.endpoint_scope);
            let show_rankings = self.endpoint_scope != "unused"
                && ui.data_mut(|data| data.get_temp::<bool>(ranking_id).unwrap_or(false));
            let options_id = egui::Id::unique(("endpoint_options", self.scope_id));
            let options_open = ui.data_mut(|data| data.get_temp::<bool>(options_id).unwrap_or(false));
            let reset_endpoint_filters = self.endpoint_scope != "all"
                || self.endpoint_type != "all"
                || self.endpoint_sort != "calls"
                || !self.endpoint_desc
                || !self.filter.trim().is_empty();
            let options_active = reset_endpoint_filters || options_open;
            let options_label = if options_active {
                translations::text(self.locale, "Filter & sort · active")
            } else {
                translations::text(self.locale, "Filter & sort")
            };
            let sort_locale = self.locale;
            let sort_scope = self.scope_id;
            let draw_sort = |ui: &mut egui::Ui, sort: &mut String, descending: &mut bool| {
                ui.horizontal(|ui| {
                    let label = ui.label(translations::text(sort_locale, "Order by"));
                    let selected = match sort.as_str() {
                        _ if !short_sort_label => endpoint_sort_label(sort_locale, sort),
                        "p50_ms" => "p50 (ms)".to_owned(),
                        "p95_ms" => "p95 (ms)".to_owned(),
                        "p99_ms" => "p99 (ms)".to_owned(),
                        "success_rate" => translations::text(sort_locale, "Success").to_owned(),
                        _ => endpoint_sort_label(sort_locale, sort),
                    };
                    egui::ComboBox::from_id_salt(("endpoint_sort", sort_scope))
                        .selected_text(selected)
                        .show_ui(ui, |ui| {
                            for key in [
                                "name",
                                "type",
                                "calls",
                                "success_rate",
                                "p50_ms",
                                "p95_ms",
                                "p99_ms",
                            ] {
                                ui.selectable_value(
                                    sort,
                                    key.into(),
                                    endpoint_sort_label(sort_locale, key),
                                );
                            }
                        })
                        .response
                        .labelled_by(label.id)
                        .on_hover_text(endpoint_sort_label(sort_locale, sort));
                    ui.checkbox(descending, translations::text(sort_locale, "Descending"));
                });
            };
            ui.horizontal_wrapped(|ui| {
                ui.spacing_mut().item_spacing.x = 6.0;
                if theme::tab(
                    ui,
                    translations::text(self.locale, "List"),
                    !show_rankings,
                )
                .clicked()
                {
                    ui.data_mut(|data| data.insert_temp(ranking_id, false));
                }
                if self.endpoint_scope != "unused"
                    && theme::tab(
                        ui,
                        translations::text(self.locale, "Rankings"),
                        show_rankings,
                    )
                    .clicked()
                {
                    ui.data_mut(|data| data.insert_temp(ranking_id, true));
                }
                let draw_type = |ui: &mut egui::Ui, selected_type: &mut String| {
                    let label = ui.label(translations::text(self.locale, "Kind"));
                    egui::ComboBox::from_id_salt(("endpoint_type", self.scope_id))
                        .selected_text(match selected_type.as_str() {
                            "endpoint" => translations::text(self.locale, "HTTP endpoints"),
                            "mcp" => translations::text(self.locale, "MCP tools"),
                            _ => translations::text(self.locale, "All types"),
                        })
                        .show_ui(ui, |ui| {
                            ui.selectable_value(
                                selected_type,
                                "all".into(),
                                translations::text(self.locale, "All types"),
                            );
                            ui.selectable_value(
                                selected_type,
                                "endpoint".into(),
                                translations::text(self.locale, "HTTP endpoints"),
                            );
                            ui.selectable_value(
                                selected_type,
                                "mcp".into(),
                                translations::text(self.locale, "MCP tools"),
                            );
                        })
                        .response
                        .labelled_by(label.id);
                };
                if compact_endpoint_filters {
                    ui.menu_button(options_label, |ui| {
                        ui.horizontal_wrapped(|ui| draw_type(ui, &mut self.endpoint_type));
                        if !show_rankings {
                            ui.horizontal_wrapped(|ui| {
                                draw_sort(ui, &mut self.endpoint_sort, &mut self.endpoint_desc)
                            });
                        }
                    })
                    .response
                    .on_hover_text(translations::text(
                        self.locale,
                        "Choose endpoint type and sort order",
                    ));
                } else {
                    draw_type(ui, &mut self.endpoint_type);
                    if !show_rankings && !narrow_endpoint_sort {
                        draw_sort(ui, &mut self.endpoint_sort, &mut self.endpoint_desc);
                    }
                }
                if reset_endpoint_filters
                    && ui
                        .button(translations::text(self.locale, "Reset filters"))
                        .clicked()
                {
                    self.endpoint_scope = "all".into();
                    self.endpoint_type = "all".into();
                    self.endpoint_sort = "calls".into();
                    self.endpoint_desc = true;
                    self.filter.clear();
                    ui.data_mut(|data| data.insert_temp(options_id, false));
                }
            });
            if compact_endpoint_filters
                && ui
                    .selectable_label(
                        options_open,
                        translations::text(self.locale, "Manage statistics"),
                    )
                    .clicked()
            {
                ui.data_mut(|data| data.insert_temp(options_id, !options_open));
            }
            if !compact_endpoint_filters && !show_rankings && narrow_endpoint_sort {
                ui.horizontal_wrapped(|ui| {
                    draw_sort(ui, &mut self.endpoint_sort, &mut self.endpoint_desc)
                });
            }
            if ui.data_mut(|d| d.get_temp::<bool>(egui::Id::unique(("endpoint_options", self.scope_id))).unwrap_or(false)) {
                ui.horizontal_wrapped(|ui| {
                    if ui
                        .button(translations::text(self.locale, "Reset selected statistics"))
                        .clicked()
                    {
                        let global = self.repo.trim().is_empty();
                        let label = if global {
                            translations::text(
                                self.locale,
                                "Reset ALL project statistics and retained telemetry",
                            )
                        } else {
                            translations::text(self.locale, "Reset statistics for selected repository")
                        };
                        self.confirm(
                            label,
                            request(
                                "endpoint_reset",
                                json!({"root": self.repo, "global": global, "confirmed": true}),
                            ),
                        );
                    }
                });
            }
        }
        if self.current() == "Trace index" {
            let mut telemetry_settings = false;
            let filters_id = egui::Id::unique(("trace_filters", self.scope_id));
            let mut filters_expanded =
                ctx.data(|data| data.get_temp::<bool>(filters_id).unwrap_or(false));
            let mut clear_request_scope = false;
            let compact_toolbar = ui.available_width() < 650.0;
            ui.horizontal_wrapped(|ui| {
                for (state, label) in [
                    ("", "All traces"),
                    ("running", "Running"),
                    ("failed", "Failed"),
                ] {
                    if theme::tab(
                        ui,
                        translations::text(self.locale, label),
                        self.trace_state == state,
                    )
                    .clicked()
                    {
                        self.trace_state = state.into();
                        self.trace_offset = 0;
                        self.clear_response();
                        self.refresh(ctx);
                    }
                }
                let active = [
                    !self.trace_kind.is_empty(), !self.trace_action.trim().is_empty(),
                    !self.trace_query.trim().is_empty(), !self.trace_request_id.trim().is_empty(),
                    self.trace_min_ms > 0, !matches!(self.trace_state.as_str(), "" | "running" | "failed"),
                ].into_iter().filter(|v| *v).count();
                let name = translations::text(self.locale, "Filters");
                let caption = if active > 0 { format!("{name} ({active})") } else { name.to_owned() };
                if ui.add(egui::Button::new(caption).selected(filters_expanded)).clicked()
                {
                    filters_expanded = !filters_expanded;
                    ui.ctx()
                        .data_mut(|data| data.insert_temp(filters_id, filters_expanded));
                }
                let trace_tools_full = translations::text(self.locale, "Trace tools");
                let trace_tools_label = translations::text(
                    self.locale,
                    if compact_toolbar { "Options" } else { "Trace tools" },
                );
                let trace_tools = ui
                    .add(egui::Button::new(trace_tools_label).selected(self.shell.expanded_actions))
                    .on_hover_text(trace_tools_full);
                trace_tools.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::Button,
                        ui.is_enabled(),
                        trace_tools_full,
                    )
                });
                if trace_tools.clicked() {
                    self.shell.expanded_actions = !self.shell.expanded_actions;
                }
                let telemetry_full = translations::text(self.locale, "Telemetry settings");
                let telemetry_label = translations::text(
                    self.locale,
                    if compact_toolbar { "Telemetry" } else { "Telemetry settings" },
                );
                let telemetry_button = theme::quiet_button(ui, telemetry_label)
                    .on_hover_text(telemetry_full);
                telemetry_button.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::Button,
                        ui.is_enabled(),
                        telemetry_full,
                    )
                });
                telemetry_settings = telemetry_button.clicked();
                if ui.available_size_before_wrap().x >= 245.0 && self.snapshot_view == "Trace index" {
                    if let Some(items) = self.snapshot.as_ref().and_then(|v| v["items"].as_array()) {
                        trace_duration_range(ui, self.locale, items);
                    }
                }
            });
            if telemetry_settings {
                self.open_telemetry_settings(ctx);
                return;
            }
            if !self.trace_request_id.trim().is_empty() {
                let request_id = self.trace_request_id.trim();
                let short_id = if request_id.chars().count() > 20 {
                    let prefix = request_id.chars().take(10).collect::<String>();
                    let suffix = request_id
                        .chars()
                        .rev()
                        .take(8)
                        .collect::<String>()
                        .chars()
                        .rev()
                        .collect::<String>();
                    format!("{prefix}…{suffix}")
                } else {
                    request_id.to_owned()
                };
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "Request scope"));
                    ui.monospace(short_id).on_hover_text(request_id);
                    clear_request_scope = theme::quiet_button(
                        ui,
                        translations::text(self.locale, "Clear ID filter"),
                    )
                    .clicked();
                });
            }
            if filters_expanded {
                ui.indent(filters_id, |ui| {
                    ui.small(translations::text(self.locale, TRACE_SEARCH_SCOPE_NOTICE));
                    ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "Trace kind"))
                    .selected_text(if self.trace_kind.is_empty() {
                        translations::text(self.locale, "All").to_owned()
                    } else {
                        translations::trace_kind_label(self.locale, &self.trace_kind)
                    })
                    .show_ui(ui, |ui| {
                        for kind in ["", "api_request", "async_job"] {
                            ui.selectable_value(
                                &mut self.trace_kind,
                                kind.into(),
                                if kind.is_empty() {
                                    translations::text(self.locale, "All").to_owned()
                                } else {
                                    translations::trace_kind_label(self.locale, kind)
                                },
                            );
                        }
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Trace state"))
                    .selected_text(if self.trace_state.is_empty() {
                        translations::text(self.locale, "All").to_owned()
                    } else {
                        translations::trace_state_label(self.locale, &self.trace_state)
                    })
                    .show_ui(ui, |ui| {
                        for state in [
                            "",
                            "running",
                            "queued",
                            "completed",
                            "failed",
                            "interrupted",
                        ] {
                            ui.selectable_value(
                                &mut self.trace_state,
                                state.into(),
                                if state.is_empty() {
                                    translations::text(self.locale, "All").to_owned()
                                } else {
                                    translations::trace_state_label(self.locale, state)
                                },
                            );
                        }
                    });
                    });
                    ui.horizontal(|ui| {
                        let label = ui.label(translations::text(self.locale, "Action"));
                        ui.add(egui::TextEdit::singleline(&mut self.trace_action).desired_width(ui.available_width()))
                            .labelled_by(label.id);
                    });
                    ui.small(translations::text(self.locale, TRACE_ACTION_FILTER_HELP));
                    ui.horizontal(|ui| {
                        let label = ui.label(translations::text(self.locale, "Request ID"));
                        ui.add(egui::TextEdit::singleline(&mut self.trace_request_id).desired_width(ui.available_width()))
                            .labelled_by(label.id);
                    });
                    ui.horizontal(|ui| {
                        let label = ui.label(translations::text(self.locale, "Minimum ms"));
                        ui.add(egui::DragValue::new(&mut self.trace_min_ms).range(0..=86400000))
                            .labelled_by(label.id);
                    });
                    ui.horizontal(|ui| {
                        let label = ui.label(translations::text(self.locale, "Search"));
                        ui.add(egui::TextEdit::singleline(&mut self.trace_query).char_limit(160).desired_width(ui.available_width()))
                            .labelled_by(label.id);
                    });
                    ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "Sort this trace page"))
                    .selected_text(match self.trace_sort.as_str() {
                        "oldest" => translations::text(self.locale, "Oldest first"),
                        "action" => translations::text(self.locale, "Action A–Z"),
                        "duration" => translations::text(self.locale, "Longest run"),
                        "state" => translations::text(self.locale, "State"),
                        _ => translations::text(self.locale, "Newest first"),
                    })
                    .show_ui(ui, |ui| {
                        for (key, label) in [
                            ("newest", translations::text(self.locale, "Newest first")),
                            ("oldest", translations::text(self.locale, "Oldest first")),
                            ("action", translations::text(self.locale, "Action A–Z")),
                            ("duration", translations::text(self.locale, "Longest run")),
                            ("state", translations::text(self.locale, "State")),
                        ] {
                            ui.selectable_value(&mut self.trace_sort, key.into(), label);
                        }
                    });
                if ui
                    .button(translations::text(self.locale, "Apply trace filters"))
                    .clicked()
                {
                    self.trace_offset = 0;
                    self.refresh(ctx);
                }
                if ui
                    .button(translations::text(self.locale, "Reset"))
                    .clicked()
                {
                    self.trace_kind.clear();
                    self.trace_state.clear();
                    self.trace_query.clear();
                    self.trace_sort = "newest".into();
                    self.trace_action.clear();
                    self.trace_request_id.clear();
                    self.trace_min_ms = 0;
                    self.trace_offset = 0;
                    self.refresh(ctx);
                }
                });
                });
            }
            if clear_request_scope {
                self.trace_request_id.clear();
                self.trace_offset = 0;
                self.clear_response();
                self.refresh(ctx);
            }
            let total = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Trace index")
                .and_then(|v| v["total"].as_i64());
            if self.trace_offset > 0 || total.is_some_and(|count| count > 100) {
                ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(
                        self.trace_offset > 0,
                        egui::Button::new(translations::text(self.locale, "Previous trace page")),
                    )
                    .clicked()
                {
                    self.trace_offset = (self.trace_offset - 100).max(0);
                    self.refresh(ctx);
                }
                if ui
                    .add_enabled(
                        total.is_some_and(|n| self.trace_offset + 100 < n),
                        egui::Button::new(translations::text(self.locale, "Next trace page")),
                    )
                    .clicked()
                {
                    self.trace_offset += 100;
                    self.refresh(ctx);
                }
                let page = self.trace_offset / 100 + 1;
                let caption = match self.locale {
                    crate::settings::Locale::Czech => "Strana",
                    crate::settings::Locale::English => "Page",
                };
                if let Some(total) = total.filter(|n| *n > self.trace_offset) {
                    let pages = 1 + (total - 1) / 100;
                    ui.strong(format!("{caption} {page} / {pages}"));
                    if ui.available_size_before_wrap().x >= 110.0 {
                        theme::meter(ui, page as f32 / pages as f32, None, 100.0, theme::accent(ui));
                    }
                } else {
                    ui.weak(format!("{caption} {page}"));
                }
                });
            }
            if self.shell.expanded_actions {
            ui.small(translations::text(self.locale, TRACE_ACCESS_POLICY));
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Trace ID"));
                ui.add(
                    egui::TextEdit::singleline(&mut self.entity)
                        .desired_width(240.0)
                        .hint_text(translations::text(self.locale, "Or choose a trace below…")),
                )
                .labelled_by(label.id);
                if ui
                    .add_enabled(
                        !self.entity.trim().is_empty(),
                        egui::Button::new(translations::text(self.locale, "Open trace")),
                    )
                    .clicked()
                {
                    self.open_linked_trace(ctx, self.entity.trim().to_owned());
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Selected trace (click a row or enter its ID)"));
                if ui.text_edit_singleline(&mut self.entity).labelled_by(label.id).changed() {
                    self.trace_cursor = 0;
                    self.trace_before = 0;
                    self.trace_content_offset = 0;
                    if self.snapshot_view != "Trace index" { self.clear_response(); }
                }
                let label = ui.label(translations::text(self.locale, "After sequence"));
                ui.add(egui::DragValue::new(&mut self.trace_cursor).range(0..=i64::MAX))
                    .labelled_by(label.id);
                let label =
                    ui.label(translations::text(self.locale, "Before sequence (0 = unset)"));
                ui.add(egui::DragValue::new(&mut self.trace_before).range(0..=i64::MAX))
                    .labelled_by(label.id);
                if ui.add_enabled(!self.entity.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Load trace events"))).clicked() {
                    self.submit(ctx, "Trace detail".into(), request("trace_detail",
                        json!({"id": self.entity, "after": self.trace_cursor, "before": self.trace_before})));
                }
            });
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(!self.entity.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Trace metrics"))).clicked() {
                    self.submit(ctx, "Trace metrics".into(), request("trace_metrics", json!({"id": self.entity})));
                }
                let previous_field = self.trace_content_field.clone();
                egui::ComboBox::from_label(translations::text(self.locale, "Stored content"))
                    .selected_text(trace_content_label(&self.trace_content_field, self.locale))
                    .show_ui(ui, |ui| {
                        for field in ["request", "effective_payload", "output", "response"] {
                            ui.selectable_value(&mut self.trace_content_field, field.into(), trace_content_label(field, self.locale));
                        }
                        if ui.selectable_label(self.trace_content_field.starts_with("event:"), translations::text(self.locale, "Event payload")).clicked()
                            && !self.trace_content_field.starts_with("event:") {
                            self.trace_content_field = "event:0".into();
                        }
                    });
                if self.trace_content_field.starts_with("event:") {
                    let mut sequence = self.trace_content_field[6..].to_owned();
                    let label = ui.label(translations::text(self.locale, "Event sequence"));
                    if ui.text_edit_singleline(&mut sequence).labelled_by(label.id).changed() {
                        self.trace_content_field = format!("event:{sequence}");
                    }
                }
                if self.trace_content_field != previous_field { self.trace_content_offset = 0; }
                let label = ui.label(translations::text(self.locale, "Offset"));
                ui.add(egui::DragValue::new(&mut self.trace_content_offset).range(0..=i64::MAX))
                    .labelled_by(label.id);
                if ui.add_enabled(!self.entity.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Read stored content page"))).clicked() {
                    self.confirm(translations::text(self.locale, "Read sensitive locally retained content"), request("trace_content",
                        json!({"id": self.entity, "field": self.trace_content_field, "offset": self.trace_content_offset, "confirmed": true})));
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Redacted export file"));
                ui.text_edit_singleline(&mut self.archive_path).labelled_by(label.id);
                if ui.add_enabled(!self.entity.trim().is_empty() && !self.archive_path.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Export redacted trace page"))).clicked() {
                    self.confirm(translations::text(self.locale, "Export server-redacted trace page to a new file"), request("trace_export",
                        json!({"id": self.entity, "after": self.trace_cursor, "file": self.archive_path, "confirmed": true})));
                }
            });
            }
        }
    }
}

#[cfg(test)]
#[path = "requests_search_tests.rs"]
mod search_tests;

#[cfg(test)]
mod task_link_tests {
    use super::super::super::*;

    fn source_app(source: &str, dirty: bool) -> Desktop {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.install.root = PathBuf::from("/nonexistent-task-link-test-installation");
        let (page, view) = view_destination("Tasks").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "task_already_selected".into();
        app.task_status = "completed".into();
        app.task_query = "previous list query".into();
        app.task_offset = 50;
        if dirty {
            app.goal = "Do not replace this unsaved task goal".into();
            app.criteria = "Keep my criterion".into();
        }
        let (page, view) = view_destination(source).unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = source.into();
        app.snapshot = Some(if source == "Async jobs" {
            json!({"success":true,"async_jobs":[{"job_id":"job_exact","task_id":"task_linked",
                "action":"review","state":"running","attempts":1,"created_at":10,"updated_at":12}]})
        } else {
            json!({"success":true,"work_orders":[{"work_id":"work_exact","task_id":"task_linked",
                "state":"executing","updated_at":12}]})
        });
        app
    }

    fn click_open_task(app: &mut Desktop) {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.requests(ui, &ctx),
            )
        };
        let _ = frame(app, vec![]);
        let output = frame(app, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some("Open task")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Recorded task link must be rendered");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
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
    }

    #[test]
    fn recorded_job_and_order_links_open_exact_tasks_despite_saved_status_filter() {
        for source in ["Async jobs", "Work orders"] {
            let mut app = source_app(source, false);
            click_open_task(&mut app);
            assert_eq!(app.current(), "Tasks", "{source}");
            assert_eq!(app.entity, "task_linked");
            assert_eq!(
                app.task_status, "completed",
                "Returning to the list can keep its saved filters"
            );
            assert_eq!(app.task_query, "previous list query");
            assert_eq!(app.snapshot_view, "Inspect task contract");
            assert_eq!(app.operations.len(), 1);
            assert_eq!(app.operations[0].label, "Inspect task contract");
            assert_eq!(
                app.operations[0].key,
                format!(
                    "task:{}",
                    json!({"action":"get","id":"task_linked","root":"/repo"})
                ),
                "The link must read the exact task, not search through a filtered list"
            );
            assert!(!app.operations[0].mutating);
        }
    }

    #[test]
    fn only_a_confirmed_continuation_includes_the_draft_answer() {
        for (job, action) in [(true, "status"), (true, "result"), (false, "get"), (false, "cancel")] {
            let payload = super::work_item_request(job, "item-2", action, "private draft").unwrap();
            assert!(payload["args"].get("answer").is_none());
            assert_eq!(payload["args"]["confirmed"] == true, action == "cancel");
        }
        assert!(super::work_item_request(true, "job", "continue", "draft").is_none());
        assert!(super::work_item_request(false, "order", "continue", "  ").is_none());
        assert!(super::work_item_request(false, " order", "cancel", "").is_none());
        let payload = super::work_item_request(false, "order", "continue", "draft").unwrap();
        assert_eq!(payload["args"], json!({"action":"continue","id":"order","answer":"draft","confirmed":true}));
    }

    #[test]
    fn safe_async_job_retry_requires_confirmed_id_and_repository() {
        let payload = super::async_job_retry_request("job-1", "/repo").unwrap();
        assert_eq!(payload["op"], "async_job");
        assert_eq!(payload["args"], json!({"action":"retry","id":"job-1","root":"/repo","confirmed":true}));
        assert!(super::async_job_retry_request("job-1", "").is_none());
        assert!(super::async_job_retry_request(" job-1", "/repo").is_none());
        assert!(super::async_job_retry_request("   ", "/repo").is_none());
    }

    #[test]
    fn recorded_job_and_order_links_preserve_a_different_unsaved_task() {
        for source in ["Async jobs", "Work orders"] {
            let mut app = source_app(source, true);
            click_open_task(&mut app);
            assert_eq!(app.current(), "Tasks", "{source}");
            assert_eq!(app.entity, "task_already_selected");
            assert_eq!(app.goal, "Do not replace this unsaved task goal");
            assert_eq!(app.criteria, "Keep my criterion");
            assert!(app.task_form_dirty());
            assert!(app.shell.open_plan_editor);
            assert!(app.operations.is_empty());
            assert!(app.status.contains("Save or discard"));
        }
    }
}

#[cfg(test)]
mod endpoint_filter_label_tests {
    use super::{
        apply_endpoint_summary_action, egui, endpoint_count, endpoint_scope_label, endpoint_sort_label, endpoint_traffic_success_text, json,
        render_endpoint_summary, request_action_label, work_order_status_label, Desktop,
        EndpointSummaryAction,
    };
    use crate::settings::Locale;

    #[test]
    fn active_endpoint_count_uses_only_complete_valid_totals_as_fallback() {
        assert_eq!(
            endpoint_count(&json!({"success":true,"available":true,"total_items":12,"unused_count":4}), "active_count"),
            Some(8)
        );
        assert_eq!(
            endpoint_count(&json!({"success":true,"available":true,"total_items":12}), "active_count"),
            None
        );
        assert_eq!(
            endpoint_count(&json!({"success":true,"available":true,"total_items":3,"unused_count":4}), "active_count"),
            None
        );
        assert_eq!(
            endpoint_count(&json!({"success":false,"available":true,"total_items":12,"unused_count":4}), "active_count"),
            None
        );
        assert_eq!(
            endpoint_count(&json!({"success":true,"available":false,"total_items":12,"unused_count":4}), "active_count"),
            None
        );
    }

    #[test]
    fn overview_endpoint_link_resets_rankings_to_the_default_list() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let scope_id = app.scope_id;
        let ctx = egui::Context::default();
        let ranking_id = Desktop::endpoint_rankings_id(scope_id, "failing");
        ctx.data_mut(|data| data.insert_temp(ranking_id, true));

        app.open_endpoint_group(&ctx, EndpointSummaryAction::Failing);

        assert_eq!(app.current(), "Endpoint analytics");
        assert_eq!(app.endpoint_scope, "failing");
        assert_eq!(
            ctx.data(|data| data.get_temp::<bool>(ranking_id)),
            Some(false),
            "overview drill-down opens the list presentation"
        );
    }

    #[test]
    fn page_outcomes_keep_unknown_results_and_http_failures_separate() {
        let snapshot = json!({"timeline": [
            {"success":true,"status_code":200}, {"success":false,"status_code":200},
            {"status_code":503}, {"error_type":"outcome_unknown","status_code":504},
            {"status_code":200}
        ]});
        assert_eq!(super::request_page_outcomes(&snapshot), [1, 2, 2]);
    }

    #[test]
    fn endpoint_benchmarks_localize_missing_measurements() {
        for (locale, expected) in [
            (
                Locale::English,
                [
                    "p95 ≈5.0 ms",
                    "p50 unknown · p99 unknown",
                    "2 calls",
                    "success unknown",
                ],
            ),
            (
                Locale::Czech,
                [
                    "p95 ≈5.0 ms",
                    "p50 neznámé · p99 neznámé",
                    "2 volání",
                    "úspěšnost neznámá",
                ],
            ),
        ] {
            let mut app = Desktop::ready_for_test();
            app.locale = locale;
            app.snapshot_view = "Endpoint analytics".into();
            app.snapshot = Some(json!({"items": [
                {"name": "mcp.example", "type": "mcp", "calls": 2, "p95_ms": 5.0}
            ]}));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 650.0),
                )),
                ..Default::default()
            };
            let output = crate::run_ui_frame(&ctx, input, |ui| {
                app.render_endpoint_benchmarks(ui);
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for expected in expected {
                assert!(
                    nodes.iter().any(|(_, node)| {
                        node.label()
                            .or_else(|| node.value())
                            .is_some_and(|text| text.contains(expected))
                    }),
                    "Missing benchmark text {expected:?} for {locale:?}"
                );
            }
        }
    }

    #[test]
    fn endpoint_traffic_reports_known_success_and_unknown_outcomes_in_both_languages() {
        use crate::settings::Locale;
        let partial = json!({"calls":10,"unknown_calls":9,"success_rate":100.0});
        let all_unknown = json!({"calls":10,"unknown_calls":10,"success_rate":null});
        let complete = json!({"calls":10,"unknown_calls":0,"success_rate":0.0});
        assert_eq!(endpoint_traffic_success_text(Locale::English,&partial), "known-outcome success 100.0% · 9 unknown outcomes");
        assert_eq!(endpoint_traffic_success_text(Locale::Czech,&partial), "úspěšnost známých výsledků 100.0% · 9 neznámých výsledků");
        assert_eq!(endpoint_traffic_success_text(Locale::English,&all_unknown), "success unknown · 10 unknown outcomes");
        assert_eq!(endpoint_traffic_success_text(Locale::English,&complete), "success 0.0%");
    }

    #[test]
    fn endpoint_benchmarks_apply_failing_scope_before_ranking() {
        let mut app = Desktop::ready_for_test();
        app.snapshot_view = "Endpoint analytics".into();
        app.endpoint_scope = "failing".into();
        app.snapshot = Some(json!({"items": [
            {"name":"busy-1","type":"endpoint","calls":1000,"p95_ms":900,"issues":[]},
            {"name":"busy-2","type":"endpoint","calls":900,"p95_ms":800,"issues":[]},
            {"name":"busy-3","type":"endpoint","calls":800,"p95_ms":700,"issues":[]},
            {"name":"busy-4","type":"endpoint","calls":700,"p95_ms":600,"issues":[]},
            {"name":"busy-5","type":"endpoint","calls":600,"p95_ms":500,"issues":[]},
            {"name":"rare-failing","type":"endpoint","calls":1,"fail_calls":0,"p95_ms":1,"issues":["failing"]}
        ]}));
        let ctx = egui::Context::default();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.render_endpoint_benchmarks(ui),
        );
        let text = output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => Some(text.galley.text().to_owned()),
                _ => None,
            })
            .collect::<Vec<_>>()
            .join("\n");

        assert!(text.contains("rare-failing"));
        for unrelated in ["busy-1", "busy-2", "busy-3", "busy-4", "busy-5"] {
            assert!(!text.contains(unrelated), "unexpected ranking row: {unrelated}");
        }
    }

    #[test]
    fn endpoint_summary_shows_measured_counts_and_fail_closed_states_in_en_and_cz() {
        for (locale, expected) in [
            (
                Locale::English,
                [
                    "Endpoint totals",
                    "All projects",
                    "Stored since reset",
                    "Counts include manual reads.",
                    "All · 12",
                    "Active · 8",
                    "Failing · 2",
                    "Slow · 3",
                    "Unused · 4",
                ],
            ),
            (
                Locale::Czech,
                [
                    "Souhrn endpointů",
                    "Všechny projekty",
                    "Od vynulování statistik",
                    "Počty zahrnují i ruční čtení.",
                    "Vše · 12",
                    "Aktivní · 8",
                    "Chybující · 2",
                    "Pomalé · 3",
                    "Nepoužívané · 4",
                ],
            ),
        ] {
            let context = egui::Context::default();
            context.enable_accesskit();
            let snapshot = json!({
                "success": true,
                "available": true,
                "window": "stored_since_reset",
                "total_items": 12,
                "active_count": 8,
                "unused_count": 4,
                "slow_count": 3,
                "failing_count": 2
            });
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(390.0, 650.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    render_endpoint_summary(ui, locale, Some(&snapshot), true, "all", true);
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
            for value in expected {
                assert!(
                    labels.iter().any(|label| label.contains(value)),
                    "Missing endpoint summary label {value:?} for {locale:?}: {labels:?}"
                );
            }
        }

        let context = egui::Context::default();
        context.enable_accesskit();
        let unavailable = json!({"success": false, "total_items": 0});
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 650.0),
                )),
                ..Default::default()
            },
            |ui| {
                render_endpoint_summary(ui, Locale::English, Some(&unavailable), true, "all", true);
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
        assert!(labels
            .iter()
            .any(|label| label.contains("could not be loaded")));
        assert!(!labels.iter().any(|label| label.contains("· 0")));

        for locale in [Locale::English, Locale::Czech] {
            let mut app = Desktop::ready_for_test();
            app.locale = locale;
            app.snapshot_view = "Endpoint analytics".into();
            app.snapshot = Some(json!({
                "success": true,
                "available": true,
                "outcome_unknown": true,
                "total_items": 12,
                "active_count": 8,
                "unused_count": 4,
                "slow_count": 3,
                "failing_count": 2,
                "items": [{
                    "name": "partial-row",
                    "type": "endpoint",
                    "calls": 4,
                    "fail_calls": 1,
                    "success_rate": 75.0,
                    "p95_ms": 12.0,
                    "issues": ["failing"]
                }]
            }));
            let context = egui::Context::default();
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(390.0, 650.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    render_endpoint_summary(ui, locale, app.snapshot.as_ref(), true, "all", true);
                    app.render_endpoint_benchmarks(ui);
                },
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let labels = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>();
            let unavailable_label = if locale == Locale::Czech {
                "Součty endpointů nejsou k dispozici."
            } else {
                "Endpoint totals are unavailable."
            };
            assert!(labels.contains(&unavailable_label), "{locale:?}: {labels:?}");
            for count in ["· 12", "· 8", "· 2", "· 3", "· 4"] {
                assert!(!labels.iter().any(|label| label.contains(count)), "{locale:?}: {labels:?}");
            }
            assert!(output.shapes.iter().all(|shape| match &shape.shape {
                egui::Shape::Text(text) => !text.galley.text().contains("partial-row"),
                _ => true,
            }), "unknown outcome must suppress endpoint rankings");
        }
    }

    #[test]
    fn endpoint_summary_actions_set_scope_and_useful_table_sort() {
        for (action, expected_scope, expected_sort, expected_descending) in [
            (EndpointSummaryAction::All, "all", "calls", true),
            (EndpointSummaryAction::Active, "active", "calls", true),
            (EndpointSummaryAction::Unused, "unused", "calls", true),
            (EndpointSummaryAction::Slow, "slow", "p95_ms", true),
            (
                EndpointSummaryAction::Failing,
                "failing",
                "success_rate",
                false,
            ),
        ] {
            let (mut scope, mut sort, mut descending) = ("old".to_owned(), "name".to_owned(), true);
            apply_endpoint_summary_action(action, &mut scope, &mut sort, &mut descending);
            assert_eq!(scope, expected_scope);
            assert_eq!(sort, expected_sort);
            assert_eq!(descending, expected_descending);
        }
    }

    #[test]
    fn request_titles_keep_unknown_keys_in_details() {
        for (locale, knowledge, unknown, missing) in [
            (
                Locale::English,
                "Knowledge search",
                "Other action",
                "Request",
            ),
            (Locale::Czech, "Hledání znalostí", "Jiná akce", "Požadavek"),
        ] {
            let mut app = Desktop::ready_for_test();
            app.locale = locale;
            assert_eq!(app.request_action_title("local_ai_rag"), knowledge);
            assert_eq!(app.request_action_title("future_action"), unknown);
            assert_eq!(app.request_action_title(" "), missing);
            assert!(request_action_label(locale, "future_action").contains("future_action"));
        }
    }

    #[test]
    fn endpoint_filter_labels_localize_without_changing_internal_keys() {
        for (key, czech_label, english_label) in [
            ("all", "Vše", "All"),
            ("active", "Aktivní", "Active"),
            ("unused", "Nepoužívané", "Unused"),
            ("slow", "Pomalé", "Slow"),
            ("failing", "Chybující", "Failing"),
        ] {
            assert_eq!(endpoint_scope_label(Locale::Czech, key), czech_label);
            assert_eq!(endpoint_scope_label(Locale::English, key), english_label);
        }
        assert_eq!(
            endpoint_scope_label(Locale::Czech, "future_scope"),
            "Neznámé"
        );
        assert_eq!(
            endpoint_scope_label(Locale::English, "future_scope"),
            "Unknown"
        );

        assert_eq!(
            endpoint_sort_label(Locale::Czech, "success_rate"),
            "Míra úspěšnosti"
        );
        assert_eq!(
            endpoint_sort_label(Locale::English, "success_rate"),
            "Success rate"
        );
        assert_eq!(endpoint_sort_label(Locale::Czech, "p50_ms"), "Medián (ms)");
        assert_eq!(
            endpoint_sort_label(Locale::English, "future_sort"),
            "Unknown"
        );
        assert_eq!(endpoint_sort_label(Locale::Czech, "future_sort"), "Neznámé");
    }

    #[test]
    fn work_order_status_labels_localize_without_changing_internal_keys() {
        assert_eq!(work_order_status_label(Locale::English, ""), "All states");
        assert_eq!(work_order_status_label(Locale::Czech, ""), "Všechny stavy");
        for (key, english, czech) in [
            ("queued", "Queued", "Ve frontě"),
            ("planning", "Planning", "Plánuje se"),
            ("executing", "In progress", "Probíhá"),
            ("integrating", "Integrating", "Integruje se"),
            ("verifying", "Verifying", "Ověřuje se"),
            ("needs_agent", "Needs an agent", "Vyžaduje agenta"),
            ("partial", "Partial", "Částečně dokončeno"),
            ("complete", "Completed", "Dokončeno"),
            ("failed", "Failed", "Selhalo"),
            ("cancelled", "Cancelled", "Zrušeno"),
        ] {
            assert_eq!(work_order_status_label(Locale::English, key), english);
            assert_eq!(work_order_status_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            work_order_status_label(Locale::English, "future"),
            "Unknown"
        );
        assert_eq!(work_order_status_label(Locale::Czech, "future"), "Neznámé");
    }

    #[test]
    fn request_action_labels_keep_dynamic_keys_visible_and_readable() {
        assert_eq!(
            request_action_label(Locale::English, "local_ai_status"),
            "Hub status"
        );
        assert_eq!(
            request_action_label(Locale::Czech, "local_ai_status"),
            "Stav Hubu"
        );
        assert_eq!(
            request_action_label(Locale::English, "future_action"),
            "Other action · future_action"
        );
        assert_eq!(
            request_action_label(Locale::Czech, "future_action"),
            "Jiná akce · future_action"
        );
        assert_eq!(
            super::translations::async_job_action_label(Locale::Czech, "future_action"),
            "Neznámá akce · future_action"
        );
    }

    #[test]
    fn public_api_route_labels_are_exact_localized_and_distinct() {
        let routes = [
            (
                "/api/command",
                "Command request",
                "Požadavek na příkaz",
            ),
            ("/api/status", "Status request", "Požadavek na stav"),
            (
                "/api/reason",
                "Reasoning request",
                "Požadavek na uvažování",
            ),
            (
                "/api/solve/repo",
                "Repository solve request",
                "Požadavek na řešení repozitáře",
            ),
            (
                "/api/rag/search",
                "RAG search request",
                "Požadavek na hledání RAG",
            ),
            (
                "/api/rag/workspaces",
                "Search indexes",
                "Vyhledávací indexy",
            ),
            (
                "/api/gpu-reservation",
                "GPU reservation",
                "Rezervace GPU",
            ),
            (
                "/api/models",
                "Model inventory request",
                "Požadavek na výpis modelů",
            ),
            (
                "/api/models/resident",
                "Resident models",
                "Modely v paměti",
            ),
            (
                "/api/desktop/resources",
                "Hub resources",
                "Vytížení Hubu",
            ),
        ];
        let mut english = std::collections::BTreeSet::new();
        let mut czech = std::collections::BTreeSet::new();
        for (route, english_label, czech_label) in routes {
            assert_eq!(
                super::known_request_action_label(Locale::English, route),
                Some(english_label)
            );
            assert_eq!(
                super::known_request_action_label(Locale::Czech, route),
                Some(czech_label)
            );
            english.insert(english_label);
            czech.insert(czech_label);
        }
        assert_eq!(english.len(), routes.len());
        assert_eq!(czech.len(), routes.len());
        assert_eq!(
            request_action_label(Locale::English, "/api/future"),
            "Other action · /api/future"
        );
        assert_eq!(
            request_action_label(Locale::Czech, "/api/future"),
            "Jiná akce · /api/future"
        );
        assert_eq!(
            super::known_request_action_label(Locale::English, "<path>"),
            None
        );
        assert_eq!(
            request_action_label(Locale::Czech, "<path>"),
            "Jiná akce · <path>"
        );
    }

    #[test]
    fn fixed_request_filters_localize_and_keep_their_keys() {
        for (key, english, czech) in [
            ("queued", "Queued", "Ve frontě"),
            ("running", "Running", "Běží"),
            ("done", "Completed", "Dokončeno"),
            ("failed", "Failed", "Selhalo"),
            ("cancelled", "Cancelled", "Zrušeno"),
            ("expired", "Expired", "Vypršelo"),
            ("outcome_unknown", "Outcome unknown", "Výsledek neznámý"),
        ] {
            assert_eq!(
                super::translations::async_job_state_label(Locale::English, key),
                english
            );
            assert_eq!(
                super::translations::async_job_state_label(Locale::Czech, key),
                czech
            );
        }
        assert_eq!(
            super::translations::async_job_state_label(Locale::Czech, "future_state"),
            "Neznámý stav · future_state"
        );

        for (key, english, czech) in [
            ("delegate", "Delegate", "Delegovat"),
            ("reason", "Reason", "Odůvodnit"),
            ("review", "Review", "Zkontrolovat"),
            ("review_diff", "Review changes", "Zkontrolovat změny"),
            ("second_opinion", "Second opinion", "Druhý názor"),
            ("compress", "Compress", "Zkrátit"),
            ("route", "Route", "Směrovat"),
            ("batch", "Batch", "Dávka"),
            ("speculative_lint", "Speculative lint", "Předběžná kontrola"),
            ("rag_index", "RAG index", "Index RAG"),
        ] {
            assert_eq!(
                super::translations::async_job_action_label(Locale::English, key),
                english
            );
            assert_eq!(
                super::translations::async_job_action_label(Locale::Czech, key),
                czech
            );
        }
        for (key, english, czech) in [
            ("api_request", "API request", "Požadavek API"),
            ("async_job", "Async job", "Asynchronní úloha"),
        ] {
            assert_eq!(
                super::translations::trace_kind_label(Locale::English, key),
                english
            );
            assert_eq!(
                super::translations::trace_kind_label(Locale::Czech, key),
                czech
            );
        }
        assert_eq!(
            super::translations::trace_kind_label(Locale::Czech, "future_kind"),
            "Neznámý typ stopy · future_kind"
        );
    }
}

#[cfg(test)]
mod trace_policy_disclosure_tests {
    use crate::{settings::Locale, Desktop};
    use eframe::egui;

    #[test]
    fn trace_policy_is_visible_in_english_and_czech_when_tools_are_expanded() {
        for locale in [Locale::English, Locale::Czech] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, view) = crate::view_destination("Trace index").unwrap();
            assert!(app.navigate(page, view));
            app.shell.expanded_actions = true;

            let context = egui::Context::default();
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(530.0, 400.0),
                    )),
                    ..Default::default()
                },
                |ui| app.requests(ui, &context),
            );
            let labels = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>();
            let expected_policy = super::translations::text(locale, super::TRACE_ACCESS_POLICY);
            assert!(labels.iter().any(|label| label == expected_policy));
        }
    }
}

#[cfg(test)]
mod endpoint_filter_combo_accessibility_tests {
    use crate::{settings::Locale, Desktop};
    use eframe::egui;
    use super::translations;

    fn assert_combo(
        locale: Locale,
        label: &str,
        selected_key: &str,
        selected_text: &str,
        options: &[&str],
        is_scope: bool,
    ) {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = locale;
        app.endpoint_scope = if is_scope { selected_key } else { "active" }.into();
        app.endpoint_sort = if is_scope { "name" } else { selected_key }.into();
        let (page, view) = crate::view_destination("Endpoint analytics").unwrap();
        assert!(app.navigate(page, view));

        let context = egui::Context::default();
        context.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 1800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.requests(ui, &context),
            )
        };

        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::ComboBox && node.value() == Some(selected_text)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing selected {label} text: {selected_text}"));

        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let mut opened = None;
        for pressed in [true, false] {
            opened = Some(frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            ));
        }
        let opened_tree = opened.unwrap().platform_output.accesskit_update;
        let settled_tree = frame(&mut app, vec![]).platform_output.accesskit_update;
        let tree = settled_tree
            .or(opened_tree)
            .expect("AccessKit tree after opening a filter");
        let accessible_labels = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>()
            .join(" | ");
        for option in options {
            assert!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some(option)),
                "Missing open {label} option: {option}; accessible labels: {accessible_labels}"
            );
        }
        if is_scope {
            assert_eq!(app.endpoint_scope, selected_key);
        } else {
            assert_eq!(app.endpoint_sort, selected_key);
        }
        assert!(
            app.operations.is_empty(),
            "Opening a filter must not dispatch"
        );
    }

    #[test]
    fn endpoint_scope_and_sort_selected_and_open_labels_are_localized() {
        for (locale, all, active, failing, slow, unused, sort_selected, sort_options) in [
            (
                Locale::English,
                "All · 10",
                "Active · 6",
                "Failing · 2",
                "Slow · 3",
                "Unused · 4",
                "Success rate",
                [
                    "Name",
                    "Type",
                    "Calls",
                    "Success rate",
                    "Median (ms)",
                    "95th percentile (ms)",
                    "99th percentile (ms)",
                ],
            ),
            (
                Locale::Czech,
                "Vše · 10",
                "Aktivní · 6",
                "Chybující · 2",
                "Pomalé · 3",
                "Nepoužívané · 4",
                "Míra úspěšnosti",
                [
                    "Název",
                    "Typ",
                    "Volání",
                    "Míra úspěšnosti",
                    "Medián (ms)",
                    "95. percentil (ms)",
                    "99. percentil (ms)",
                ],
            ),
        ] {
            assert_eq!(
                translations::text(locale, "List"),
                if locale == Locale::English { "List" } else { "Seznam" }
            );
            assert_eq!(
                translations::text(locale, "Rankings"),
                if locale == Locale::English { "Rankings" } else { "Žebříčky" }
            );
            let context = egui::Context::default();
            context.enable_accesskit();
            let snapshot = serde_json::json!({
                "success": true,
                "available": true,
                "window": "stored_since_reset",
                "total_items": 10,
                "active_count": 6,
                "failing_count": 2,
                "slow_count": 3,
                "unused_count": 4
            });
            let output = crate::run_ui_frame(&context, egui::RawInput::default(), |ui| {
                super::render_endpoint_summary(ui, locale, Some(&snapshot), true, "active", true);
            });
            let labels = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>();
            for expected in [all, active, failing, slow, unused] {
                assert!(labels.iter().any(|label| label.contains(expected)), "Missing scope filter {expected:?} for {locale:?}: {labels:?}");
            }
            assert!(!labels.iter().any(|label| label == "Group" || label == "Skupina"));
            assert_combo(
                locale,
                "Endpoint sort",
                "success_rate",
                sort_selected,
                &sort_options,
                false,
            );
        }
    }

    #[test]
    fn constrained_endpoint_options_collapse_controls_and_keep_reset_accessible() {
        for locale in [Locale::English, Locale::Czech] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.endpoint_type = "endpoint".into();
            app.endpoint_sort = "p95_ms".into();
            app.endpoint_desc = false;
            app.filter = "/api".into();
            let (page, view) = crate::view_destination("Endpoint analytics").unwrap();
            assert!(app.navigate(page, view));
            app.snapshot_view = "Endpoint analytics".into();
            app.snapshot = Some(serde_json::json!({
                "success": true,
                "available": true,
                "window": "stored_since_reset",
                "total_items": 10,
                "active_count": 6,
                "failing_count": 2,
                "slow_count": 3,
                "unused_count": 4
            }));

            let context = egui::Context::default();
            context.enable_accesskit();
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(530.0, 400.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.requests(ui, &context),
                )
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
            };
            let bounds = |nodes: &[(egui::accesskit::NodeId, egui::accesskit::Node)],
                          predicate: &dyn Fn(&egui::accesskit::Node) -> bool| {
                nodes.iter()
                    .find(|(_, node)| predicate(node))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("missing compact endpoint control for {locale:?}"))
            };
            let initial = frame(&mut app, vec![]);
            let initial_labels = initial
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>();
            for (key, count) in [
                ("All", 10),
                ("Active", 6),
                ("Failing", 2),
                ("Slow", 3),
                ("Unused", 4),
            ] {
                let label = format!("{} · {count}", translations::text(locale, key));
                assert!(initial_labels.contains(&label.as_str()), "group count missing: {label}");
            }
            assert!(initial_labels.contains(&translations::text(locale, "List")));
            assert!(initial_labels.contains(&translations::text(locale, "Rankings")));
            let active_options = translations::text(locale, "Filter & sort · active");
            assert!(initial_labels.contains(&active_options));
            assert!(initial_labels.contains(&translations::text(locale, "Reset filters")));
            for hidden in ["Kind", "Order by"] {
                assert!(!initial_labels.contains(&translations::text(locale, hidden)));
            }
            assert!(initial_labels.contains(&translations::text(locale, "Manage statistics")));

            let options_bounds = bounds(&initial, &|node| {
                node.label().or_else(|| node.value()) == Some(active_options)
            });
            let options_pos = egui::pos2(
                ((options_bounds.x0 + options_bounds.x1) / 2.0) as f32,
                ((options_bounds.y0 + options_bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(options_pos),
                        egui::Event::PointerButton {
                            pos: options_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            let opened = frame(&mut app, vec![]);
            let opened_labels = opened
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>();
            for visible in ["Kind", "Order by", "Manage statistics"] {
                assert!(opened_labels.contains(&translations::text(locale, visible)), "missing option {visible} for {locale:?}");
            }
            let order_label = bounds(&opened, &|node| {
                node.label().or_else(|| node.value()) == Some(translations::text(locale, "Order by"))
            });
            let sort_choice = bounds(&opened, &|node| {
                node.role() == egui::Role::ComboBox && node.value() == Some("p95 (ms)")
            });
            let descending = bounds(&opened, &|node| {
                node.label().or_else(|| node.value())
                    == Some(translations::text(locale, "Descending"))
            });
            assert!(
                (((order_label.y0 + order_label.y1) / 2.0)
                    - ((sort_choice.y0 + sort_choice.y1) / 2.0))
                    .abs()
                    <= 1.0,
                "Order by should stay beside its choice at 530 px: {order_label:?} {sort_choice:?}"
            );
            assert!(descending.x0 >= 0.0 && descending.x1 <= 530.0);
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(options_pos),
                        egui::Event::PointerButton {
                            pos: options_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            let collapsed = frame(&mut app, vec![]);
            let reset_bounds = bounds(&collapsed, &|node| {
                node.label().or_else(|| node.value()) == Some(translations::text(locale, "Reset filters"))
            });
            let reset_pos = egui::pos2(
                ((reset_bounds.x0 + reset_bounds.x1) / 2.0) as f32,
                ((reset_bounds.y0 + reset_bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(reset_pos),
                        egui::Event::PointerButton {
                            pos: reset_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            assert_eq!(app.endpoint_scope, "all");
            assert_eq!(app.endpoint_type, "all");
            assert_eq!(app.endpoint_sort, "calls");
            assert!(app.endpoint_desc);
            assert!(app.filter.is_empty());

            app.endpoint_type = "endpoint".into();
            app.filter = "/api".into();
            let wide = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 400.0),
                    )),
                    ..Default::default()
                },
                |ui| app.requests(ui, &context),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes;
            assert!(
                wide.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value())
                        == Some(translations::text(locale, "Reset filters"))
                }),
                "wide endpoint layout must expose reset for active filters: {locale:?}"
            );
        }
    }
}

#[cfg(test)]
mod retained_result_tests {
    use super::{retained_result_outcome, retained_result_summary};
    use crate::{Completed, Desktop};
    use crate::egui::{self, accesskit::Role, Pos2, RawInput, Rect};
    use serde_json::json;

    #[test]
    fn model_admission_summary_explains_only_confirmed_known_failures() {
        use crate::settings::Locale;
        let value = json!({"success":false,"operation_not_started":true,
            "error_code":"basalt_model_pack_missing","error":"private path C:/secret"});
        let result = Ok(value.clone());
        assert_eq!(super::retained_result_summary_locale(&result, Locale::English),
            "Model not started. The configured Basalt model pack is missing.");
        assert_eq!(super::retained_result_summary_locale(&result, Locale::Czech),
            "Model nebyl spuštěn. Nastavený balík modelu Basalt chybí.");
        let mut uncertain = value.clone();
        uncertain["outcome_unknown"] = json!(true);
        assert!(super::retained_result_summary_locale(&Ok(uncertain), Locale::English)
            .contains("could not be confirmed"));
        let mut unconfirmed = value;
        unconfirmed["operation_not_started"] = json!(false);
        let summary = super::retained_result_summary_locale(&Ok(unconfirmed), Locale::English);
        assert!(!summary.contains("Basalt") && !summary.contains("secret"));
    }

    #[test]
    fn retained_result_summary_omits_request_identity_and_keeps_failure_state() {
        let result = Ok(json!({
            "success": false,
            "request_id": "internal-123",
            "error": "permission denied"
        }));
        assert_eq!(retained_result_outcome(&result), "Failed");
        let summary = retained_result_summary(&result);
        assert_eq!(
            summary,
            "The service reported a failure. Refresh to inspect the current state."
        );
        assert!(!summary.contains("internal-123"));
    }

    #[test]
    fn retained_result_summary_marks_unknown_outcomes() {
        for result in [
            Err("outcome unknown: worker disconnected".to_owned()),
            Err("OUTCOME UNKNOWN after connection loss".to_owned()),
            Ok(json!({"success":false,"outcome_unknown":true})),
            Ok(json!({"success":false,"error_type":"outcome_unknown"})),
        ] {
            assert_eq!(retained_result_outcome(&result), "Outcome unknown");
            assert_eq!(
                retained_result_summary(&result),
                "The operation outcome could not be confirmed. Refresh to verify its current state."
            );
        }
    }

    #[test]
    fn retained_result_error_details_do_not_render_arbitrary_text() {
        let result = Err("x".repeat(2_100));
        let detail = retained_result_summary(&result);
        assert_eq!(
            detail,
            "The operation failed. Refresh to retry or verify its current state."
        );
    }

    #[test]
    fn retained_result_success_summary_uses_only_safe_counts() {
        let result = Ok(json!({
            "success": true,
            "count": 3,
            "summary": "{\"request_id\":\"internal-123\"}"
        }));
        assert_eq!(retained_result_summary(&result), "count: 3");
    }

    #[test]
    fn retained_result_details_never_expose_serialized_errors_or_request_ids() {
        let transport_error = Err(r#"{"error":"failed","request_id":"internal-123"}"#.to_owned());
        let response_error = Ok(json!({
            "success": false,
            "error": "request_id=internal-123 {\"payload\":\"secret\"}"
        }));

        for result in [&transport_error, &response_error] {
            let detail = retained_result_summary(result);
            assert!(!detail.contains("internal-123"));
            assert!(!detail.contains("request_id"));
            assert!(!detail.contains("payload"));
        }
    }

    #[test]
    fn retained_results_keep_an_older_warning_visible() {
        let mut app = Desktop::ready_for_test();
        for request_id in 1..=9 {
            app.background_results.insert(
                request_id,
                Completed {
                    request_id,
                    scope_id: app.scope_id,
                    view_id: app.view_id,
                    label: format!("Background result {request_id}"),
                    result: if request_id == 1 {
                        Err("Outcome unknown".into())
                    } else {
                        Ok(json!({"success": true, "count": request_id}))
                    },
                    probe: false,
                    live: false,
                },
            );
        }

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, RawInput::default(), |ui| {
            app.render_retained_results(ui)
        });
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let has_label = |label| nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some(label)
        });
        assert!(has_label("Background result 1"));
        assert!(has_label("Background result 9"));
        assert!(!has_label("Background result 2"));
        let (_, button) = nodes
            .iter()
            .find(|(_, node)| node.role() == Role::Button && node.label() == Some("Open all results (9)"))
            .expect("full results must be reachable beside the preview");
        let bounds = button.bounds().unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let events = vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
                },
            ];
            let input = RawInput { events, ..Default::default() };
            let _ = crate::run_ui_frame(&ctx, input, |ui| app.render_retained_results(ui));
        }
        assert!(app.shell.results_open);
        assert_eq!(app.background_results.len(), 9);
        // All-success previews can stay folded; the Czech action must still be visible.
        app.locale = crate::settings::Locale::Czech;
        app.background_results.get_mut(&1).unwrap().result = Ok(json!({"success": true}));
        let output = crate::run_ui_frame(&ctx, RawInput::default(), |ui| {
            app.render_retained_results(ui)
        });
        assert!(output.platform_output.accesskit_update.unwrap().nodes.iter().any(|(_, node)| {
            node.role() == Role::Button && node.label() == Some("Otevřít všechny výsledky (9)")
        }));
    }

    #[test]
    fn retained_results_do_not_add_a_small_nested_scroll_area() {
        let mut app = Desktop::ready_for_test();
        for request_id in 1..=8 {
            app.background_results.insert(
                request_id,
                Completed {
                    request_id,
                    scope_id: app.scope_id,
                    view_id: app.view_id,
                    label: format!("Background result {request_id}"),
                    result: Ok(json!({"success":true,"count":request_id})),
                    probe: false,
                    live: false,
                },
            );
        }

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(&ctx, RawInput::default(), |ui| app.render_retained_results(ui))
                .platform_output.accesskit_update.unwrap().nodes
        };
        let collapsed = render(&mut app);
        assert!(collapsed.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Retained background results (8)")
        }));
        assert!(!collapsed.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Background result 8")
        }));
        app.background_results.get_mut(&8).unwrap().result = Err("Outcome unknown".into());
        let warnings = render(&mut app);
        assert!(warnings.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Background result 8")
        }));
        app.background_results.get_mut(&8).unwrap().result = Ok(json!({"success":true}));
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(
            &ctx,
            RawInput {
                screen_rect: Some(Rect::from_min_size(Pos2::ZERO, egui::vec2(800.0, 180.0))),
                ..Default::default()
            },
            |ui| app.render_retained_results(ui),
        );
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let scrollbars = nodes
            .iter()
            .filter(|(_, node)| node.role() == Role::ScrollBar)
            .count();
        assert_eq!(scrollbars, 0, "result summaries must use parent page scroll");
        for request_id in 1..=8 {
            let label = format!("Background result {request_id}");
            assert!(nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value()) == Some(label.as_str())
            }));
        }
    }
}

#[cfg(test)]
mod request_history_filter_tests {
    use super::{
        request_action_counts, request_history_filter_count, records, translations, Desktop,
        RequestPanel, egui,
    };
    use crate::settings::Locale;

    #[test]
    fn compact_history_filter_labels_are_localized() {
        for (key, english, czech) in [
            ("All", "All", "Vše"),
            ("Failures", "Failures", "Selhání"),
            ("Other statuses", "Other statuses", "Ostatní stavy"),
            ("All HTTP statuses", "All HTTP statuses", "Všechny stavy HTTP"),
            ("Active filters", "Active filters", "Aktivní filtry"),
            ("More filters", "More filters", "Další filtry"),
            ("Sort & page", "Sort & page", "Řazení a stránka"),
            ("Search", "Search", "Hledat"),
            ("Search requests", "Search requests", "Hledat požadavky"),
        ] {
            assert_eq!(translations::text(Locale::English, key), english);
            assert_eq!(translations::text(Locale::Czech, key), czech);
        }
    }

    #[test]
    fn active_filter_count_covers_search_status_action_period_and_details() {
        let fields = records::RequestFields::default();
        assert_eq!(request_history_filter_count(&fields, "", "all", "", ""), 0);
        assert_eq!(request_history_filter_count(&fields, "needle", "all", "", ""), 1);
        assert_eq!(request_history_filter_count(&fields, "", "failed", "", ""), 1);
        assert_eq!(request_history_filter_count(&fields, "", "4xx", "action", "7d"), 3);

        let mut details = records::RequestFields::default();
        details.agent = "agent".into();
        details.route = "/api/reason".into();
        assert_eq!(request_history_filter_count(&details, "", "all", "", ""), 2);
    }

    #[test]
    fn default_request_status_is_presented_as_all_http_statuses() {
        for locale in [Locale::English, Locale::Czech] {
            let context = egui::Context::default();
            context.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, view) = super::view_destination("Requests").unwrap();
            assert!(app.navigate(page, view));
            app.snapshot_view = "Requests".into();
            app.snapshot = Some(serde_json::json!({"enabled":true,"timeline":[]}));
            let output = crate::run_ui_frame(&context, Default::default(), |ui| {
                app.requests(ui, &context)
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let selected = nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::ComboBox
                    && node.value() == Some(translations::text(locale, "All HTTP statuses"))
            });
            assert!(selected, "missing all-status scope label for {locale:?}");
        }
    }

    #[test]
    fn selected_failed_status_is_localized_and_unknown_status_uses_fallback() {
        for (locale, failed_label, fallback_label) in [
            (Locale::English, "Failures", "Other statuses"),
            (Locale::Czech, "Selhání", "Ostatní stavy"),
        ] {
            let context = egui::Context::default();
            context.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let (page, view) = super::view_destination("Requests").unwrap();
            assert!(app.navigate(page, view));
            app.snapshot_view = "Requests".into();
            app.snapshot = Some(serde_json::json!({"enabled":true,"timeline":[]}));
            let render_status_value = |app: &mut Desktop| {
                crate::run_ui_frame(&context, Default::default(), |ui| {
                    app.requests(ui, &context)
                })
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.role() == egui::accesskit::Role::ComboBox
                        && node.value() == Some(if app.request_status == "failed" {
                            failed_label
                        } else {
                            fallback_label
                        })
                })
            };

            app.request_status = "failed".into();
            assert!(render_status_value(&mut app), "failed label missing for {locale:?}");
            app.request_status = "future_status".into();
            assert!(render_status_value(&mut app), "fallback label missing for {locale:?}");
        }
    }

    #[test]
    fn action_endpoint_filter_is_primary_wrapped_and_counts_loaded_rows() {
        for width in [390.0, 535.0, 1200.0] {
            for locale in [Locale::English, Locale::Czech] {
                let context = egui::Context::default();
                context.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                app.repo = "/repo".into();
                let (page, view) = super::view_destination("Requests").unwrap();
                assert!(app.navigate(page, view));
                app.snapshot_view = "Requests".into();
                app.snapshot = Some(serde_json::json!({
                    "success": true,
                    "enabled": true,
                    "timeline": [
                        {"request_id":"r1", "action":"local_ai_repo", "status_code":200},
                        {"request_id":"r2", "action":"local_ai_repo", "status_code":500},
                        {"request_id":"r3", "action":"/api/reason", "status_code":422}
                    ],
                    "has_more": false
                }));
                let snapshot = app.snapshot.as_ref().unwrap();
                assert_eq!(request_action_counts(snapshot).0, 3);

                let frame = |app: &mut Desktop| {
                    crate::run_ui_frame(
                        &context,
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(width, 760.0),
                            )),
                            ..Default::default()
                        },
                        |ui| app.requests(ui, &context),
                    )
                    .platform_output
                    .accesskit_update
                    .unwrap()
                    .nodes
                };
                let _ = frame(&mut app);
                let nodes = frame(&mut app);
                let localized = |key| translations::text(locale, key);
                let all_actions = format!("{} (3)", localized("All actions"));
                let action_nodes = || {
                    nodes
                        .iter()
                        .filter(|(_, node)| {
                            node.role() == egui::accesskit::Role::ComboBox
                                && node.value() == Some(all_actions.as_str())
                        })
                        .collect::<Vec<_>>()
                };
                let action_control = action_nodes();
                assert_eq!(action_control.len(), 1, "one primary action selector at {width}px");
                let action_bounds = action_control[0]
                    .1
                    .bounds()
                    .expect("visible primary action selector");
                let bound_for = |label: &str| {
                    nodes
                        .iter()
                        .find(|(_, node)| {
                            node.label().or_else(|| node.value()) == Some(label)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .unwrap_or_else(|| panic!("missing {label:?} at {width}px"))
                };
                let combo_bounds_for_value = |value: &str| {
                    nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::ComboBox
                                && node.value() == Some(value)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .unwrap_or_else(|| panic!("missing combobox value {value:?} at {width}px"))
                };
                let filters_header = bound_for(localized("Model, project, agent and route"));
                let search_bounds = nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::TextInput
                            && node.labelled_by().iter().any(|label_id| {
                                nodes.iter().any(|(id, label)| {
                                    id == label_id
                                        && (label.label() == Some(localized("Search requests"))
                                            || label.value() == Some(localized("Search requests")))
                                })
                            })
                    })
                    .and_then(|(_, node)| node.bounds())
                    .expect("one accessible request search field");
                if width >= 760.0 {
                    let toolbar_bounds = bound_for(localized("Sorting, page size and ID"));
                    assert!(
                        (((search_bounds.y0 + search_bounds.y1) / 2.0)
                            - ((toolbar_bounds.y0 + toolbar_bounds.y1) / 2.0))
                            .abs()
                            <= 2.0,
                        "search shares second toolbar row at {width}px"
                    );
                } else {
                    assert!(search_bounds.y0 <= filters_header.y0, "search precedes secondary controls at {width}px");
                }
                assert!(
                    action_bounds.y1 < filters_header.y0,
                    "primary action selector must precede advanced filters at {width}px"
                );
                for key in ["All", "Failures"] {
                    let label = localized(key);
                    assert!(nodes.iter().any(|(_, node)| {
                        node.label().or_else(|| node.value()) == Some(label)
                    }), "missing {label:?} at {width}px");
                }
                let has_primary_reset = nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some(localized("Reset filters"))
                });
                assert_eq!(
                    has_primary_reset,
                    false,
                    "reset is omitted when no filters or page offset are active at {width}px"
                );
                let status_control = combo_bounds_for_value(localized("All HTTP statuses"));
                let period_control = combo_bounds_for_value(localized(
                    records::request_period_label(&app.request_period),
                ));
                let status_accessible_name = format!(
                    "{}: {}",
                    localized("Request status"),
                    localized("All HTTP statuses")
                );
                let period_accessible_name = format!(
                    "{}: {}",
                    localized("Time period"),
                    localized(records::request_period_label(&app.request_period))
                );
                let action_accessible_name = format!(
                    "{}: {all_actions}",
                    localized("Actions on this page")
                );
                for (name, bounds) in [
                    ("Request status control", status_control),
                    ("Time period control", period_control),
                ] {
                    assert!(
                        bounds.y0 >= 0.0 && bounds.y1 <= 760.0,
                        "{name} must be visible in the first viewport at {width}px: {bounds:?}"
                    );
                }
                assert!(nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::ComboBox
                        && node.label() == Some(status_accessible_name.as_str())
                }), "status selector keeps accessible label at {width}px");
                assert!(nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::ComboBox
                        && node.label() == Some(period_accessible_name.as_str())
                }), "period selector keeps accessible label at {width}px");
                assert!(nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::ComboBox
                        && node.label() == Some(action_accessible_name.as_str())
                }), "action selector keeps accessible label at {width}px");
                if width >= 1000.0 {
                    assert!(
                        (action_bounds.y0 - status_control.y0).abs() <= 1.0
                            && (status_control.y0 - period_control.y0).abs() <= 1.0,
                        "action, status and period controls share primary row: {action_bounds:?} {status_control:?} {period_control:?}"
                    );
                } else if width >= 535.0 {
                    assert!(
                        (action_bounds.y0 - status_control.y0).abs() <= 1.0
                            && (status_control.y0 - period_control.y0).abs() <= 1.0,
                        "action, status and period controls fit same compact row: {action_bounds:?} {status_control:?} {period_control:?}"
                    );
                }

                let panel_id = egui::Id::unique(("request_history_panel", app.scope_id));
                context.data_mut(|data| data.insert_temp(panel_id, RequestPanel::Filters));
                let expanded = frame(&mut app);
                let duplicates = expanded
                    .iter()
                    .filter(|(_, node)| {
                        node.role() == egui::accesskit::Role::ComboBox
                            && node.value() == Some(all_actions.as_str())
                    })
                    .count();
                assert_eq!(duplicates, 1, "advanced filters must not duplicate action selector");

                app.request_action = "local_ai_repo".into();
                let active_filter_nodes = frame(&mut app);
                let active_filter_reset = active_filter_nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some(localized("Reset filters"))
                });
                assert_eq!(
                    active_filter_reset,
                    width >= 600.0,
                    "active reset is in the main filter row only when it fits at {width}px"
                );
                assert_eq!(
                    request_history_filter_count(
                        &app.request_fields,
                        &app.filter,
                        &app.request_status,
                        &app.request_action,
                        &app.request_period,
                    ),
                    1
                );
                app.reset_request_filters();
                assert!(app.request_action.is_empty());
                assert_eq!(app.request_status, "all");
                assert_eq!(app.request_period, "");
                assert_eq!(app.repo, "/repo", "reset must preserve selected project scope");
            }
        }
    }
}

#[cfg(test)]
mod async_job_layout_tests {
    use super::{async_job_scope_label, async_job_time_label, translations, Desktop, egui};
    use crate::settings::Locale;

    #[test]
    fn async_job_scope_and_time_labels_are_compact_and_localized() {
        assert_eq!(
            async_job_scope_label(Locale::Czech, "  "),
            "Není vybrán žádný repozitář"
        );
        assert_eq!(
            async_job_scope_label(Locale::Czech, "/repo"),
            "Inventář je omezen na vybraný repozitář: /repo"
        );
        assert_eq!(
            async_job_time_label(
                Locale::English,
                "created_at",
                "Created",
                &serde_json::json!(400.0),
                Some(1000.0),
            ),
            "Created: 10 min ago"
        );
        assert_eq!(
            async_job_time_label(
                Locale::Czech,
                "created_at",
                "Created",
                &serde_json::json!(400.0),
                Some(1000.0),
            ),
            "Vytvořeno: před 10 min"
        );
        for (key, english, czech) in [
            ("State", "State", "Stav"),
            ("Action", "Action", "Akce"),
            ("Period", "Period", "Období"),
            ("List options", "List options", "Možnosti seznamu"),
        ] {
            assert_eq!(translations::text(Locale::English, key), english);
            assert_eq!(translations::text(Locale::Czech, key), czech);
        }
    }

    #[test]
    fn czech_async_job_view_keeps_two_rows_visible_in_compact_window() {
        let context = egui::Context::default();
        context.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = Locale::Czech;
        app.repo.clear();
        let (page, view) = super::view_destination("Async jobs").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Async jobs".into();
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs_f64();
        app.snapshot = Some(serde_json::json!({
            "success": true,
            "has_more": false,
            "async_jobs": [
                {
                    "job_id": "layout-running-01",
                    "task_id": "layout-task-01",
                    "action": "review_diff",
                    "state": "running",
                    "attempts": 2,
                    "created_at": now - 642.0,
                    "updated_at": now - 18.0,
                    "progress_available": true,
                    "progress_percent": 68.0,
                    "cancel_requested": true,
                    "error_available": false
                },
                {
                    "job_id": "layout-queued-02",
                    "task_id": "layout-task-02",
                    "action": "rag_index",
                    "state": "queued",
                    "attempts": 0,
                    "created_at": now - 94.0,
                    "updated_at": now - 94.0,
                    "progress_available": false,
                    "cancel_requested": false,
                    "error_available": false
                }
            ]
        }));

        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::pos2(80.0, 90.0),
                        egui::vec2(720.0, 510.0),
                    )),
                    ..Default::default()
                },
                |ui| app.requests(ui, &context),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
        };
        let _ = frame(&mut app);
        let nodes = frame(&mut app);
        let visible_state = |label: &str| {
            nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("missing visible state {label:?}"))
        };
        let running = visible_state("Běží");
        let queued = visible_state("Ve frontě");
        assert!(running.y1 < queued.y0, "job rows need distinct vertical positions");
        assert!(queued.y1 <= 545.0, "second result must appear above y=545: {queued:?}");
        for label in [
            "Stav: Všechny stavy",
            "Akce: Všechny akce",
            "Období: Celé období",
        ] {
            assert!(nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::ComboBox
                    && node.label() == Some(label)
            }), "filter must retain accessible name {label:?}");
        }
        let line_bounds = [
            running,
            visible_state("Zkontrolovat změny"),
            nodes
                .iter()
                .find(|(_, node)| {
                    node.label()
                        .or_else(|| node.value())
                        .is_some_and(|label| label.starts_with("Aktualizováno: před "))
                })
                .and_then(|(_, node)| node.bounds())
                .expect("updated time in primary row"),
            visible_state("68%"),
            visible_state("Otevřít detail"),
        ];
        let line_top = line_bounds.iter().map(|bounds| bounds.y0).fold(f64::INFINITY, f64::min);
        let line_bottom = line_bounds.iter().map(|bounds| bounds.y1).fold(f64::NEG_INFINITY, f64::max);
        assert!(line_bottom - line_top <= 40.0, "primary job row should stay compact: {line_bounds:?}");
        assert!(nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Není vybrán žádný repozitář")
        }));
        assert!(!nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::ComboBox
                && node.value() == Some("50 řádků")
        }), "advanced options stay collapsed by default");

        app.repo = "/selected/repo".into();
        app.async_job_state = "failed".into();
        app.async_job_action = "review".into();
        app.async_job_offset = 50;
        app.reset_async_job_filters();
        assert_eq!(app.repo, "/selected/repo", "reset keeps repository scope");
        assert_eq!(app.async_job_offset, 0, "reset returns to first page");
        assert!(app.async_job_state.is_empty());
        assert!(app.async_job_action.is_empty());
    }

    #[test]
    fn async_job_reset_button_restores_defaults_and_refreshes_first_page() {
        let context = egui::Context::default();
        context.enable_accesskit();
        context.memory_mut(|memory| memory.set_everything_is_visible(true));
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/selected/repo".into();
        let (page, view) = super::view_destination("Async jobs").unwrap();
        app.page = page;
        app.view = view;
        app.snapshot_view = "Async jobs".into();
        app.snapshot = Some(serde_json::json!({
            "success": true,
            "has_more": false,
            "async_jobs": []
        }));
        app.async_job_state = "failed".into();
        app.async_job_action = "review".into();
        app.async_job_since_seconds = 86400;
        app.async_job_limit = 25;
        app.async_job_offset = 50;
        app.async_job_sort = "updated_at".into();
        app.async_job_descending = false;

        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.requests(ui, &context),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
        };
        let _ = frame(&mut app, vec![]);
        let nodes = frame(&mut app, vec![]);
        let reset = nodes
            .iter()
            .find(|(_, node)| {
                node.label().or_else(|| node.value())
                    == Some(translations::text(app.locale, "Reset filters"))
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Async jobs reset button must be visible");
        let reset_pos = egui::pos2(
            ((reset.x0 + reset.x1) / 2.0) as f32,
            ((reset.y0 + reset.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(reset_pos),
                    egui::Event::PointerButton {
                        pos: reset_pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }

        assert_eq!(app.repo, "/selected/repo");
        assert!(app.async_job_state.is_empty());
        assert!(app.async_job_action.is_empty());
        assert_eq!(app.async_job_since_seconds, 0);
        assert_eq!(app.async_job_limit, 50);
        assert_eq!(app.async_job_offset, 0);
        assert_eq!(app.async_job_sort, "created_at");
        assert!(app.async_job_descending);
        assert_eq!(app.operations.len(), 1);
        let request = app.async_job_inventory_request();
        assert_eq!(
            request["args"],
            serde_json::json!({
                "action": "inventory",
                "root": "/selected/repo",
                "state": "",
                "job_action": "",
                "since_seconds": 0,
                "limit": 50,
                "offset": 0,
                "sort": "created_at",
                "descending": true,
            })
        );
        let (expected_key, mutating) = crate::request_operation_key(&request);
        assert!(!mutating);
        assert_eq!(app.operations[0].key, expected_key);
    }
}
