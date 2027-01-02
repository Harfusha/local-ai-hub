//! An aggregate Home from the already loaded, global light status snapshot.
use super::*;
use crate::settings;
use crate::views::requests::EndpointSummaryAction;

#[path = "i18n/home_global.rs"]
mod translations;

const PROJECT_PAGE_SIZE: usize = 8;
const REQUEST_PREVIEW: usize = 3;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum HomePanel {
    #[default]
    Live,
    Usage,
    Requests,
    Projects,
    Tools,
}

#[cfg(test)]
pub(crate) fn select_usage_panel_for_visual_review(ctx: &egui::Context, scope_id: u64) {
    let panel_id = egui::Id::unique(("home_panel", scope_id));
    ctx.data_mut(|data| data.insert_temp(panel_id, HomePanel::Usage));
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) enum OverviewRowTarget {
    CurrentWorkRequest(String),
    RecentRequest(String),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct OverviewRestoreTarget {
    panel: HomePanel,
    row: OverviewRowTarget,
}

fn overview_warming_refresh_state(
    snapshot_warming: Option<bool>,
    attempted: bool,
) -> (bool, bool) {
    match (snapshot_warming, attempted) {
        (Some(false), _) => (false, false),
        (Some(true), false) => (false, true),
        _ => (attempted, false),
    }
}

fn overview_warming_retry_due(now: f64, next_retry: Option<f64>) -> bool {
    next_retry.is_some_and(|at| now >= at)
}

pub(super) fn home_panel_scroll_key(ctx: &egui::Context, scope_id: u64) -> &'static str {
    match ctx
        .data(|data| data.get_temp::<HomePanel>(egui::Id::unique(("home_panel", scope_id))))
        .unwrap_or_default()
    {
        HomePanel::Live => "live",
        HomePanel::Usage => "usage",
        HomePanel::Requests => "requests",
        HomePanel::Projects => "projects",
        HomePanel::Tools => "tools",
    }
}

fn overview_restore_target_id(scope_id: u64) -> egui::Id {
    egui::Id::unique(("overview_restore_target", scope_id))
}

fn save_overview_restore_target(
    ctx: &egui::Context,
    scope_id: u64,
    panel: HomePanel,
    row: OverviewRowTarget,
) {
    ctx.data_mut(|data| {
        data.insert_temp(overview_restore_target_id(scope_id), OverviewRestoreTarget { panel, row });
    });
}

pub(super) fn clear_overview_restore_target(ctx: &egui::Context, scope_id: u64) {
    ctx.data_mut(|data| {
        data.remove::<OverviewRestoreTarget>(overview_restore_target_id(scope_id));
    });
}

fn overview_text_edit_focused(ctx: &egui::Context) -> bool {
    ctx.memory(|memory| memory.focused())
        .is_some_and(|id| egui::TextEdit::load_state(ctx, id).is_some())
}

fn overview_restore_interrupted(ctx: &egui::Context) -> bool {
    ctx.input(|input| {
        input.pointer.any_pressed()
            || input.events.iter().any(|event| match event {
                egui::Event::Text(_) => true,
                egui::Event::Key {
                    key: egui::Key::ArrowLeft,
                    pressed: true,
                    modifiers,
                    ..
                } if modifiers.alt => false,
                egui::Event::Key { pressed: true, .. } => true,
                egui::Event::MouseWheel { .. } => true,
                _ => false,
            })
    })
}

pub(super) fn take_overview_restore_target(
    ctx: &egui::Context,
    scope_id: u64,
    ready: bool,
) -> Option<OverviewRestoreTarget> {
    let restore_flag_id = egui::Id::unique(("restore_overview_row", scope_id));
    let restore_input_grace_id =
        egui::Id::unique(("restore_overview_row_input_grace", scope_id));
    let mut restore_pending =
        ctx.data(|data| data.get_temp::<bool>(restore_flag_id).unwrap_or(false));
    let restore_input_grace =
        ctx.data(|data| data.get_temp::<bool>(restore_input_grace_id).unwrap_or(false));
    if restore_input_grace {
        ctx.data_mut(|data| data.remove_temp::<bool>(restore_input_grace_id));
    }
    if restore_pending && !restore_input_grace && overview_restore_interrupted(ctx) {
        clear_overview_restore_target(ctx, scope_id);
        ctx.data_mut(|data| data.remove_temp::<bool>(restore_flag_id));
        restore_pending = false;
    }
    let restore_interaction_safe = !overview_text_edit_focused(ctx)
        && !ctx.input(|input| input.pointer.any_pressed())
        && !ctx.input(|input| input.pointer.any_down());
    let restore_ready = restore_interaction_safe && ready;
    if restore_pending && restore_ready {
        ctx.data_mut(|data| {
            data.remove_temp::<bool>(restore_flag_id);
            let target_id = overview_restore_target_id(scope_id);
            let target = data.get_temp::<OverviewRestoreTarget>(target_id);
            data.remove::<OverviewRestoreTarget>(target_id);
            target
        })
    } else {
        None
    }
}

#[cfg(test)]
mod overview_restore_tests {
    use super::*;

    #[test]
    fn scoped_overview_restores_unique_request_only_after_ready() {
        let ctx = egui::Context::default();
        let scope_id = 42;
        save_overview_restore_target(
            &ctx, scope_id, HomePanel::Live,
            OverviewRowTarget::CurrentWorkRequest("request-42".into()),
        );
        ctx.data_mut(|data| {
            data.insert_temp(egui::Id::unique(("restore_overview_row", scope_id)), true);
            data.insert_temp(egui::Id::unique(("restore_overview_row_input_grace", scope_id)), true);
        });
        assert!(take_overview_restore_target(&ctx, scope_id, false).is_none());
        let target = take_overview_restore_target(&ctx, scope_id, true);
        assert!(current_work_restore_matches(target.as_ref(), Some("request-42")));
        assert!(take_overview_restore_target(&ctx, scope_id, true).is_none());
    }
}

fn restore_overview_button(
    response: &egui::Response,
    matches_target: bool,
    ctx: Option<&egui::Context>,
) {
    if !matches_target {
        return;
    }
    let safe_to_restore = ctx.is_some_and(|ctx| {
        !overview_text_edit_focused(ctx)
            && !ctx.input(|input| input.pointer.any_pressed())
            && !ctx.input(|input| input.pointer.any_down())
    });
    if safe_to_restore {
        response.scroll_to_me(Some(egui::Align::Center));
        response.request_focus();
    }
}

fn current_work_restore_matches(
    target: Option<&OverviewRestoreTarget>,
    request_id: Option<&str>,
) -> bool {
    target.is_some_and(|target| {
        target.panel == HomePanel::Live
            && matches!(&target.row, OverviewRowTarget::CurrentWorkRequest(id)
                if request_id == Some(id.as_str()))
    })
}

fn known_home_request_label(
    locale: settings::Locale,
    action: Option<&str>,
    route: Option<&str>,
) -> Option<&'static str> {
    action
        .and_then(|action| {
            crate::views::requests::known_request_action_label(locale, action)
        })
        .or_else(|| {
            route.and_then(|route| {
                crate::views::requests::known_request_action_label(locale, route)
            })
        })
}

fn request_route_label(locale: settings::Locale) -> &'static str {
    match locale {
        settings::Locale::English => "Route",
        settings::Locale::Czech => "Trasa",
    }
}

fn recent_request_restore_matches(
    target: Option<&OverviewRestoreTarget>,
    stable_key: &str,
) -> bool {
    target.is_some_and(|target| {
        target.panel == HomePanel::Requests
            && matches!(&target.row, OverviewRowTarget::RecentRequest(key) if key == stable_key)
    })
}

pub(crate) fn component<'a>(
    snapshot: Option<&'a Value>,
    field: &str,
    dependency: &str,
) -> Option<&'a Value> {
    let snapshot = snapshot?;
    let source = &snapshot["dependency_status"][dependency];
    if snapshot["outcome_unknown"] == true
        || snapshot["snapshot_warming"] == true
        || source["degraded"] == true
        || (snapshot["success"] == false && source["degraded"] != false)
    {
        return None;
    }
    snapshot
        .get(field)
        .filter(|value| value.is_object() && value["success"] != false)
}

fn scheduler_count_value(
    scheduler: Option<&Value>,
    primary: &str,
    fallback: Option<&str>,
    rows_field: &str,
    truncated_field: &str,
) -> Option<u64> {
    scheduler
        .filter(|value| value["enabled"] != false)
        .and_then(|value| {
            value[primary].as_u64()
                .or_else(|| fallback.and_then(|field| value[field].as_u64()))
                .or_else(|| {
                    let rows = value[rows_field].as_array()?;
                    (value[truncated_field] != true
                        && value["has_more"] != true)
                        .then_some(rows.len() as u64)
                })
        })
}

fn metric_links(
    ui: &mut egui::Ui,
    metrics: &[(&str, &str, &'static str)],
    cache_rate: Option<f64>,
) -> Option<Action> {
    let mut action = None;
    let available_width = ui.available_width().max(1.0);
    let columns = if available_width >= 630.0 {
        3
    } else if available_width >= 410.0 {
        2
    } else {
        1
    };
    for (row_index, row) in metrics.chunks(columns).enumerate() {
        ui.columns(row.len(), |cells| {
            for (offset, (cell, (label, metric, destination))) in cells.iter_mut().zip(row).enumerate() {
                let index = row_index * columns + offset;
                let series = match index {
                    0 => 0,
                    1 if metric.starts_with('-') => 1,
                    _ => 2,
                };
                theme::series_card(cell, series).inner_margin(10).show(cell, |ui| {
                    ui.set_width(ui.available_width());
                    ui.set_min_height(61.0);
                    ui.spacing_mut().item_spacing.y = 2.0;
                    ui.add(egui::Label::new(egui::RichText::new(*label).size(12.0).color(theme::muted(ui))).wrap());
                    let color = theme::series_color(ui, series);
                    let title = theme::title(*metric, 18.0).color(color);
                    if ui.add(egui::Button::new(title).frame(false).wrap()).clicked() {
                        action = Some(Action::View(*destination));
                    }
                    if let Some(rate) = cache_rate.filter(|_| index == 0) {
                        theme::meter(ui, rate as f32, None, ui.available_width(), color);
                    }
                });
            }
        });
    }
    action
}

fn measurement_period(locale: settings::Locale, measured: Option<&Value>) -> Option<String> {
    let t = |label| translations::text(locale, label);
    measured.and_then(|value| match value["scope"].as_str() {
        Some("process") => Some(t("Since Hub restart").to_owned()),
        _ => value["window_days"]
            .as_u64()
            .map(|days| t("Last {} days").replace("{}", &days.to_string())),
    })
}

fn savings_measurement_summary(locale: settings::Locale, measured: Option<&Value>) -> String {
    let period = measurement_period(locale, measured)
        .unwrap_or_else(|| translations::text(locale, "Measurement period unavailable").into());
    let tool_events = measured
        .and_then(|value| value["tool_accounting_events"].as_u64())
        .map(|count| {
            translations::text(locale, "{} tool accounting records")
                .replace("{}", &count.to_string())
        })
        .unwrap_or_else(|| translations::text(locale, "Tool accounting records unavailable").into());
    let boundary_note = measured
        .is_some_and(|value| value["accounting_boundary_incomplete"] == true)
        .then(|| translations::text(locale, "Some tool accounting records may be missing at the start of the selected period"));
    match boundary_note {
        Some(note) => format!("{period} · {tool_events} · {note}"),
        None => format!("{period} · {tool_events}"),
    }
}

pub(super) fn cached_snapshot_note(locale: settings::Locale, snapshot: Option<&Value>) -> Option<String> {
    let snapshot = snapshot?;
    if snapshot["snapshot_cached"] != true || snapshot["snapshot_warming"] == true {
        return None;
    }
    let t = |label| translations::text(locale, label);
    Some(match snapshot["status_age_ms"].as_u64() {
        Some(age) => t("Cached data · Age at load: {} ms").replace("{}", &age.to_string()),
        None => t("Cached data · Age unknown").to_owned(),
    })
}

pub(super) fn measured_summary(observability: Option<&Value>) -> Option<&Value> {
    observability.filter(|source| {
        source["enabled"] != false
            && source["summary_cache_stale"] != true
            && source["stale"] != true
    })
}

#[test]
fn home_resident_cache_keeps_direct_and_independent_inventory_distinct() {
    use serde_json::json;
    let loaded = |sample: Value| model_metric_values(settings::Locale::English, Some(&sample), None).0;
    assert_eq!(loaded(json!({"snapshot_cached": true, "loaded_models": ["M"]})), "M · Last reported");
    assert_eq!(loaded(json!({"hub_online": false, "loaded_models": []})), "None loaded · Last reported");
    assert_eq!(loaded(json!({"snapshot_cached": true, "overview_resident_models": {
        "success": true, "loaded_models": ["M"]
    }})), "M");
    assert_eq!(loaded(json!({"overview_resident_models": {
        "snapshot_cached": true, "loaded_model_details": [{"name": "M"}]
    }})), "M · Last reported");
}

#[test]
fn home_stale_resident_inventory_rejects_malformed_rows() {
    use serde_json::json;
    for mut sample in [
        json!({"loaded_model_details": [{}]}),
        json!({"loaded_models": ["M", null]}),
        json!({"loaded_models": [], "loaded_model_details": "invalid"}),
        json!({"loaded_model_details": [{"name": "   "}]}),
    ] {
        sample["snapshot_stale"] = json!(true);
        assert_eq!(model_metric_values(settings::Locale::English, Some(&sample), None).0, "Not reported");
    }
}

fn model_metric_values(
    locale: settings::Locale,
    snapshot: Option<&Value>,
    measured: Option<&Value>,
) -> (String, String, String) {
    let t = |label| translations::text(locale, label);
    let unknown = t("Not reported");
    let loaded = snapshot.and_then(|sample| {
        let inventory = sample.get("overview_resident_models").unwrap_or(sample);
        let details_status = &sample["dependency_status"]["runtime.loaded_model_details"];
        // A fresh, independently fetched inventory can accompany a cached overview.
        let stale = sample["snapshot_stale"] == true
            || sample["hub_online"] == false
            || inventory["hub_online"] == false
            || inventory["snapshot_cached"] == true
            || sample["loaded_model_inventory_stale"] == true
            || inventory["snapshot_stale"] == true
            || inventory["loaded_model_inventory_stale"] == true
            || inventory["stale"] == true
            || details_status["stale"] == true;
        if details_status["degraded"] == true
            || sample["snapshot_warming"] == true || inventory["snapshot_warming"] == true
            || sample["success"] == false
            || inventory["success"] == false
            || sample["outcome_unknown"] == true || inventory["outcome_unknown"] == true
            || inventory["degraded"] == true
        {
            return None;
        }
        if stale {
            if inventory["loaded_model_inventory_partial"] == true
                || inventory["loaded_models_available"] == false
                || inventory["model_inventory_available"] == false
            {
                return None;
            }
            // Reject malformed historical evidence before filtering rows. Only an
            // actual empty list can support a last-known "None loaded" claim.
            for field in ["loaded_models", "loaded_model_details"] {
                if let Some(rows) = inventory.get(field) {
                    for row in rows.as_array()? {
                        let name = if field == "loaded_models" { row } else { &row["name"] };
                        if name.as_str()?.trim().is_empty() {
                            return None;
                        }
                    }
                }
            }
            let names = inventory["loaded_models"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .filter(|name| !name.is_empty())
                .collect::<Vec<_>>();
            let names = if names.is_empty() {
                inventory["loaded_model_details"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(|row| row["name"].as_str())
                    .filter(|name| !name.is_empty())
                    .collect::<Vec<_>>()
            } else {
                names
            };
            let last_known = if let Some(first) = names.first() {
                if names.len() == 1 {
                    (*first).to_owned()
                } else {
                    format!("{first} +{}", names.len() - 1)
                }
            } else if inventory["loaded_models"].is_array()
                || inventory["loaded_model_details"].is_array()
            {
                t("None loaded").to_owned()
            } else {
                return None;
            };
            return Some(format!("{} · {}", last_known, t("Last reported")));
        }
        let resident_state = summary::resident_inventory(inventory);
        if inventory["loaded_model_inventory_partial"] == true && resident_state != "Partial" {
            return None;
        }
        match resident_state {
            "Partial" => {
                let mut models = inventory["loaded_model_details"].as_array()?.iter()
                    .filter_map(|row| row["name"].as_str())
                    .filter(|name| !name.trim().is_empty());
                let confirmed = if let Some(first) = models.next() {
                    let rest = models.count();
                    if rest == 0 { first.to_owned() } else { format!("{first} +{rest}") }
                } else {
                    t("No confirmed loaded models").to_owned()
                };
                Some(format!("{confirmed} · {}", t("Partial model inventory")))
            }
            "None loaded" => Some(t("None loaded").to_owned()),
            "Loaded" => {
                let names = inventory["loaded_models"].as_array();
                let details = inventory["loaded_model_details"].as_array();
                let mut models = names
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str)
                    .peekable();
                let (first, rest) = if let Some(first) = models.next() {
                    (first, models.count())
                } else {
                    let mut models = details
                        .into_iter()
                        .flatten()
                        .filter_map(|row| row["name"].as_str());
                    (models.next()?, models.count())
                };
                Some(if rest == 0 {
                    first.to_owned()
                } else {
                    format!("{first} +{rest}")
                })
            }
            _ => None,
        }
    });
    let models_used = measured
        .and_then(|value| {
            let rows = value["by_model"].as_array().map(Vec::as_slice).unwrap_or_default();
            let names = rows
                .iter()
                .filter_map(|row| {
                    let model = row["model"].as_str().filter(|name| !name.is_empty())?;
                    let calls = row["calls"].as_u64().filter(|calls| *calls > 0)?;
                    Some(format!("{model} · {calls}"))
                })
                .take(2)
                .collect::<Vec<_>>();
            if names.is_empty() && value["inference_events"].as_u64() == Some(0) {
                Some(t("No recorded inference").to_owned())
            } else if names.is_empty() {
                None
            } else {
                Some(names.join(" · "))
            }
        })
        .unwrap_or_else(|| unknown.to_owned());
    let period = measurement_period(locale, measured).unwrap_or_default();
    (loaded.unwrap_or_else(|| unknown.to_owned()), models_used, period)
}

#[cfg(test)]
fn background_worker_summary(locale: settings::Locale, snapshot: Option<&Value>) -> Option<(String, Option<u64>)> {
    let (parts, active) = background_worker_parts(locale, snapshot)?;
    Some((parts.join(" · "), active))
}

// Background preprocessing owns a separate runtime; the main inventory must not
// be broadened (it also guards model operations). Reuse only the status witness.
fn background_worker_parts(locale: settings::Locale, snapshot: Option<&Value>) -> Option<(Vec<String>, Option<u64>)> {
    let sample = snapshot?;
    let status = sample.get("background_gpu")?;
    let dependency = &sample["dependency_status"]["background_gpu"];
    let t = |label| translations::text(locale, label);
    if status.as_object().is_none_or(|fields| fields.is_empty()) || sample["snapshot_warming"] == true
        || dependency["degraded"] == true {
        return Some((vec![t("Not reported").into()], None));
    }
    let stale = sample["snapshot_stale"] == true || sample["snapshot_cached"] == true
        || sample["hub_online"] == false || dependency["stale"] == true || status["stale"] == true;
    let accelerator = &status["preprocessing_accelerator"];
    let cpu = &status["cpu_fallback"];
    let mut parts = Vec::new();
    let mut verified_gpu_model = None;
    // A held qualification Job is outside the ordinary worker inventory.
    let cleanup_unconfirmed = status["cleanup_unconfirmed"] == true;
    let gpu_absent = !cleanup_unconfirmed && status["lease"] == false && status["server_online"] == false;
    if cleanup_unconfirmed {
        parts.push(t("Worker cleanup unconfirmed").into());
    } else if !gpu_absent {
        let backend = match (accelerator["reason"].as_str(), accelerator["device"].as_str()) {
            (Some("verified_owned_cuda_device"), Some("CUDA0")) => Some("llama.cpp-cuda"),
            (Some("verified_owned_sycl_device"), Some(device)) if device.starts_with("SYCL") => Some("llama.cpp-sycl"),
            _ => None,
        };
        let loaded = if status["lease"] == true && status["server_online"] == true && accelerator["qualified"] == true {
            backend.and_then(|backend| {
                let rows = status["models"].as_array()?;
                let [row] = rows.as_slice() else { return None; };
                let name = row["name"].as_str().filter(|name| !name.trim().is_empty())?;
                (row["status"] == "loaded" && row["backend"] == backend && row["model"] == name)
                    .then_some(name)
            })
        } else { None };
        if let (Some(model), Some(device)) = (loaded, accelerator["device"].as_str()) {
            verified_gpu_model = Some(model);
            parts.push(format!("{model} · {device} · {}", t("Last verified load")));
        } else {
            parts.push(t("GPU worker unverified").into());
        }
    }
    let cpu_absent = cpu["server_online"] == false && cpu["capacity_reserved"] == false
        && cpu["cleanup_unconfirmed"] == false;
    if !cpu_absent {
        if cpu["server_online"] == true && cpu["capacity_reserved"] == true && cpu["cleanup_unconfirmed"] == false {
            // CPU status proves an owned online worker, not a loaded model identity.
            parts.push(t("CPU worker online").into());
        } else {
            parts.push(t("CPU worker unverified").into());
        }
    }
    let active = if cleanup_unconfirmed { None } else { status["active"].as_u64() };
    if gpu_absent && cpu_absent && active == Some(0) {
        parts.push(t(if status["enabled"] == false && cpu["enabled"] == false { "Workers disabled" } else { "No worker loaded" }).into());
    } else if let Some(active) = active {
        parts.push(format!("{}: {active}", t("Active jobs")));
    }
    // A configured preference is useful even when there is no resident
    // worker. Never present it as a loaded model or expose raw startup errors.
    let configured = status["model"].as_str().filter(|name| {
        !name.is_empty() && name.len() <= 256 && !name.starts_with('/') && !name.contains(":/")
            && name.chars().all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '.' | '-' | '_' | ':' | '+' | '/' | '@'))
    });
    let preferred = accelerator["preferred"].as_str();
    let preference = match preferred {
        Some("cuda") => Some(t("CUDA preferred")),
        Some("integrated_gpu") => Some(t("Integrated GPU preferred")),
        Some("cpu") => Some(t("CPU policy")),
        _ => None,
    };
    if let (Some(configured), Some(preference)) = (configured, preference) {
        if (status["enabled"] == true || cpu["enabled"] == true) && verified_gpu_model != Some(configured) {
            let preference_status = if accelerator["qualified"] == false {
                match (preferred, accelerator["reason"].as_str()) {
                    (Some("cuda"), Some("isolated_cuda_candidate_not_running_or_unqualified")) => t("CUDA preferred; route not running or unverified"),
                    (Some("integrated_gpu"), Some("isolated_sycl_candidate_not_running_or_unqualified")) => t("SYCL preferred; route not running or unverified"),
                    (Some("integrated_gpu"), Some("isolated_non_vulkan_igpu_provider_unavailable")) => t("Integrated GPU preferred; route unavailable"),
                    _ => preference,
                }
            } else {
                preference
            };
            parts.push(format!("{}: {configured} · {preference_status}", t("Configured model")));
            // Startup state is route-specific. A foreign model's circuit is
            // not the configured primary's blocker. Never show a stale
            // retry interval as a current countdown.
            if !stale && !cleanup_unconfirmed && status["enabled"] == true && status["startup_circuit_model"].as_str() == Some(configured) {
                let retry = status["retry_after_seconds"].as_f64().filter(|seconds| seconds.is_finite() && *seconds > 0.0 && *seconds <= 86400.0);
                if status["startup_circuit_open"] == true && status["startup_recovery_used"] == true {
                    parts.push(t("GPU startup blocked after failures").into());
                } else if let Some(seconds) = retry {
                    parts.push(t("GPU startup deferred: {seconds} s").replace("{seconds}", &(seconds.ceil() as u64).to_string()));
                } else if status["startup_circuit_open"] == true {
                    parts.push(t("GPU startup circuit open").into());
                }
            }
        }
    }
    if parts.is_empty() {
        parts.push(t("Not reported").into());
    }
    if stale {
        parts.push(t("Last reported").into());
    }
    Some((parts, if stale { None } else { active }))
}

fn current_work_metric_group(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    metrics: &[(&'static str, String, &'static str)],
    can_navigate: bool,
) -> Option<Action> {
    let mut action = None;
    ui.columns(metrics.len(), |columns| {
        for (column, (label, value, destination)) in columns.iter_mut().zip(metrics) {
            let selected = current_work_metric_row(
                column,
                locale,
                *label,
                value,
                *destination,
                can_navigate,
                MetricLayout::Counter,
            );
            if let Some(selected) = selected {
                action = Some(selected);
            }
        }
    });
    action
}

fn current_work_metric_short_label(label: &'static str) -> &'static str {
    match label {
        "Active requests" => "Requests",
        "Models used · calls in period" => "Model use",
        _ => label,
    }
}

#[derive(Clone, Copy, PartialEq)]
enum MetricLayout {
    Counter,
    Inline,
    Model,
}

fn current_work_metric_row(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    label: &'static str,
    value: &str,
    destination: &'static str,
    enabled: bool,
    layout: MetricLayout,
) -> Option<Action> {
    let compact = layout != MetricLayout::Counter;
    let full_label = translations::text(locale, label);
    let display_value = if value == translations::text(locale, "Not reported") {
        "—"
    } else {
        value
    };
    let series = match label {
        "Active requests" => Some(0),
        "Running jobs" => Some(1),
        "Queued jobs" => Some(2),
        _ => None,
    }.filter(|_| display_value != "—");
    let accent = if display_value == "—" {
        theme::muted(ui)
    } else if label == "Active requests" {
        theme::accent(ui)
    } else {
        ui.visuals().text_color()
    };
    let queued = label == "Queued jobs" && value.parse::<u64>().is_ok_and(|n| n > 0);
    let primary = label == "Active requests" && !compact && series.is_some();
    let accent = if queued { theme::series_color(ui, 1) }
        else if label == "Running jobs" && series.is_some() { theme::section_color(ui, 1) }
        else { accent };
    let frame = if primary { theme::hero(ui) } else if queued && !compact { theme::series_card(ui, 1) } else { theme::card(ui) }.inner_margin(if compact { egui::Margin::symmetric(8, 3) }
        else { egui::Margin::symmetric(16, 11) });
    let row = frame.show(ui, |ui| {
        ui.set_width(ui.available_width());
        if !compact {
            // Keep counters level with two stacked model cards, including their gap.
            ui.set_min_height(78.0);
        }
        ui.spacing_mut().item_spacing.y = 3.0;
        if layout == MetricLayout::Model {
            ui.label(egui::RichText::new(full_label).size(12.0).color(theme::muted(ui)));
            ui.add(egui::Label::new(theme::title(display_value, 15.0).color(accent)).truncate())
                .on_hover_text(value);
        } else if compact {
            let visible_label = if ui.available_width() < 140.0 || label == "Models used · calls in period" {
                translations::text(locale, current_work_metric_short_label(label))
            } else {
                full_label
            };
            ui.allocate_ui_with_layout(
                egui::vec2(ui.available_width(), 20.0),
                egui::Layout::right_to_left(egui::Align::Center),
                |ui| {
                ui.add(egui::Label::new(theme::title(display_value, 16.0).color(accent)).truncate())
                    .on_hover_text(value);
                ui.add(egui::Label::new(egui::RichText::new(visible_label)
                    .size(12.0).color(theme::muted(ui))).truncate());
                },
            );
        } else {
            ui.add(egui::Label::new(egui::RichText::new(full_label)
                .size(12.0).color(theme::muted(ui))).wrap());
            ui.add(egui::Label::new(theme::title(display_value, if series.is_some() { 34.0 } else { 23.0 }).color(accent)).truncate())
                .on_hover_text(value);
        }
    });
    let response = ui.add_enabled_ui(enabled, |ui| {
        ui.interact(row.response.rect, ui.make_persistent_id(("overview_metric_row", destination, label)),
            egui::Sense::click())
    }).inner.on_hover_cursor(if enabled { egui::CursorIcon::PointingHand } else { egui::CursorIcon::Default })
        .on_hover_text(format!("{full_label} · {value}"));
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, format!("{full_label} · {value}")));
    let rect = row.response.rect;
    if series.is_some() && !compact {
        ui.painter().rect_filled(
            egui::Rect::from_min_size(
                egui::pos2(rect.left() + 1.0, rect.top() + 10.0),
                egui::vec2(3.0, (rect.height() - 20.0).max(0.0)),
            ),
            2.0,
            accent,
        );
    }
    if response.hovered() || response.has_focus() {
        ui.painter().rect_stroke(rect, 12.0, egui::Stroke::new(1.5, theme::accent(ui)),
            egui::StrokeKind::Inside);
    }
    (enabled && response.clicked()).then_some(Action::View(destination))
}

fn current_work_compact_metric_rows(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    metrics: &[(&'static str, String, &'static str)],
    can_navigate: bool,
) -> Option<Action> {
    let mut action = None;
    ui.vertical(|ui| {
        ui.spacing_mut().item_spacing.y = 3.0;
        for (label, value, destination) in metrics {
            let selected = current_work_metric_row(
                ui,
                locale,
                *label,
                value,
                *destination,
                can_navigate,
                MetricLayout::Inline,
            );
            if let Some(selected) = selected {
                action = Some(selected);
            }
        }
    });
    action
}

#[test]
fn missing_usage_offers_one_report_link_instead_of_three_empty_counters() {
    for locale in [settings::Locale::English, settings::Locale::Czech] {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            runtime_metrics(ui, locale, None, &mut String::new());
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let labels = update.nodes.iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>();
        let t = |label| translations::text(locale, label);
        assert!(labels.contains(&t("No current measurements for this period.")));
        assert!(labels.contains(&t("Open telemetry report")));
        assert!(!labels.contains(&t("Not reported")));
    }
}

#[test]
fn incomplete_modeled_scenario_keeps_overview_renderable() {
    let ctx = egui::Context::default();
    theme::install(&ctx);
    for scenario in [serde_json::json!({}), serde_json::json!({"interpretation": "modeled_not_measured"})] {
        let measured = serde_json::json!({"cloud_usage_scenario": scenario});
        let _ = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            runtime_metrics(ui, settings::Locale::Czech, Some(&measured), &mut String::new());
        });
    }
}

fn savings_cost_interval(recorded: Option<f64>, modeled: Option<f64>) -> Option<String> {
    let recorded = recorded.filter(|v| v.is_finite())?;
    let modeled = modeled.filter(|v| v.is_finite())?;
    let money = |value: f64| {
        if value == 0.0 {
            "$0".to_owned()
        } else {
            format!("{}${:.4}", if value < 0.0 { "-" } else { "+" }, value.abs())
        }
    };
    let low = money(recorded.min(modeled));
    let high = money(recorded.max(modeled));
    Some(if low == high { low } else { format!("{low} – {high}") })
}

#[cfg(test)]
#[test]
fn savings_interval_preserves_overhead_and_requires_both_values() {
    assert_eq!(
        savings_cost_interval(Some(-0.2), Some(0.7)).as_deref(),
        Some("-$0.2000 – +$0.7000")
    );
    assert_eq!(savings_cost_interval(Some(0.0), Some(0.0)).as_deref(), Some("$0"));
    assert_eq!(savings_cost_interval(None, Some(0.7)), None);
    assert_eq!(savings_cost_interval(Some(-0.2), None), None);
    assert_eq!(savings_cost_interval(Some(f64::NAN), Some(0.7)), None);
    assert_eq!(
        savings_cost_interval(Some(-0.2), Some(-0.4)).as_deref(),
        Some("-$0.4000 – -$0.2000")
    );
}

// Reuse the shared token-channel calculation shown in the performance summary.
pub(crate) fn reprice_savings(scenario: &Value, rates: [f64; 3]) -> Option<String> {
    if scenario["status"] != "available" {
        return None;
    }
    let breakdown = crate::summary::token_efficiency_breakdown(scenario, Some(rates));
    savings_cost_interval(
        breakdown.strict_cost_usd,
        breakdown.realistic_cost_usd,
    )
}

#[cfg(test)]
#[test]
fn savings_profiles_reprice_both_signed_endpoints_without_inventing_channels() {
    let scenario = serde_json::json!({
        "status": "available",
        "recorded_accounting": { "status": "available", "estimated_tokens": {"input": -100000, "output": 20000}},
        "estimated_tokens": {"repository_slice": 60000, "agent_output": 20000, "cache_read": 100000}
    });
    assert_eq!(reprice_savings(&scenario, [2.0, 5.0, 0.5]).as_deref(), Some("-$0.1000 – +$0.1700"));
    assert_eq!(reprice_savings(&scenario, [4.0, 10.0, 1.0]).as_deref(), Some("-$0.2000 – +$0.3400"));
    assert_eq!(reprice_savings(&scenario, [0.0; 3]).as_deref(), Some("$0"));
    let mut missing = scenario.clone();
    missing["estimated_tokens"]["cache_read"] = Value::Null;
    assert_eq!(reprice_savings(&missing, [2.0, 5.0, 0.5]), None);
    assert_eq!(reprice_savings(&scenario, [2.0, -5.0, 0.5]), None);
}

fn savings_unavailable_notes(scenario: &Value, boundary_incomplete: bool) -> Vec<&'static str> {
    if scenario["status"] != "incomplete" {
        return Vec::new();
    }
    let reasons = scenario["recorded_accounting"]["unavailable_reasons"].as_array();
    let has_reason = |reason: &str| reasons.is_some_and(|items| items.iter().any(|item| item.as_str() == Some(reason)));
    let mut notes = Vec::new();
    if has_reason("pricing_incomplete") {
        notes.push("USD range unavailable: incomplete input/output accounting.");
    }
    if boundary_incomplete || has_reason("accounting_boundary_incomplete") {
        notes.push("Some accounting records may be missing.");
    }
    if notes.is_empty() {
        notes.push("Savings estimate unavailable; reason unknown.");
    }
    notes
}

fn savings_scenario(measured: Option<&Value>) -> Option<&Value> {
    measured.filter(|sample| sample["data_available"] != false)?
        .get("cloud_usage_scenario")
        .filter(|scenario| scenario["interpretation"] == "modeled_not_measured")
}

fn savings_estimate_display(
    scenario: Option<&Value>,
    breakdown: Option<&crate::summary::TokenEfficiencyBreakdown>,
) -> Option<String> {
    scenario.filter(|scenario| scenario["status"] == "available")?;
    let breakdown = breakdown?;
    savings_cost_interval(breakdown.strict_cost_usd, breakdown.realistic_cost_usd)
}

fn savings_token_interval(recorded: Option<f64>, modeled: Option<f64>) -> Option<String> {
    let recorded = recorded.filter(|v| v.is_finite())?;
    let modeled = modeled.filter(|v| v.is_finite())?;
    let low = format!("{:+.0}", recorded.min(modeled));
    let high = format!("{:+.0}", recorded.max(modeled));
    Some(if low == high { low } else { format!("{low} – {high}") })
}

#[cfg(test)]
#[test]
fn token_savings_interval_requires_two_valid_estimates() {
    assert_eq!(savings_token_interval(Some(-300.0), Some(900.0)).as_deref(), Some("-300 – +900"));
    assert_eq!(savings_token_interval(Some(-4.0), Some(-9.0)).as_deref(), Some("-9 – -4"));
    assert_eq!(savings_token_interval(Some(0.0), Some(0.0)).as_deref(), Some("+0"));
    assert_eq!(savings_token_interval(None, Some(12.0)), None);
    assert_eq!(savings_token_interval(Some(12.0), None), None);
    assert_eq!(savings_token_interval(Some(f64::NAN), Some(12.0)), None);
}

/// First-page summary reuses the Usage report's selected profile and exact
/// token accounting. The full breakdown and assumptions stay in Usage.
fn savings_preview(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    measured: Option<&Value>,
    pricing_profile: &str,
) -> bool {
    let t = |label| translations::text(locale, label);
    let scenario = savings_scenario(measured);
    let breakdown = measured.filter(|_| scenario.is_some()).and_then(|sample|
        crate::summary::selected_token_efficiency(sample, pricing_profile));
    let cost = savings_estimate_display(scenario, breakdown.as_ref());
    let mut details = false;
    ui.add_space(8.0);
    theme::card(ui).inner_margin(12).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(t("Savings & token estimates"), 17.0));
            if theme::quiet_button(ui, t("See savings details")).clicked() {
                details = true;
            }
        });
        let Some(breakdown) = breakdown else {
            if let Some(sample) = measured.filter(|sample| sample["data_available"] != false) {
                if let Some(tokens) = sample["net_cloud_token_delta_est"].as_i64() {
                    ui.label(format!("{}: {tokens:+}", t("Recorded net token savings (est.)")));
                    ui.small(savings_measurement_summary(locale, measured));
                }
                ui.small(t("Modeled scenario details unavailable."));
            } else {
                ui.small(t("No current measurements for this period."));
            }
            return;
        };
        let metrics = [
            ("Estimated savings range (USD)", cost),
            ("Total tokens", savings_token_interval(breakdown.strict_total, breakdown.realistic_total)),
            ("Input tokens", savings_token_interval(breakdown.strict_input, breakdown.realistic_input)),
            ("Output tokens", savings_token_interval(breakdown.strict_output, breakdown.realistic_output)),
        ];
        let columns = if ui.available_width() >= 900.0 { 4 }
            else if ui.available_width() >= 470.0 { 2 } else { 1 };
        for row in metrics.chunks(columns) {
            ui.columns(row.len(), |cells| {
                for (cell, (label, metric)) in cells.iter_mut().zip(row) {
                    cell.spacing_mut().item_spacing.y = 2.0;
                    cell.add(egui::Label::new(egui::RichText::new(t(label)).size(12.0).color(theme::muted(cell))).wrap());
                    cell.add(egui::Label::new(egui::RichText::new(metric.as_deref().unwrap_or(t("Not reported"))).size(17.0).strong()).wrap());
                }
            });
        }
        let selected = measured.and_then(|sample| sample["pricing_profiles"].get(pricing_profile));
        let profile_name = if pricing_profile.is_empty() {
            scenario.and_then(|scenario| scenario["pricing"]["profile"].as_str())
                .unwrap_or(t("Backend pricing profile"))
        } else {
            selected.and_then(|profile| profile["name"].as_str()).unwrap_or(pricing_profile)
        };
        ui.small(format!("{} {profile_name}", t("Scenario pricing profile:")));
        ui.small(savings_measurement_summary(locale, measured));
        ui.small(t("Recorded and modeled estimates, not actual bills. Negative means overhead."));
    });
    details
}

/// A shared zero and scale keep modeled and conservative deltas comparable.
/// Unknown values deliberately have no track, including conservative cache.
fn token_delta_cell(ui: &mut egui::Ui, value: Option<f64>, scale: f64, unknown: &str) {
    let Some(value) = value.filter(|v| v.is_finite()) else {
        ui.weak(unknown);
        return;
    };
    let color = match value {
        v if v < 0.0 => ui.visuals().warn_fg_color,
        v if v > 0.0 => theme::accent(ui),
        _ => theme::muted(ui),
    };
    ui.colored_label(color, format!("{value:+.0}"));
    let (rect, _) = ui.allocate_exact_size(
        egui::vec2(ui.available_width().max(1.0), 6.0),
        egui::Sense::hover(),
    );
    let center = rect.center();
    let end = center.x + rect.width() * 0.5 * (value / scale) as f32;
    let painter = ui.painter();
    painter.rect_filled(rect, 3.0, ui.visuals().widgets.noninteractive.bg_stroke.color);
    if value != 0.0 {
        painter.rect_filled(egui::Rect::from_x_y_ranges(
            center.x.min(end)..=center.x.max(end), rect.y_range(),
        ), 2.0, color);
    }
    painter.vline(center.x, rect.y_range(), egui::Stroke::new(1.0, theme::muted(ui)));
}

pub(super) fn runtime_metrics(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    measured: Option<&Value>,
    selected_pricing_profile: &mut String,
) -> Option<Action> {
    let t = |label| translations::text(locale, label);
    let unknown = t("Not reported");
    let signed = |value: i64| {
        if value == 0 {
            "0".into()
        } else {
            format!("{value:+}")
        }
    };
    let token_balance = measured
        .and_then(|value| value["net_cloud_token_delta_est"].as_i64())
        .map(signed);
    let inference_events = measured.and_then(|sample| sample["inference_events"].as_u64());
    let cache_rate = measured.filter(|_| inference_events.is_some_and(|n| n > 0))
        .and_then(|sample| sample["generation_cache_hit_rate"].as_f64())
        .filter(|rate| (0.0..=1.0).contains(rate));
    let generation_cache = match (inference_events, cache_rate) {
        (Some(0), _) => t("No recorded inference").to_owned(),
        (_, Some(rate)) => format!("{:.0}%", rate * 100.0),
        _ => unknown.to_owned(),
    };
    let scenario = savings_scenario(measured);
    let period = savings_measurement_summary(locale, measured);
    let mut action = None;
    ui.add_space(8.0);
    theme::card(ui).inner_margin(16).show(ui, |ui| {
        let catalog = measured.and_then(|sample| sample["pricing_profiles"].as_object());
        let chosen = catalog.and_then(|entries| entries.get(selected_pricing_profile.as_str()));
        let default_profile = scenario.and_then(|value| value["pricing"]["profile"].as_str());
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(t("Savings & token estimates"), 17.0));
            if catalog.is_none_or(|entries| entries.is_empty()) && selected_pricing_profile.is_empty() {
                if let Some(profile) = default_profile {
                    ui.small(format!("{} {profile}", t("Scenario pricing profile:")));
                }
                return;
            }
            let displayed = if selected_pricing_profile.is_empty() {
                default_profile.unwrap_or_else(|| t("Backend pricing profile")).to_owned()
            } else {
                chosen.and_then(|entry| entry["name"].as_str())
                    .unwrap_or(selected_pricing_profile.as_str())
                    .to_owned()
            };
            egui::ComboBox::from_label(t("Pricing profile"))
                .selected_text(displayed)
                .show_ui(ui, |ui| {
                    ui.selectable_value(selected_pricing_profile, String::new(), t("Backend pricing profile"));
                    for (id, entry) in catalog.into_iter().flatten() {
                        ui.selectable_value(selected_pricing_profile, id.clone(), entry["name"].as_str().unwrap_or(id));
                    }
                });
        });
        if measured.is_none_or(|sample| {
            sample["tool_accounting_events"].as_u64().is_none()
                && sample["accounting_boundary_incomplete"] != true
                && measurement_period(locale, measured).is_none()
                && inference_events.is_none()
                && token_balance.is_none()
                && scenario.is_none()
        }) {
            ui.horizontal_wrapped(|ui| {
                ui.weak(t("No current measurements for this period."));
                if theme::quiet_button(ui, t("Open telemetry report")).clicked() {
                    action = Some(Action::View("Telemetry report"));
                }
            });
            return;
        }
        ui.small(&period);
        let breakdown = measured.filter(|_| scenario.is_some()).and_then(|sample|
            crate::summary::selected_token_efficiency(sample, selected_pricing_profile.as_str()));
        let estimate_display = savings_estimate_display(scenario, breakdown.as_ref())
            .unwrap_or_else(|| unknown.to_owned());
        let metrics = [
            (
                t("Generation cache hit rate"),
                generation_cache.as_str(),
                "Telemetry report",
            ),
            (
                t("Recorded net token savings (est.)"),
                token_balance.as_deref().unwrap_or(unknown),
                "Telemetry report",
            ),
            (
                t("Estimated savings range (USD)"),
                estimate_display.as_str(),
                "Telemetry report",
            ),
        ];
        action = metric_links(ui, &metrics, cache_rate);
        ui.small(t("Modeled values are estimates, not actual bills or guaranteed bounds."));
        ui.separator();
        if let (Some(scenario), Some(breakdown)) = (scenario, breakdown) {
            let rows = [
                ("Total", breakdown.strict_total, breakdown.realistic_total),
                ("Input", breakdown.strict_input, breakdown.realistic_input),
                ("Output", breakdown.strict_output, breakdown.realistic_output),
                ("Cache", None, breakdown.realistic_cache_read),
            ];
            let scale = rows.iter()
                .flat_map(|&(_, strict, modeled)| [strict, modeled])
                .flatten().filter(|v| v.is_finite())
                .map(f64::abs).fold(1.0, f64::max);
            ui.horizontal_wrapped(|ui| {
                ui.label(theme::title(t("Token delta breakdown"), 16.0));
                ui.small(t("Conservative: input + output; cache unknown."));
            });
            ui.columns(3, |columns| {
                columns[0].strong("");
                columns[1].strong(t("Conservative"));
                columns[2].strong(t("Modeled"));
            });
            for (label, conservative, modeled) in rows {
                ui.columns(3, |columns| {
                    columns[0].label(t(label));
                    token_delta_cell(&mut columns[1], conservative, scale, unknown);
                    token_delta_cell(&mut columns[2], modeled, scale, unknown);
                });
            }
            if scenario["delta_convention"] == "positive_is_modeled_savings" {
                ui.small(t("Positive values mean estimated savings; negative values mean overhead."));
            }
            for note in savings_unavailable_notes(scenario,
                measured.is_some_and(|value| value["accounting_boundary_incomplete"] == true)) {
                ui.colored_label(ui.visuals().warn_fg_color, t(note));
            }
            ui.add_space(4.0);
            let header = t("Scenario assumptions:");
            theme::disclosure(ui, "usage-assumptions", header, header, true, false, |ui| {
                let assumptions = &scenario["assumptions"];
                let metrics = [
                    ("Input tokens per event", "repository_slice_tokens_per_event"),
                    ("Output tokens per event", "agent_output_tokens_per_event"),
                    ("Estimated calls per session", "calls_per_session_estimate"),
                    ("Cache read tokens per event", "cache_read_tokens_per_event"),
                    ("Base cache depth", "cache_read_depth_base_tokens"),
                    ("Extra cache tokens per call", "cache_read_depth_tokens_per_call"),
                    ("Cache depth cap", "cache_read_depth_cap_tokens"),
                ].into_iter().filter_map(|(label, key)| {
                    assumptions[key].as_u64().map(|value| format!("{}: {value}", t(label)))
                }).collect::<Vec<_>>();
                if metrics.is_empty() {
                    ui.small(unknown);
                    return;
                }
                let columns = (ui.available_width() / 235.0).floor().clamp(1.0, 3.0) as usize;
                for row in metrics.chunks(columns) {
                    ui.columns(columns, |cells| {
                        for (cell, metric) in cells.iter_mut().zip(row) {
                            cell.small(metric);
                        }
                    });
                }
            });
        } else { ui.small(t("Modeled scenario details unavailable.")); }
        if theme::quiet_button(ui, t("Open telemetry report")).clicked() {
            action = Some(Action::View("Telemetry report"));
        }
    });
    action
}

pub(super) fn endpoint_metrics(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    snapshot: Option<&Value>,
    all_projects: bool,
) -> Option<Action> {
    let t = |label| translations::text(locale, label);
    let summary = snapshot.and_then(|sample| sample.get("overview_endpoint_stats"))
        .filter(|value| value["success"] != false && value["available"] != false && value["outcome_unknown"] != true);
    let total = summary.and_then(|value| value["total_items"].as_u64());
    let unused = summary.and_then(|value| value["unused_count"].as_u64());
    let used = total
        .zip(unused)
        .and_then(|(total, unused)| total.checked_sub(unused));
    let slow = summary.and_then(|value| value["slow_count"].as_u64());
    let failing = summary.and_then(|value| value["failing_count"].as_u64());
    let mut action = None;
    ui.add_space(8.0);
    theme::card(ui).inner_margin(16).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(t("API and MCP usage"), 17.0));
            if theme::quiet_button(ui, t("Open endpoint analytics")).clicked() {
                action = Some(Action::Endpoints(EndpointSummaryAction::All));
            }
        });
        if [used, unused, slow, failing].iter().all(Option::is_none) {
            let status = endpoint_counts_status(snapshot);
            ui.small(t(status));
            return;
        }
        let metrics = [
            ("Used", used, EndpointSummaryAction::Active),
            ("Unused", unused, EndpointSummaryAction::Unused),
            ("Slow", slow, EndpointSummaryAction::Slow),
            ("Failing", failing, EndpointSummaryAction::Failing),
        ];
        let columns = if ui.available_width() >= 680.0 { 4 } else { 2 };
        for row in metrics.chunks(columns) {
            ui.columns(row.len(), |cells| {
                for (cell, (label, count, group)) in cells.iter_mut().zip(row) {
                    let value = count
                        .map(|n| n.to_string())
                        .unwrap_or_else(|| t("Not reported").into());
                    let text = format!("{} · {value}", t(label));
                    let width = cell.available_width();
                    let color = match (*label, *count) {
                        ("Failing", Some(n)) if n > 0 => cell.visuals().error_fg_color,
                        ("Slow", Some(n)) if n > 0 => cell.visuals().warn_fg_color,
                        ("Used", Some(n)) if n > 0 => theme::status_color(cell, Some(true)),
                        _ => theme::muted(cell),
                    };
                    let button = egui::Button::new(egui::RichText::new(text).color(color).strong())
                        .fill(color.gamma_multiply(if cell.visuals().dark_mode { 0.13 } else { 0.08 }))
                        .stroke(egui::Stroke::new(1.0, color.gamma_multiply(0.45)))
                        .wrap()
                        .min_size(egui::vec2(width, 34.0));
                    if cell
                        .add_enabled(count.is_some(), button)
                        .clicked()
                    {
                        action = Some(Action::Endpoints(*group));
                    }
                    // Slow and failing can overlap. Give each its own denominator.
                    if let Some((n, total)) = count.zip(total).filter(|(n, total)| *total > 0 && n <= total) {
                        theme::meter(cell, n as f32 / total as f32, None, width, color)
                            .on_hover_text(format!("{} · {n} / {total}", t(label)));
                    }
                }
            });
        }
        let scope = t(if all_projects { "All projects" } else { "Current repository" });
        let period = t(if summary.is_some_and(|sample| sample["window"] == "stored_since_reset") {
            "Since reset. Slow and failing may overlap."
        } else {
            "Count window unavailable"
        });
        ui.horizontal_wrapped(|ui| {
            ui.small(format!("{scope} · {period}"));
            ui.small("·");
            ui.small(t("Counts include manual reads."));
        });
        ui.small(t("Traffic history, not a live availability check."));
        if let Some(unknown) = summary.and_then(|sample| sample["unknown_outcomes"].as_u64()).filter(|n| *n > 0) {
            let label = format!("{}: {unknown}", t("Requests with an unknown outcome"));
            ui.colored_label(ui.visuals().warn_fg_color, &label).widget_info(|| {
                egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), &label)
            });
        }
    });
    action
}

fn endpoint_counts_status(snapshot: Option<&Value>) -> &'static str {
    let Some(snapshot) = snapshot else {
        return "Endpoint counts are loading.";
    };
    let Some(stats) = snapshot.get("overview_endpoint_stats") else {
        return "Endpoint summary was not included in this snapshot.";
    };
    if stats["success"] == false {
        return "Endpoint counts could not be loaded.";
    }
    if stats["available"] == false || stats["outcome_unknown"] == true {
        return "Endpoint counts are unavailable.";
    }
    "Endpoint counts were not reported."
}

#[derive(Clone)]
struct CurrentWorkRow {
    state: &'static str,
    source: String,
    model: String,
    wait: String,
    duration_kind: &'static str,
    duration: String,
    reason: String,
    destination: &'static str,
    request_id: Option<String>,
}

impl CurrentWorkRow {
    fn open_label(&self) -> &'static str {
        if self.request_id.is_some() {
            "Find trace"
        } else {
            "Show list"
        }
    }

    fn open(&self) -> Action {
        match &self.request_id {
            Some(id) => Action::Trace(id.clone()),
            None => Action::View(self.destination),
        }
    }
}

fn scheduler_source(row: &Value) -> String {
    ["source", "agent"]
        .into_iter()
        .filter_map(|field| row[field].as_str())
        .map(str::trim)
        .find(|value| !value.is_empty())
        .unwrap_or("—")
        .to_owned()
}

fn elapsed_ms(value: &Value) -> String {
    value
        .as_u64()
        .map(|ms| format!("{:.1} s", ms as f64 / 1000.0))
        .unwrap_or_else(|| "—".into())
}

pub(super) fn current_work_not_reported(ui: &mut egui::Ui, locale: settings::Locale) {
    theme::empty_state(
        ui,
        translations::text(locale, "Current work not reported"),
        translations::text(locale, "Refresh the overview to check request and scheduler state."),
    );
}

pub(super) fn current_work(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    snapshot: Option<&Value>,
    observability: Option<&Value>,
    scheduler: Option<&Value>,
    measured: Option<&Value>,
    can_navigate: bool,
    restore_target: Option<&OverviewRestoreTarget>,
    restore_ctx: Option<&egui::Context>,
    save_ctx: Option<(&egui::Context, u64)>,
) -> Option<Action> {
    let t = |label| translations::text(locale, label);
    // Disabled sources can retain cached rows and counts. Treat both as unknown.
    let observability = observability.filter(|source| source["enabled"] != false);
    let scheduler = scheduler.filter(|source| source["enabled"] != false);
    let mut rows = Vec::new();
    let mut known_total = 0usize;
    let mut source_available = false;
    let mut truncated = false;
    let api_reports_zero = observability.is_some_and(|obs| {
        obs["enabled"] != false && {
            let reported_count = obs["active_request_count"].as_u64();
            let complete_list_count = obs["active_requests"].as_array().and_then(|requests| {
                (obs["active_requests_has_more"] != true).then_some(requests.len() as u64)
            });
            reported_count.or(complete_list_count) == Some(0)
                && obs["active_requests_has_more"] != true
                && obs["active_requests"].as_array().is_none_or(|rows| rows.is_empty())
        }
    });
    let scheduler_reports_zero = scheduler.is_some_and(|queue| {
        queue["enabled"] != false && {
            let running_zero = queue["inflight"]
                .as_u64()
                .map(|count| count == 0)
                .or_else(|| {
                    queue["inflight_jobs"].as_array().map(|jobs| {
                        jobs.is_empty()
                            && queue["inflight_jobs_truncated"] != true
                            && queue["has_more"] != true
                    })
                });
            let pending_zero = scheduler_count_value(
                Some(queue),
                "pending_jobs_total",
                Some("queued"),
                "pending_jobs",
                "pending_jobs_truncated",
            ).map(|count| count == 0);
            running_zero == Some(true) && pending_zero == Some(true)
                && queue["has_more"] != true
                && queue["inflight_jobs_truncated"] != true
                && queue["pending_jobs_truncated"] != true
                && queue["inflight_jobs"].as_array().is_none_or(|rows| rows.is_empty())
                && queue["pending_jobs"].as_array().is_none_or(|rows| rows.is_empty())
        }
    });
    let snapshot_stale = snapshot.is_some_and(|value| {
        value["snapshot_stale"] == true
            || value["dependency_status"]["telemetry.summary"]["stale"] == true
            || value["dependency_status"]["scheduler"]["stale"] == true
    });
    let source_stale = observability.is_some_and(|v| v["stale"] == true || v["summary_cache_stale"] == true)
        || scheduler.is_some_and(|v| v["stale"] == true);
    let last_reported = snapshot_stale || source_stale || snapshot.is_some_and(|value| {
        value["snapshot_cached"] == true || value["hub_online"] == false
    });
    if let Some(obs) = observability.filter(|obs| obs["enabled"] != false) {
        source_available = true;
        let requests = obs["active_requests"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        known_total += obs["active_request_count"]
            .as_u64()
            .map_or(requests.len(), |count| {
                count.min(usize::MAX as u64) as usize
            });
        truncated |= obs["active_requests_has_more"] == true;
        rows.extend(requests.iter().filter(|row| row.is_object()).map(|row| {
            let agent = row["agent"]
                .as_str()
                .filter(|v| !v.is_empty())
                .unwrap_or("—");
            let action = known_home_request_label(
                locale,
                row["action"].as_str().filter(|value| !value.is_empty()),
                row["route"].as_str().filter(|value| !value.is_empty()),
            )
                .unwrap_or(translations::text(locale, "Hub request"));
            CurrentWorkRow {
                state: "API request",
                source: if agent == "—" {
                    action.to_owned()
                } else {
                    format!("{agent} · {action}")
                },
                model: "—".into(),
                wait: "—".into(),
                duration_kind: "Request age",
                duration: elapsed_ms(&row["age_ms"]),
                reason: "—".into(),
                destination: "Active requests",
                request_id: records::recovery_request_id(row).map(str::to_owned),
            }
        }));
    }
    if let Some(queue) = scheduler.filter(|queue| queue["enabled"] != false) {
        source_available = true;
        let running = queue["inflight_jobs"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        let pending = queue["pending_jobs"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        known_total = known_total.saturating_add(scheduler_count_value(
            Some(queue), "inflight", None, "inflight_jobs", "inflight_jobs_truncated",
        ).map_or(running.len(), |value| value.min(usize::MAX as u64) as usize));
        known_total = known_total.saturating_add(scheduler_count_value(
            Some(queue), "pending_jobs_total", Some("queued"), "pending_jobs", "pending_jobs_truncated",
        ).map_or(pending.len(), |value| value.min(usize::MAX as u64) as usize));
        truncated |= queue["pending_jobs_truncated"] == true
            || queue["inflight_jobs_truncated"] == true
            || queue["has_more"] == true;
        rows.extend(running.iter().filter(|row| row.is_object()).map(|row| {
            CurrentWorkRow {
                state: "Scheduler running",
                source: scheduler_source(row),
                model: row["model"].as_str().unwrap_or("—").to_owned(),
                wait: elapsed_ms(&row["wait_ms"]),
                duration_kind: "Service time",
                duration: elapsed_ms(&row["service_ms"]),
                reason: "—".into(),
                destination: "Scheduler running",
                request_id: None,
            }
        }));
        rows.extend(pending.iter().filter(|row| row.is_object()).map(|row| {
            CurrentWorkRow {
                state: "Queued",
                source: scheduler_source(row),
                model: row["model"].as_str().unwrap_or("—").to_owned(),
                wait: elapsed_ms(&row["wait_ms"]),
                duration_kind: "Run time",
                duration: "—".into(),
                reason: wait_reason(locale, row["wait_reason"].as_str()),
                destination: "Scheduler queue",
                request_id: None,
            }
        }));
    }
    let mut action = None;
    let warming = snapshot.is_some_and(|value| value["snapshot_warming"] == true);
    let (loaded, used, period) = if warming {
        (
            t("Not reported").to_owned(),
            t("Not reported").to_owned(),
            String::new(),
        )
    } else {
        model_metric_values(locale, snapshot, measured)
    };
    let used = if used == t("Not reported") || used == t("No recorded inference") {
        used
    } else if period.is_empty() {
        used
    } else {
        format!("{used} · {period}")
    };
    let running = scheduler_count_value(scheduler, "inflight", None, "inflight_jobs", "inflight_jobs_truncated");
    let queued = scheduler_count_value(scheduler, "pending_jobs_total", Some("queued"), "pending_jobs", "pending_jobs_truncated");
    let display = |count: Option<u64>| count.map_or_else(|| t("Not reported").to_owned(), |value| value.to_string());
    let count_metrics = [
        (
            "Active requests",
            display(scheduler_count_value(
                observability, "active_request_count", None, "active_requests", "active_requests_has_more",
            )),
            "Active requests",
        ),
        (
            "Running jobs",
            display(running),
            "Scheduler running",
        ),
        (
            "Queued jobs",
            display(queued),
            "Scheduler queue",
        ),
    ];
    let model_metrics = [
        ("Main loaded models", loaded, "Models & search"),
        ("Models used · calls in period", used, "Model statistics"),
    ];
    let background = background_worker_parts(locale, snapshot);
    let background_idle = background.as_ref().is_some_and(|(_, active)| *active == Some(0));
    let background_unknown = background.as_ref().is_none_or(|(_, active)| active.is_none());
    if api_reports_zero && scheduler_reports_zero && (background_idle || background_unknown) {
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(t("Current work"), 19.0));
            let (label, color) = match (last_reported, background_idle) {
                (true, true) => (t("No work in last report"), ui.visuals().warn_fg_color),
                (true, false) => (t("No API or scheduler work in last report"), ui.visuals().warn_fg_color),
                (false, true) => (t("No current work reported"), theme::status_color(ui, Some(true))),
                (false, false) => (t("No API or scheduler work reported"), theme::muted(ui)),
            };
            theme::badge(ui, label, color);
        });
    } else if (snapshot_stale || source_stale)
        && !snapshot.is_some_and(|sample| sample["snapshot_stale"] == true)
    {
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(t("Current work"), 19.0));
            ui.colored_label(ui.visuals().warn_fg_color, t("Last reported · Current work may have changed."));
        });
    } else {
        theme::feature_heading(ui, t("Current work"));
    }
    let metric_spacing = ui.spacing().item_spacing.y;
    ui.spacing_mut().item_spacing.y = 3.0;
    if ui.available_width() < 460.0 {
        let metrics = count_metrics.iter().chain(model_metrics.iter()).cloned().collect::<Vec<_>>();
        action = current_work_compact_metric_rows(ui, locale, &metrics, can_navigate).or(action);
    } else if ui.available_width() >= 820.0 {
        let left = (ui.available_width() - ui.spacing().item_spacing.x) * 0.65;
        ui.horizontal_top(|ui| {
            ui.vertical(|ui| {
                ui.set_width(left);
                action = current_work_metric_group(ui, locale, &count_metrics, can_navigate)
                    .or(action.take());
            });
            ui.vertical(|ui| {
                ui.set_width(ui.available_width());
                for (label, value, destination) in &model_metrics {
                    action = current_work_metric_row(ui, locale, label, value, destination, can_navigate, MetricLayout::Model)
                        .or(action.take());
                }
            });
        });
        if let (Some(running @ 1..), Some(queued @ 1..)) = (running, queued) {
            theme::scheduler_chart(ui, locale, running, queued);
        }
    } else {
        action = current_work_metric_group(ui, locale, &count_metrics, can_navigate).or(action);
        if let (Some(running @ 1..), Some(queued @ 1..)) = (running, queued) {
            theme::scheduler_chart(ui, locale, running, queued);
        }
        ui.columns(2, |columns| {
            for (column, (label, value, destination)) in columns.iter_mut().zip(&model_metrics) {
                action = current_work_metric_row(column, locale, label, value, destination, can_navigate, MetricLayout::Inline)
                    .or(action.take());
            }
        });
    }
    if let Some((parts, active)) = background {
        ui.add_space(4.0);
        let label = t("Background worker");
        let idle = t("No worker loaded");
        if parts.first().is_some_and(|first| first == idle) {
            // Separate observed residency from configuration. Show any real
            // startup blocker and stale marker even on narrow screens.
            ui.horizontal_wrapped(|ui| {
                ui.small(label);
                theme::badge(ui, idle, theme::muted(ui));
                for detail in &parts[1..] {
                    if detail == t("Last reported") {
                        theme::badge(ui, detail, ui.visuals().warn_fg_color);
                    } else {
                        ui.add(egui::Label::new(egui::RichText::new(detail).size(12.0)).wrap());
                    }
                }
            });
        } else {
            let color = if active.is_some_and(|n| n > 0) { theme::accent(ui) } else { theme::muted(ui) };
            let status = parts.join(" · ");
            ui.add(egui::Label::new(egui::RichText::new(format!("{label}: {status}")).small().color(color)).wrap());
        }
        ui.add_space(4.0);
    }
    ui.spacing_mut().item_spacing.y = metric_spacing;
    let telemetry_unavailable = snapshot.is_some_and(|value| {
        value["dependency_status"]["telemetry.summary"]["degraded"] == true
            || value["observability"]["degraded"] == true
    });
    let scheduler_unavailable = snapshot.is_some_and(|value| {
        value["dependency_status"]["scheduler"]["degraded"] == true
            || value["scheduler"]["degraded"] == true
    });
    let api_not_reported =
        source_available && !rows.is_empty() && observability.is_none() && !telemetry_unavailable;
    let scheduler_not_reported =
        source_available && !rows.is_empty() && scheduler.is_none() && !scheduler_unavailable;
    if warming {
        if telemetry_unavailable {
            ui.colored_label(
                ui.visuals().error_fg_color,
                t("API request state unavailable."),
            );
        }
        if scheduler_unavailable {
            ui.colored_label(
                ui.visuals().error_fg_color,
                t("Scheduler state unavailable."),
            );
        }
        return action;
    }
    if telemetry_unavailable {
        ui.colored_label(
            ui.visuals().error_fg_color,
            t("API request state unavailable."),
        );
    }
    if scheduler_unavailable {
        ui.colored_label(
            ui.visuals().error_fg_color,
            t("Scheduler state unavailable."),
        );
    }
    if api_not_reported && scheduler_not_reported {
        ui.small(t("Request and scheduler counts are not reported."));
    } else if api_not_reported {
        ui.colored_label(
            theme::muted(ui),
            t("API request state not reported."),
        );
    } else if scheduler_not_reported {
        ui.colored_label(
            theme::muted(ui),
            t("Scheduler state not reported."),
        );
    }
    if !source_available {
        let failed = snapshot.is_some_and(|value| {
            value["success"] == false
                || value["dependency_status"]["telemetry.summary"]["degraded"] == true
                || value["dependency_status"]["scheduler"]["degraded"] == true
        });
        if failed {
            theme::empty_state(
                ui,
                t("Current work unavailable"),
                t("The Hub could not load request or scheduler state. Refresh to retry."),
            );
        } else {
            current_work_not_reported(ui, locale);
        }
        return None;
    }
    if rows.is_empty() && known_total > 0 {
        let reported_count = |source: Option<&Value>,
                              count_field: &str,
                              fallback_field: Option<&str>,
                              rows_field: &str,
                              truncated_field: &str| {
            source
                .and_then(|value| {
                    if let Some(count) = value[count_field]
                        .as_u64()
                        .or_else(|| fallback_field.and_then(|field| value[field].as_u64()))
                    {
                        return Some(count.to_string());
                    }
                    let rows = value[rows_field].as_array()?;
                    let truncated = value[truncated_field] == true || value["has_more"] == true;
                    if truncated && rows.is_empty() {
                        None
                    } else if truncated {
                        Some(t("At least {}").replace("{}", &rows.len().to_string()))
                    } else {
                        Some(rows.len().to_string())
                    }
                })
                .unwrap_or_else(|| t("Not reported").to_owned())
        };
        let detail = format!(
            "{}: {} · {}: {} · {}: {}. {}",
            t("Active API requests"),
            reported_count(
                observability,
                "active_request_count",
                None,
                "active_requests",
                "active_requests_has_more",
            ),
            t("Scheduler running"),
            reported_count(
                scheduler,
                "inflight",
                None,
                "inflight_jobs",
                "inflight_jobs_truncated",
            ),
            t("Queued"),
            reported_count(
                scheduler,
                "pending_jobs_total",
                Some("queued"),
                "pending_jobs",
                "pending_jobs_truncated",
            ),
            t("Work rows were not returned."),
        );
        theme::empty_state(ui, t("Current work details unavailable"), detail.as_str());
        let reported_positive = |source: Option<&Value>, count_field: &str, fallback_field: Option<&str>, rows_field: &str| {
            source
                .and_then(|value| {
                    value[count_field]
                        .as_u64()
                        .or_else(|| fallback_field.and_then(|field| value[field].as_u64()))
                        .or_else(|| value[rows_field].as_array().map(|rows| rows.len() as u64))
                })
                .is_some_and(|count| count > 0)
        };
        let destinations = [
            (
                reported_positive(observability, "active_request_count", None, "active_requests"),
                "Open active requests",
                "Active requests",
            ),
            (
                reported_positive(scheduler, "inflight", None, "inflight_jobs"),
                "Open running jobs",
                "Scheduler running",
            ),
            (
                reported_positive(scheduler, "pending_jobs_total", Some("queued"), "pending_jobs"),
                "Open queued jobs",
                "Scheduler queue",
            ),
        ];
        ui.horizontal_wrapped(|ui| {
            for (reported, label, destination) in destinations {
                if reported
                    && ui
                        .add_enabled(can_navigate, egui::Button::new(t(label)))
                        .clicked()
                {
                    action = Some(Action::View(destination));
                }
            }
        });
        return action;
    }
    if rows.is_empty() {
        if api_reports_zero && scheduler_reports_zero {
            // API/scheduler counts are shown above; the separate background
            // summary may still report active work or an unknown state.
        } else {
            let detail = match (api_reports_zero, scheduler_reports_zero, observability, scheduler) {
                (true, false, _, None) => t("Scheduler state not reported."),
                (false, true, None, _) => t("API request state not reported."),
                (true, false, _, Some(_)) => t("Running or queued job counts are missing."),
                (false, true, Some(_), _) => t("The active request count is missing."),
                _ => t("Some request or job counts are missing."),
            };
            ui.horizontal_wrapped(|ui| {
                ui.colored_label(ui.visuals().warn_fg_color, t("Current work partially reported"));
                ui.label(detail);
            });
        }
        return None;
    }
    const PREVIEW: usize = 5;
    let shown = rows.len().min(PREVIEW);
    let mut request_id_counts = std::collections::HashMap::<String, usize>::new();
    for row in &rows {
        if let Some(id) = row.request_id.as_ref() {
            *request_id_counts.entry(id.clone()).or_default() += 1;
        }
    }
    let rows = &rows[..shown];
    let mut render_row_action = |ui: &mut egui::Ui, row: &CurrentWorkRow, flush_right: bool| {
        let response = if flush_right {
            ui.allocate_ui_with_layout(
                egui::vec2(144.0, 30.0),
                egui::Layout::right_to_left(egui::Align::Center),
                |ui| {
                    ui.add_enabled(
                        can_navigate,
                        egui::Button::new(t(row.open_label()))
                            .min_size(egui::vec2(134.0, 30.0))
                            .wrap(),
                    )
                },
            )
            .inner
        } else {
            ui.add_enabled(can_navigate, egui::Button::new(t(row.open_label())).wrap())
        };
        let matches_target = current_work_restore_matches(
            restore_target,
            row.request_id.as_deref(),
        );
        restore_overview_button(&response, matches_target, restore_ctx);
        if response.clicked() {
            if let (Some((ctx, scope_id)), Some(id)) = (save_ctx, row.request_id.as_ref()) {
                if request_id_counts.get(id).copied() == Some(1) {
                    save_overview_restore_target(
                        ctx,
                        scope_id,
                        HomePanel::Live,
                        OverviewRowTarget::CurrentWorkRequest(id.clone()),
                    );
                } else {
                    clear_overview_restore_target(ctx, scope_id);
                }
            }
            action = Some(row.open());
        }
    };
    let state_color = |ui: &egui::Ui, state| match state {
        _ if last_reported => theme::muted(ui),
        "Queued" => theme::series_color(ui, 1),
        "Scheduler running" => theme::section_color(ui, 1),
        _ => theme::accent(ui),
    };
    let row_details = |row: &CurrentWorkRow| {
        [
            ("Model", &row.model),
            ("Wait", &row.wait),
            ("Wait reason", &row.reason),
        ]
        .into_iter()
        .filter(|(_, value)| !value.is_empty() && value.as_str() != "—")
        .map(|(label, value)| {
            if label == "Wait reason" && value == t("Reason reported · open scheduler details") {
                value.clone()
            } else {
                format!("{}: {value}", t(label))
            }
        })
        .collect::<Vec<_>>()
    };
    theme::card(ui).inner_margin(10).show(ui, |ui| {
        if ui.available_width() >= 900.0 {
            // Keep headers and values on the same tracks, even when a translated
            // reason wraps. A push_id around a Grid row makes it a single cell.
            let gap = 8.0;
            let button_width = 144.0;
            let show_model = rows.iter().any(|row| row.model != "—" && !row.model.is_empty());
            let show_wait = rows.iter().any(|row| row.wait != "—" && !row.wait.is_empty());
            let show_reason = rows.iter().any(|row| row.reason != "—" && !row.reason.is_empty());
            let omitted_fields = [
                ("Model", !show_model),
                ("Wait", !show_wait),
                ("Wait reason", !show_reason),
            ]
            .into_iter()
            .filter(|(_, omitted)| *omitted)
            .map(|(label, _)| t(label))
            .collect::<Vec<_>>();
            let columns = [
                ("State", 0.17, true),
                ("Agent / source", 0.23, true),
                ("Model", 0.13, show_model),
                ("Wait", 0.07, show_wait),
                ("Duration", 0.18, true),
                ("Wait reason", 0.22, show_reason),
            ]
            .into_iter()
            .filter(|(_, _, shown)| *shown)
            .collect::<Vec<_>>();
            let weight_total = columns.iter().map(|(_, weight, _)| *weight).sum::<f32>();
            let text_width = ui.available_width() - button_width - columns.len() as f32 * gap;
            let mut render_row = |ui: &mut egui::Ui, entry: Option<&CurrentWorkRow>| {
                let duration = entry.map(|row| format!("{}: {}", t(row.duration_kind), row.duration));
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = gap;
                    for (label, weight, _) in &columns {
                        let value = match entry {
                            Some(row) => match *label {
                                "State" => t(row.state),
                                "Agent / source" => row.source.as_str(),
                                "Model" => row.model.as_str(),
                                "Wait" => row.wait.as_str(),
                                "Duration" => duration.as_deref().unwrap_or_default(),
                                "Wait reason" => row.reason.as_str(),
                                _ => unreachable!("unknown current work column"),
                            },
                            None => t(*label),
                        };
                        let width = text_width * *weight / weight_total;
                        ui.allocate_ui_with_layout(
                            egui::vec2(width, 32.0),
                            egui::Layout::left_to_right(egui::Align::Center),
                            |ui| {
                                ui.set_width(width);
                                if *label == "State" {
                                    if let Some(row) = entry {
                                        theme::badge(ui, value, state_color(ui, row.state));
                                        return;
                                    }
                                    ui.add_space(8.0);
                                }
                                let text = egui::RichText::new(value);
                                let text = if entry.is_some() {
                                    text
                                } else {
                                    text.small().color(theme::muted(ui))
                                };
                                ui.add(egui::Label::new(text).wrap());
                            },
                        );
                    }
                    if let Some(row) = entry {
                        render_row_action(ui, row, true);
                    }
                });
            };
            let table_spacing = ui.spacing().item_spacing.y;
            ui.spacing_mut().item_spacing.y = 4.0;
            render_row(ui, None);
            for (index, row) in rows.iter().enumerate() {
                ui.separator();
                ui.push_id(("home_current_work", index), |ui| render_row(ui, Some(row)));
            }
            ui.spacing_mut().item_spacing.y = table_spacing;
            if !omitted_fields.is_empty() {
                let note = t("Not reported in these rows: {}.").replace("{}", &omitted_fields.join(", "));
                ui.label(egui::RichText::new(note).small().color(theme::muted(ui)));
            }
        } else if ui.available_width() >= 680.0 {
            for (index, row) in rows.iter().enumerate() {
                ui.push_id(("home_current_work_medium", index), |ui| {
                    let width = ui.available_width();
                    let state_width = 126.0;
                    let action_width = 144.0;
                    // Two gaps and a small inset keep rounded button edges inside the clip.
                    let details_width = width - state_width - action_width - 2.0 * 8.0 - 2.0;
                    ui.spacing_mut().item_spacing.y = 2.0;
                    ui.horizontal_top(|ui| {
                        ui.spacing_mut().item_spacing.x = 8.0;
                        ui.allocate_ui_with_layout(
                            egui::vec2(state_width, 32.0),
                            egui::Layout::left_to_right(egui::Align::Center),
                            |ui| {
                                ui.set_min_width(state_width);
                                theme::badge(ui, t(row.state), state_color(ui, row.state));
                            },
                        );
                        ui.allocate_ui_with_layout(
                            egui::vec2(details_width, 32.0),
                            egui::Layout::top_down(egui::Align::Min),
                            |ui| {
                                ui.set_width(details_width);
                                ui.horizontal_wrapped(|ui| {
                                    ui.add(
                                        egui::Label::new(egui::RichText::new(&row.source).strong())
                                            .wrap(),
                                    );
                                    if row.duration != "—" {
                                        ui.label(
                                            egui::RichText::new(format!(
                                                "{}: {}",
                                                t(row.duration_kind),
                                                row.duration
                                            ))
                                            .small()
                                            .color(theme::muted(ui)),
                                        );
                                    }
                                });
                                let details = row_details(row);
                                if !details.is_empty() {
                                    ui.add(
                                        egui::Label::new(
                                            egui::RichText::new(details.join(" · "))
                                                .small()
                                                .color(theme::muted(ui)),
                                        )
                                        .wrap(),
                                    );
                                }
                            },
                        );
                        render_row_action(ui, row, true);
                    });
                    if index + 1 < shown {
                        ui.separator();
                    }
                });
            }
        } else {
            for (index, row) in rows.iter().enumerate() {
                ui.push_id(("home_current_work_compact", index), |ui| {
                    ui.vertical(|ui| {
                        ui.spacing_mut().item_spacing.y = 2.0;
                        ui.horizontal_wrapped(|ui| {
                            theme::badge(ui, t(row.state), state_color(ui, row.state));
                            ui.strong(&row.source);
                        });
                        ui.horizontal_wrapped(|ui| {
                            if row.duration != "—" {
                                ui.label(egui::RichText::new(format!(
                                    "{}: {}", t(row.duration_kind), row.duration
                                )).small().color(theme::muted(ui)));
                            }
                            render_row_action(ui, row, false);
                        });
                        let details = row_details(row);
                        if !details.is_empty() {
                            ui.label(details.join(" · "));
                        }
                    });
                    if index + 1 < shown {
                        ui.separator();
                    }
                });
            }
        }
    });
    let count_text = if shown < known_total || truncated {
        format!(
            "{} {} {} {} {}{}",
            t("Showing"),
            shown,
            t("of"),
            known_total.max(rows.len()),
            t("reported records"),
            if truncated {
                format!(" · {}", t("More work is available in the linked view."))
            } else {
                String::new()
            }
        )
    } else {
        format!("{} {}", shown, t("reported records"))
    };
    ui.small(count_text);
    if observability.is_none() {
        let failed = snapshot.is_some_and(|value| {
            value["success"] == false
                || value["dependency_status"]["telemetry.summary"]["degraded"] == true
        });
        ui.small(if failed {
            t("Active API request details are unavailable; refresh to retry.")
        } else {
            t("Active API request details were not reported.")
        });
    }
    if scheduler.is_none() {
        let failed = snapshot.is_some_and(|value| {
            value["success"] == false || value["dependency_status"]["scheduler"]["degraded"] == true
        });
        ui.small(if failed {
            t("Scheduler details are unavailable; refresh to retry.")
        } else {
            t("Scheduler details were not reported.")
        });
    }
    action
}

fn wait_reason(locale: settings::Locale, reason: Option<&str>) -> String {
    let label = match reason {
        Some("gpu-reservation") => "Waiting for a GPU reservation",
        Some("gpu-capacity") | Some("gpu-vram-estimate-required") => "Waiting for GPU capacity",
        Some("model-switch") => "Waiting for model switch",
        Some("model-affinity") => "Waiting for model availability",
        Some("model-capacity") => "Waiting for model capacity",
        Some("background-idle") => "Background work waits for idle time",
        Some("ready") => "Ready to start",
        Some(_) => "Reason reported · open scheduler details",
        None => "—",
    };
    translations::text(locale, label).to_owned()
}

struct ProjectInventory<'a> {
    total: Option<usize>,
    project_groups: Option<usize>,
    worktrees: Option<usize>,
    groups: Vec<ProjectGroup<'a>>,
}

struct ProjectGroup<'a> {
    projects: Vec<&'a Value>,
}

fn project_waiting_reasons(
    visible: &[ProjectGroup<'_>],
    status_stale: bool,
) -> std::collections::BTreeMap<String, usize> {
    let mut waiting_reasons = std::collections::BTreeMap::<String, usize>::new();
    if !status_stale {
        for project in visible.iter().flat_map(|group| group.projects.iter()) {
            if let Some(("Waiting", reason)) = crate::records::project_current_detail(project) {
                if is_known_project_wait_reason(reason) {
                    *waiting_reasons.entry(reason.to_owned()).or_default() += 1;
                }
            }
        }
    }
    waiting_reasons
}

fn project_waiting_summary(
    locale: settings::Locale,
    groups: &[ProjectGroup<'_>],
    status_stale: bool,
) -> Option<(String, String)> {
    let waiting_reasons = project_waiting_reasons(groups, status_stale);
    if waiting_reasons.is_empty() {
        return None;
    }
    let total = waiting_reasons.values().sum::<usize>();
    let label = format!("{} · {total}", translations::text(locale, "Waiting"));
    let reasons = waiting_reasons
        .iter()
        .map(|(reason, count)| {
            format!("{} · {count}", overview_wait_reason(locale, reason))
        })
        .collect::<Vec<_>>()
        .join("\n");
    Some((label, reasons))
}

fn canonical_project_identity(project: &Value) -> Option<String> {
    ["git_common_dir", "canonical_root"]
        .iter()
        .filter_map(|key| project[*key].as_str())
        .find(|value| !value.trim().is_empty())
        .map(|value| value.replace('\\', "/").trim_end_matches('/').to_owned())
        .filter(|value| !value.is_empty())
}

fn project_inventory(preprocessing: Option<&Value>) -> ProjectInventory<'_> {
    let Some(rows) = preprocessing.and_then(|value| value["projects"].as_array()) else {
        return ProjectInventory {
            total: None,
            project_groups: None,
            worktrees: None,
            groups: vec![],
        };
    };
    let mut roots = std::collections::HashSet::new();
    let mut group_indices = std::collections::HashMap::<String, usize>::new();
    let mut complete = true;
    let mut identities_complete = true;
    let mut worktree_metadata_complete = true;
    let mut worktrees = 0;
    let mut groups = Vec::<ProjectGroup<'_>>::new();
    for row in rows {
        if row["registration_status"] == "unregistered" {
            continue;
        }
        let Some(root) = row["root"].as_str().filter(|root| !root.trim().is_empty()) else {
            complete = false;
            identities_complete = false;
            worktree_metadata_complete = false;
            continue;
        };
        if !roots.insert(root) {
            complete = false;
            identities_complete = false;
            worktree_metadata_complete = false;
            continue;
        }
        match row["is_worktree"].as_bool() {
            Some(true) => worktrees += 1,
            Some(false) => (),
            None => worktree_metadata_complete = false,
        }
        if let Some(identity) = canonical_project_identity(row) {
            if let Some(index) = group_indices.get(&identity).copied() {
                groups[index].projects.push(row);
            } else {
                group_indices.insert(identity, groups.len());
                groups.push(ProjectGroup {
                    projects: vec![row],
                });
            }
        } else {
            identities_complete = false;
            groups.push(ProjectGroup {
                projects: vec![row],
            });
        }
    }
    for group in &mut groups {
        group
            .projects
            .sort_by_key(|project| project_priority(project));
    }
    groups.sort_by_key(|group| {
        group
            .projects
            .first()
            .map(|project| project_priority(project))
            .unwrap_or((true, 2))
    });
    ProjectInventory {
        total: complete.then_some(roots.len()),
        project_groups: (complete && identities_complete).then_some(groups.len()),
        worktrees: (complete && worktree_metadata_complete).then_some(worktrees),
        groups,
    }
}

pub(super) fn project_overview_totals(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    preprocessing: Option<&Value>,
    status_stale: bool,
) -> bool {
    if preprocessing
        .and_then(|value| value["projects"].as_array())
        .is_none()
    {
        return false;
    }
    let projects = project_inventory(preprocessing);
    let waiting_inline = if projects.groups.len() <= PROJECT_PAGE_SIZE {
        project_waiting_summary(locale, &projects.groups, status_stale)
    } else {
        None
    };
    let display =
        |value: Option<usize>| value.map_or_else(|| "—".into(), |count| count.to_string());
    ui.horizontal_wrapped(|ui| {
        ui.label(theme::title(translations::text(locale, "Project groups"), 17.0));
        ui.strong(display(projects.project_groups));
        ui.add_space(4.0);
        ui.add(
            egui::Label::new(format!(
                "{} · {}",
                translations::text(locale, "Registered roots: {}")
                    .replace("{}", &display(projects.total)),
                translations::text(locale, "Worktrees: {}").replace("{}", &display(projects.worktrees)),
            ))
            .wrap(),
        );
        if let Some((label, reasons)) = &waiting_inline {
            ui.separator();
            ui.add(egui::Label::new(egui::RichText::new(label).small()).truncate())
                .on_hover_text(reasons);
        }
    });
    if (projects.total.is_none()
        || projects.project_groups.is_none()
        || projects.worktrees.is_none())
        && !projects.groups.is_empty()
    {
        ui.small(translations::text(locale, "Partial inventory · Some records are incomplete or duplicated; affected totals are shown as —."));
    }
    true
}

fn project_path_preview(root: &str) -> String {
    let mut parts = root.rsplit(['/', '\\']).filter(|part| !part.is_empty());
    let separator = root
        .rfind(['/', '\\'])
        .map(|index| &root[index..index + 1])
        .unwrap_or("\\");
    match (parts.next(), parts.next()) {
        (Some(name), Some(parent)) if !parent.ends_with(':') => {
            format!("…{separator}{parent}{separator}{name}")
        }
        _ => root.to_owned(),
    }
}

fn project_snapshot_is_warming(snapshot: Option<&Value>) -> bool {
    snapshot.is_some_and(|value| {
        value["success"] != false
            && (value["snapshot_warming"] == true
                || value["dependency_status"]["snapshot"] == "warming"
                || value["dependency_status"]["snapshot"]["status"] == "warming")
    })
}

fn project_inventory_loading(snapshot: Option<&Value>, read_pending: bool) -> bool {
    if project_snapshot_is_warming(snapshot) {
        return read_pending;
    }
    read_pending
        && !snapshot.is_some_and(|value| value["degraded"] == true || value["success"] == false)
        && (snapshot.is_none()
            || component(snapshot, "preprocessing", "preprocessing.status")
                .and_then(|value| value["projects"].as_array())
                .is_none())
}

fn project_inventory_retains_last_good(
    snapshot: Option<&Value>,
    overview_read_pending: bool,
    cached_available: bool,
) -> bool {
    if !cached_available {
        return false;
    }
    let warming = project_snapshot_is_warming(snapshot);
    if !warming
        && snapshot.is_some_and(|value| value["degraded"] == true || value["success"] == false)
    {
        return false;
    }
    let inventory_missing = snapshot.is_none()
        || component(snapshot, "preprocessing", "preprocessing.status")
            .and_then(|value| value["projects"].as_array())
            .is_none();
    warming || (overview_read_pending && inventory_missing)
}

fn project_priority(project: &Value) -> (bool, u8) {
    let active = project["root_available"] != false
        && matches!(project["status"].as_str(), Some("running" | "indexing"));
    let worktree = match project["is_worktree"].as_bool() {
        Some(false) => 0,
        Some(true) => 1,
        None => 2,
    };
    (!active, worktree)
}

fn project_status(project: &Value, stale: bool) -> (&'static str, &'static str) {
    let state = crate::records::project_state(project);
    if stale {
        return if state == "missing" {
            ("Folder last reported missing", "warning")
        } else {
            ("Indexing status stale", "warning")
        };
    }
    match state {
        "missing" => ("Folder unavailable", "warning"),
        "error" => ("Indexing needs attention", "error"),
        "paused" => ("Indexing paused", "warning"),
        "waiting" => ("Indexing waiting", "warning"),
        "degraded" => ("Indexing degraded", "warning"),
        "unavailable" => ("Indexing unavailable", "warning"),
        "running" => ("Indexing", "running"),
        "ready" => ("Indexed", "ready"),
        "queued" => ("Indexing queued", "queued"),
        _ if project["status"] == "idle" => ("Indexing idle", "unknown"),
        _ => ("Indexing state unreported", "unknown"),
    }
}

fn project_group_status_summary(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    status_counts: &std::collections::BTreeMap<(&'static str, &'static str), usize>,
) {
    ui.horizontal_wrapped(|ui| {
        for ((status, state), count) in status_counts {
            let label = translations::status_count(locale, status, *count);
            let color = theme::state_color(ui, state);
            egui::Frame::new()
                .fill(color.gamma_multiply(if ui.visuals().dark_mode { 0.13 } else { 0.08 }))
                .corner_radius(5)
                .inner_margin(egui::Margin::symmetric(7, 3))
                .show(ui, |ui| {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(label).color(color).size(12.0).strong(),
                        )
                        .extend(),
                    );
                });
        }
    });
}

fn localized_request_outcome(locale: settings::Locale, outcome: &str) -> String {
    ["Failed", "Succeeded", "Outcome unknown"]
        .into_iter()
        .find_map(|prefix| {
            outcome
                .strip_prefix(prefix)
                .map(|detail| format!("{}{}", translations::text(locale, prefix), detail))
        })
        .unwrap_or_else(|| outcome.to_owned())
}

pub(super) enum Action {
    Endpoints(EndpointSummaryAction),
    View(&'static str),
    Project(String),
    Trace(String),
    LinkedTrace(String),
    RequestHistory,
}

fn directory_column(ui: &mut egui::Ui, width: f32, draw: impl FnOnce(&mut egui::Ui)) {
    ui.allocate_ui_with_layout(
        egui::vec2(width, 32.0),
        egui::Layout::left_to_right(egui::Align::Center),
        |ui| {
            ui.set_width(width);
            draw(ui);
        },
    );
}

#[derive(Clone, Copy)]
struct ProjectRowColumns {
    status: f32,
    open: f32,
}

fn project_row_columns(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    projects: &[&Value],
    status_stale: bool,
) -> ProjectRowColumns {
    let open_label = translations::text(locale, "Open project");
    let browse_label = translations::text(locale, "Browse projects");
    let open_text_width = ui.fonts_mut(|fonts| {
        fonts
            .layout_no_wrap(
                open_label.to_owned(),
                ui.style().text_styles[&egui::TextStyle::Button].clone(),
                ui.visuals().text_color(),
            )
            .size()
            .x
    });
    let browse_text_width = if projects.iter().any(|project| crate::records::project_state(project) == "missing") {
        ui.fonts_mut(|fonts| fonts.layout_no_wrap(
            browse_label.to_owned(), ui.style().text_styles[&egui::TextStyle::Button].clone(),
            ui.visuals().text_color(),
        ).size().x)
    } else { 0.0 };
    let open = (open_text_width.max(browse_text_width) + ui.spacing().button_padding.x * 2.0)
        .max(ui.spacing().interact_size.x)
        + 6.0;
    let status = projects
        .iter()
        .map(|project| {
            let (label, _) = project_status(project, status_stale);
            let text = translations::text(locale, label);
            let text_width = ui.fonts_mut(|fonts| {
                fonts
                    .layout_no_wrap(
                        text.to_owned(),
                        egui::FontId::proportional(12.0),
                        ui.visuals().text_color(),
                    )
                    .size()
                    .x
            });
            let badge = text_width + 14.0;
            let worktree = if project["is_worktree"] == true {
                let label = translations::text(locale, "Worktree");
                ui.fonts_mut(|fonts| {
                    fonts
                        .layout_no_wrap(
                            label.to_owned(),
                            egui::TextStyle::Small.resolve(ui.style()),
                            ui.visuals().text_color(),
                        )
                        .size()
                        .x
                        + ui.spacing().item_spacing.x
                })
            } else {
                0.0
            };
            let progress = if overview_progress(project, status_stale).is_some() {
                64.0 + ui.spacing().item_spacing.x
            } else {
                0.0
            };
            (badge + progress + worktree).max(120.0)
        })
        .fold(120.0_f32, f32::max);
    ProjectRowColumns { status, open }
}

fn overview_wait_reason(locale: settings::Locale, reason: &str) -> String {
    let known = [
        "GPU busy",
        "Queued for worker execution",
        "Waiting for scheduler background capacity",
    ];
    for label in known {
        if reason == label {
            return translations::text(locale, label).to_owned();
        }
    }
    if let Some(detail) = reason.strip_prefix("Waiting for preprocessing slot") {
        return format!(
            "{}{}",
            translations::text(locale, "Waiting for preprocessing slot"),
            detail
        );
    }
    reason.to_owned()
}

fn is_known_project_wait_reason(reason: &str) -> bool {
    reason == "GPU busy"
        || reason == "Queued for worker execution"
        || reason == "Waiting for scheduler background capacity"
        || reason.starts_with("Waiting for preprocessing slot")
}

fn overview_progress(project: &Value, stale: bool) -> Option<f64> {
    if stale || project["phase_progress_measured"] != true
        || crate::records::project_state(project) != "running"
    {
        return None;
    }
    project["overall_progress_pct"].as_f64().filter(|n| (0.0..=100.0).contains(n))
}

#[test]
fn overview_progress_requires_a_current_measured_running_project() {
    use serde_json::json;

    let mut project = json!({"status":"running", "phase_progress_measured": true, "overall_progress_pct":47.9});
    assert_eq!(overview_progress(&project, false), Some(47.9));
    assert_eq!(overview_progress(&project, true), None);
    project["phase_progress_measured"] = json!(false);
    assert_eq!(overview_progress(&project, false), None);
    project["phase_progress_measured"] = json!(true);
    project["overall_progress_pct"] = json!(100.1);
    assert_eq!(overview_progress(&project, false), None);
    project["overall_progress_pct"] = json!(0);
    assert_eq!(overview_progress(&project, false), Some(0.0));
    project["status"] = json!("missing");
    assert_eq!(overview_progress(&project, false), None);
}

fn project_row(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    project: &Value,
    can_navigate: bool,
    status_stale: bool,
    live_progress_stale: bool,
    columns: ProjectRowColumns,
) -> Option<Action> {
    let root = project["root"].as_str().expect("validated project root");
    let name = project["project"]
        .as_str()
        .filter(|name| !name.trim().is_empty())
        .unwrap_or_else(|| shell::repository_name(root));
    let open_label = translations::text(locale, "Open project");
    let open_button_width = columns.open;
    let open_button_height = ui.spacing().interact_size.y;
    let status_width = columns.status;
    let mut action = None;
    ui.push_id(("global_project", root), |ui| {
        let draw_status = |ui: &mut egui::Ui| {
            let (label, state) = project_status(project, status_stale);
            let color = theme::state_color(ui, state);
            let response = egui::Frame::new()
                .fill(color.gamma_multiply(if ui.visuals().dark_mode { 0.13 } else { 0.08 }))
                .corner_radius(5)
                .inner_margin(egui::Margin::symmetric(7, 3))
                .show(ui, |ui| {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(translations::text(locale, label))
                                .color(color)
                                .size(12.0)
                                .strong(),
                        )
                        .extend(),
                    )
                })
                .inner;
            if let Some(percent) = overview_progress(project, status_stale || live_progress_stale) {
                let title = match locale {
                    settings::Locale::Czech => "Celkový postup",
                    settings::Locale::English => "Overall progress",
                };
                let detail = format!("{title} · {}%", percent.floor());
                let width = ui.available_width().min(64.0);
                if width >= 32.0 {
                    ui.vertical(|ui| {
                        ui.set_width(width);
                        ui.spacing_mut().item_spacing.y = 1.0;
                        ui.small(format!("{}%", percent.floor())).on_hover_text(&detail);
                        theme::meter(ui, percent as f32 / 100.0, None, width, color)
                            .on_hover_text(&detail);
                    });
                }
            }
            if !status_stale {
                if let Some(("Waiting", reason)) = crate::records::project_current_detail(project) {
                    if is_known_project_wait_reason(reason) {
                        response
                            .clone()
                            .on_hover_text(overview_wait_reason(locale, reason));
                    }
                }
            }
            if project["is_worktree"] == true {
                let worktree = translations::text(locale, "Worktree");
                ui.add(egui::Label::new(egui::RichText::new(worktree).small()).truncate())
                    .on_hover_text(worktree);
            }
            response
        };
        let mut draw_open = |ui: &mut egui::Ui| {
            let missing = crate::records::project_state(project) == "missing";
            let enabled = can_navigate;
            let button_label = if missing { translations::text(locale, "Browse projects") } else { open_label };
            let disabled_reason = translations::text(
                locale,
                if missing && status_stale {
                    "Folder was last reported missing. Refresh projects to check again."
                } else if missing {
                    "This registered folder is missing."
                } else {
                    "Resolve the open prompt before switching projects."
                },
            );
            let response = ui
                .add_enabled(
                    enabled,
                    egui::Button::new(button_label).min_size(egui::vec2(
                        open_button_width,
                        open_button_height,
                    )),
                )
                .on_hover_text(if missing { format!("{root}\n{disabled_reason}") } else { root.to_owned() })
                .on_disabled_hover_text(disabled_reason);
            response.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Button,
                    enabled,
                    if missing {
                        format!("{button_label} · {root} · {disabled_reason}")
                    } else if enabled {
                        format!("{} · {root}", translations::text(locale, "Open project"))
                    } else {
                        format!(
                            "{} · {root} · {disabled_reason}",
                            translations::text(locale, "Open project")
                        )
                    },
                )
            });
            if response.clicked() {
                action = Some(if missing { Action::View("Projects") } else { Action::Project(root.to_owned()) });
            }
        };
        // Egui may round allocated column widths by a fraction of a point;
        // reserve a small inset so the fixed action button never leaks past
        // the panel edge at narrow sizes.
        let width = (ui.available_width() - 2.0).max(0.0);
        let gap = 8.0;
        let minimum_identity_path_width = 112.0;
        let fits_single_row = width
            >= minimum_identity_path_width + status_width + open_button_width + gap * 3.0;
        if fits_single_row {
            let flexible = (width - gap * 3.0 - status_width - open_button_width).max(0.0);
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = gap;
                directory_column(ui, flexible * 0.42, |ui| {
                    let response = ui
                        .add(egui::Label::new(theme::title(name, 14.0)).truncate())
                        .on_hover_text(name);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, true, name)
                    });
                });
                directory_column(ui, flexible * 0.58, |ui| {
                    let response = ui.add(
                        egui::Label::new(
                            egui::RichText::new(project_path_preview(root))
                                .size(11.0)
                                .color(theme::muted(ui)),
                        )
                        .truncate(),
                    )
                    .on_hover_text(root);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, true, root)
                    });
                });
                directory_column(ui, status_width, |ui| {
                    draw_status(ui);
                });
                directory_column(ui, open_button_width, |ui| {
                    draw_open(ui);
                });
            });
        } else {
            ui.horizontal(|ui| {
                let identity_width = (width - 8.0).max(0.0);
                let name_width = identity_width * 0.42;
                let path_width = identity_width * 0.58;
                directory_column(ui, name_width, |ui| {
                    let response = ui
                        .add(egui::Label::new(theme::title(name, 14.0)).truncate())
                        .on_hover_text(name);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, true, name)
                    });
                });
                directory_column(ui, path_width, |ui| {
                    let response = ui.add(
                        egui::Label::new(
                            egui::RichText::new(project_path_preview(root))
                                .size(11.0)
                                .color(theme::muted(ui)),
                        )
                        .truncate(),
                    )
                    .on_hover_text(root);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, true, root)
                    });
                });
            });
            if width >= status_width + 8.0 + open_button_width {
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 0.0;
                    directory_column(ui, status_width, |ui| {
                        draw_status(ui);
                    });
                    ui.add_space(8.0);
                    draw_open(ui);
                });
            } else {
                draw_status(ui);
                draw_open(ui);
            }
        }
        if let Some(summary) = crate::views::projects::project_live_preprocessing_summary(
            project, locale, status_stale || live_progress_stale, Default::default(),
        ) {
            ui.add(egui::Label::new(egui::RichText::new(summary).small()).wrap());
        }
        if !status_stale {
            if let Some((label @ ("Last indexing error" | "Waiting"), detail)) =
                crate::records::project_current_detail(project)
            {
                if label != "Waiting" || !is_known_project_wait_reason(detail) {
                    let text = format!("{}: {detail}", translations::text(locale, label));
                    ui.add(
                        egui::Label::new(egui::RichText::new(&text).color(ui.visuals().warn_fg_color))
                            .truncate(),
                    )
                    .on_hover_text(text);
                }
            }
        }
    });
    action
}

fn project_inventory_skeleton(ui: &mut egui::Ui, locale: settings::Locale) {
    ui.horizontal(|ui| {
        ui.spinner();
        ui.label(translations::text(
            locale,
            "Loading registered project roots…",
        ));
    });
    ui.horizontal(|ui| {
        let fill = ui.visuals().widgets.inactive.bg_fill;
        for width in [104.0, 72.0, 136.0] {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 12.0), egui::Sense::hover());
            ui.painter().rect_filled(rect, 3.0, fill);
        }
    });
}

#[allow(clippy::too_many_arguments)]
fn project_cards(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    inventory: &ProjectInventory<'_>,
    page_id: egui::Id,
    indexing_disabled: bool,
    loading: bool,
    can_navigate: bool,
    status_stale: bool,
    live_progress_stale: bool,
) -> Option<Action> {
    let mut action = None;
    if indexing_disabled {
        ui.small(translations::text(locale, "Indexing disabled"));
    }
    if loading && inventory.groups.is_empty() && inventory.total.is_none() {
        project_inventory_skeleton(ui, locale);
    } else {
        if loading {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.small(translations::text(locale, "Refreshing project inventory…"));
            });
        }
        if inventory.groups.is_empty() {
            match inventory.total {
                Some(0) => theme::empty_state(ui, translations::text(locale, "No registered projects yet"), translations::text(locale, "Browse projects to add a folder. Hub activity is available without selecting a project.")),
                _ => theme::empty_state(ui, translations::text(locale, "Project inventory not reported"), translations::text(locale, "Refresh the overview or open Projects. An unavailable inventory is not an empty registration list.")),
            }
        }
    }
    let count = inventory.groups.len();
    let last_page = count.saturating_sub(1) / PROJECT_PAGE_SIZE;
    let mut page = ui
        .ctx()
        .data(|data| data.get_temp::<usize>(page_id))
        .unwrap_or_default()
        .min(last_page);
    if last_page > 0 {
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    page > 0,
                    egui::Button::new(translations::text(locale, "Previous projects")),
                )
                .clicked()
            {
                page -= 1;
            }
            if ui
                .add_enabled(
                    page < last_page,
                    egui::Button::new(translations::text(locale, "Next projects")),
                )
                .clicked()
            {
                page += 1;
            }
            let start = page * PROJECT_PAGE_SIZE;
            let visible = &inventory.groups[start..count.min(start + PROJECT_PAGE_SIZE)];
            let waiting_reasons = project_waiting_reasons(visible, status_stale);
            let mut page_label = translations::text(locale, "Page {} of {}")
                .replacen("{}", &(page + 1).to_string(), 1)
                .replacen("{}", &(last_page + 1).to_string(), 1);
            let reasons = waiting_reasons
                .iter()
                .map(|(reason, count)| {
                    format!("{} · {count}", overview_wait_reason(locale, reason))
                })
                .collect::<Vec<_>>()
                .join("\n");
            if !waiting_reasons.is_empty() {
                let waiting_count = waiting_reasons.values().sum::<usize>();
                page_label.push_str(" · ");
                page_label.push_str(
                    &translations::text(locale, "Known waits here: {}")
                        .replace("{}", &waiting_count.to_string()),
                );
            }
            let response = ui.add(egui::Label::new(&page_label).truncate());
            if !reasons.is_empty() {
                response.on_hover_text(format!("{page_label}\n{reasons}"));
            }
        });
        ui.add_space(6.0);
    }
    ui.data_mut(|data| data.insert_temp(page_id, page));
    let start = page * PROJECT_PAGE_SIZE;
    let visible = &inventory.groups[start..count.min(start + PROJECT_PAGE_SIZE)];
    let standalone_projects = visible
        .iter()
        .filter(|group| group.projects.len() == 1)
        .map(|group| group.projects[0])
        .collect::<Vec<_>>();
    let standalone_columns = project_row_columns(ui, locale, &standalone_projects, status_stale);
    for group in visible {
        if group.projects.len() == 1 {
            action = project_row(
                ui,
                locale,
                group.projects[0],
                can_navigate,
                status_stale,
                live_progress_stale,
                standalone_columns,
            )
            .or(action);
        } else {
            let first = group.projects[0];
            let root = first["root"].as_str().expect("validated project root");
            let name = first["project"]
                .as_str()
                .filter(|name| !name.trim().is_empty())
                .unwrap_or_else(|| shell::repository_name(root));
            let title = translations::text(locale, "Registered roots: {}").replacen(
                "{}",
                &group.projects.len().to_string(),
                1,
            );
            let label = format!("{name} · {title}");
            let mut status_counts = std::collections::BTreeMap::<(&'static str, &'static str), usize>::new();
            for project in &group.projects {
                let status = project_status(project, status_stale);
                *status_counts.entry(status).or_default() += 1;
            }
            let group_columns = project_row_columns(ui, locale, &group.projects, status_stale);
            ui.push_id(("global_project_group", root), |ui| {
                let group_view = ui.collapsing(label, |ui| {
                    for (index, project) in group.projects.iter().enumerate() {
                        if index > 0 {
                            ui.separator();
                        }
                        action = project_row(
                            ui,
                            locale,
                            project,
                            can_navigate,
                            status_stale,
                            live_progress_stale,
                            group_columns,
                        )
                        .or(action.take());
                    }
                });
                if group_view.body_returned.is_none() {
                    project_group_status_summary(ui, locale, &status_counts);
                }
            });
        }
        ui.separator();
    }
    if visible
        .iter()
        .flat_map(|group| group.projects.iter())
        .any(|project| project["root_available"].as_bool().is_none())
    {
        ui.small(translations::text(locale, "Indexing status does not confirm that a folder is available. Check folder availability in Projects."));
    }
    action
}

fn recent_requests(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    observability: Option<&Value>,
    loading: bool,
    can_navigate: bool,
    restore_target: Option<&OverviewRestoreTarget>,
    restore_ctx: Option<&egui::Context>,
    save_ctx: Option<(&egui::Context, u64)>,
) -> Option<Action> {
    let mut action = None;
    let records = observability
        .filter(|value| value["enabled"] != false && value["mode"] != "minimal"
            && value["recent_http_status"] != "unavailable")
        .and_then(|value| value["recent_http"].as_array());
    let Some(records) = records else {
        if loading
            && observability.is_none_or(|value| {
                value["enabled"] != false && value["mode"] != "minimal"
            })
        {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(locale, "Loading request history…"));
            });
            ui.small(translations::text(
                locale,
                "The overview read is still in progress; this source has not reported its records yet.",
            ));
            return None;
        }
        let (title, detail) = if observability.is_some_and(|value| value["enabled"] == false) {
            ("Request telemetry disabled", "No recent request history was reported. Telemetry settings apply to future captures.")
        } else if observability.is_some_and(|value| value["mode"] == "minimal") {
            (
                "Detailed request history unavailable",
                "Minimal telemetry reports counters without retained request records.",
            )
        } else {
            (
                "Request history not reported",
                "Refresh the overview or open request history to inspect its availability.",
            )
        };
        theme::empty_state(
            ui,
            translations::text(locale, title),
            translations::text(locale, detail),
        );
        let history_available = observability.is_none_or(|value| value["enabled"] != false && value["mode"] != "minimal");
        if can_navigate && history_available
            && theme::quiet_button(ui, translations::text(locale, "Open request history")).clicked()
        {
            return Some(Action::RequestHistory);
        }
        return None;
    };
    let malformed_records = records.iter().any(|record| !record.is_object());
    if malformed_records && !records.iter().any(Value::is_object) {
        theme::empty_state(
            ui,
            translations::text(locale, "Request history not reported"),
            translations::text(locale, "Refresh the overview or open request history to inspect its availability."),
        );
        if can_navigate && theme::quiet_button(ui, translations::text(locale, "Open request history")).clicked() {
            return Some(Action::RequestHistory);
        }
        return None;
    }
    let preview_records = records
        .iter()
        .filter(|record| record.is_object())
        .take(REQUEST_PREVIEW)
        .collect::<Vec<_>>();
    let show_project = preview_records
        .iter()
        .any(|record| record["root"].as_str().is_some_and(|root| !root.trim().is_empty()));
    if records.is_empty() {
        theme::empty_state(
            ui,
            translations::text(locale, "No recent records in this snapshot"),
            translations::text(
                locale,
                "This does not establish that no tasks or model executions occurred.",
            ),
        );
    }
    if observability
        .is_some_and(|value| value["stale"] == true || value["summary_cache_stale"] == true
            || value["recent_http_status"] == "stale")
    {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(locale, "Last reported · Request history is stale."),
        );
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs_f64());
    let button_font = ui.style().text_styles[&egui::TextStyle::Button].clone();
    let button_color = ui.visuals().text_color();
    let button_padding = ui.spacing().button_padding.x;
    let interaction_width = ui.spacing().interact_size.x;
    let action_gap = ui.spacing().item_spacing.x;
    let measure_button = |ui: &mut egui::Ui, label: &str| {
        let text_width = ui.fonts_mut(|fonts| {
            fonts
                .layout_no_wrap(label.to_owned(), button_font.clone(), button_color)
                .size()
                .x
        });
        (text_width + button_padding * 2.0 + 6.0).max(interaction_width)
    };
    let shared_actions_width = measure_button(ui, translations::text(locale, "Details"))
        + if preview_records
            .iter()
            .any(|record| recent_debug_trace_id(record).is_some())
        {
            action_gap + measure_button(ui, translations::text(locale, "Trace"))
        } else {
            0.0
        };
    let shared_status_width = preview_records
        .iter()
        .map(|record| {
            let outcome = localized_request_outcome(locale, &records::request_outcome(record));
            ui.fonts_mut(|fonts| {
                fonts
                    .layout_no_wrap(
                        outcome,
                        egui::FontId::proportional(12.0),
                        button_color,
                    )
                    .size()
                    .x
                    + 20.0
            })
        })
        .fold(145.0_f32, f32::max);
    let age_font = egui::TextStyle::Small.resolve(ui.style());
    let shared_age_width = preview_records
        .iter()
        .map(|record| {
            let display = records::localized_relative_time(
                locale,
                "created_at",
                &record["created_at"],
                now,
            )
            .unwrap_or_else(|| translations::text(locale, "Time not reported").into());
            ui.fonts_mut(|fonts| {
                fonts
                    .layout_no_wrap(display, age_font.clone(), button_color)
                    .size()
                    .x
                    + 4.0
            })
        })
        .fold(65.0_f32, f32::max);
    let mut row_keys = std::collections::HashMap::<String, usize>::new();
    for (index, record) in records
        .iter()
        .filter(|record| record.is_object())
        .take(REQUEST_PREVIEW)
        .enumerate()
    {
        let safe = inspector::sanitized_record(record);
        let root = safe["root"]
            .as_str()
            .filter(|root| !root.is_empty());
        let action_label = known_home_request_label(
            locale,
            record["action"].as_str().filter(|value| !value.is_empty()),
            record["route"].as_str().filter(|value| !value.is_empty()),
        )
            .unwrap_or(translations::text(locale, "Hub request"));
        let trace_id = recent_debug_trace_id(record);
        let key_base = recent_request_key(record, &safe, index);
        let stable_key = unique_recent_request_key(&key_base, &mut row_keys);
        ui.push_id(("global_request", stable_key.clone()), |ui| {
            let details_id = ui.make_persistent_id("request_details");
            let mut expanded = ui.data_mut(|data| data.get_temp::<bool>(details_id)).unwrap_or(false);
            let raw_outcome = records::request_outcome(record);
            let state = if raw_outcome.starts_with("Failed") {
                "error"
            } else if raw_outcome.starts_with("Succeeded") {
                "success"
            } else if raw_outcome.starts_with("Outcome unknown") {
                "warning"
            } else {
                "unknown"
            };
            let outcome = localized_request_outcome(locale, &raw_outcome);
            let age = records::localized_relative_time(
                locale,
                "created_at",
                &record["created_at"],
                now,
            );
            let age_display = age
                .as_deref()
                .unwrap_or_else(|| translations::text(locale, "Time not reported"));
            let draw_identity = |ui: &mut egui::Ui| {
                let action_response = ui.add(
                    egui::Label::new(egui::RichText::new(action_label).strong()).truncate(),
                ).on_hover_text(action_label);
                action_response.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::Label,
                        true,
                        action_label,
                    )
                });
            };
            let draw_project = |ui: &mut egui::Ui| {
                let display = root.map(project_request_label).unwrap_or("—");
                let response = ui.add(
                    egui::Label::new(
                        egui::RichText::new(display)
                            .size(12.0)
                            .color(theme::muted(ui)),
                    )
                    .truncate(),
                );
                if let Some(root) = root {
                    response.on_hover_text(format!(
                        "{}: {root}",
                        translations::text(locale, "Project root")
                    ));
                } else {
                    let accessible = translations::text(locale, "Project not recorded");
                    response
                        .on_hover_text(accessible)
                        .widget_info(|| {
                            egui::WidgetInfo::labeled(
                                egui::Role::Label,
                                true,
                                accessible,
                            )
                        });
                }
            };
            let draw_status = |ui: &mut egui::Ui| {
                let response = theme::badge(ui, &outcome, theme::state_color(ui, state));
                response.on_hover_text(&outcome);
            };
            let draw_age = |ui: &mut egui::Ui| {
                let response = ui.add(
                    egui::Label::new(egui::RichText::new(age_display).small()).truncate(),
                );
                response.on_hover_text(age_display);
            };
            let mut draw_actions = |ui: &mut egui::Ui| {
                if let Some(id) = trace_id {
                    let response = ui
                        .add_enabled(
                            can_navigate,
                            egui::Button::new(translations::text(locale, "Trace")).wrap(),
                        )
                        .on_hover_text(id);
                    response.widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Button,
                            can_navigate,
                            format!(
                                "{} · {id}",
                                translations::text(locale, "Find request trace")
                            ),
                        )
                    });
                    let matches_target = recent_request_restore_matches(
                        restore_target,
                        &stable_key,
                    );
                    restore_overview_button(&response, matches_target, restore_ctx);
                    if response.clicked() {
                        if let Some((ctx, scope_id)) = save_ctx {
                            let id_count = records
                                .iter()
                                .filter(|item| recent_debug_trace_id(item) == Some(id))
                                .count();
                            if id_count == 1 {
                                save_overview_restore_target(
                                    ctx,
                                    scope_id,
                                    HomePanel::Requests,
                                    OverviewRowTarget::RecentRequest(stable_key.clone()),
                                );
                            } else {
                                clear_overview_restore_target(ctx, scope_id);
                            }
                        }
                        action = Some(Action::LinkedTrace(id.to_owned()));
                    }
                }
                let details = ui.selectable_label(expanded, translations::text(locale, "Details"));
                details.widget_info(|| egui::WidgetInfo::labeled(
                    egui::Role::Button, true, translations::text(locale, "Technical details"),
                ));
                if details.clicked() {
                    expanded = !expanded;
                    ui.data_mut(|data| data.insert_temp(details_id, expanded));
                }
                ui.ctx().accesskit_node_builder(details.id, |node| node.set_expanded(expanded));
            };
            let width = ui.available_width();
            let gap = 6.0;
            let actions_width = shared_actions_width;
            let status_width = shared_status_width;
            let age_width = shared_age_width;
            let minimum_identity_width: f32 = 120.0;
            let minimum_project_width: f32 = 64.0;
            let minimum_identity_project_width: f32 = (minimum_identity_width / 0.68)
                .max(minimum_project_width / 0.32);
            let fit_project_row = show_project
                && width
                    >= minimum_identity_project_width
                        + status_width
                        + age_width
                        + actions_width
                        + gap * 4.0;
            let fit_no_project_row = !show_project
                && width >= minimum_identity_width + status_width + age_width + actions_width + gap * 3.0;
            if fit_project_row {
                let usable = (width - gap * 4.0).max(0.0);
                let identity_project_width = (usable - actions_width - status_width - age_width).max(0.0);
                let columns = [
                    identity_project_width * 0.68,
                    identity_project_width * 0.32,
                    status_width,
                    age_width,
                    actions_width,
                ];
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = gap;
                    directory_column(ui, columns[0], draw_identity);
                    directory_column(ui, columns[1], draw_project);
                    directory_column(ui, columns[2], draw_status);
                    directory_column(ui, columns[3], draw_age);
                    directory_column(ui, columns[4], |ui| {
                        ui.horizontal(|ui| {
                            ui.spacing_mut().item_spacing.x = action_gap;
                            draw_actions(ui);
                        });
                    });
                });
            } else if fit_no_project_row {
                let identity_width =
                    (width - gap * 3.0 - actions_width - status_width - age_width).max(0.0);
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = gap;
                    directory_column(ui, identity_width, draw_identity);
                    directory_column(ui, status_width, draw_status);
                    directory_column(ui, age_width, draw_age);
                    directory_column(ui, actions_width, |ui| {
                        ui.horizontal(|ui| {
                            ui.spacing_mut().item_spacing.x = action_gap;
                            draw_actions(ui);
                        });
                    });
                });
            } else {
                if show_project {
                    ui.horizontal(|ui| {
                        ui.spacing_mut().item_spacing.x = 7.0;
                        directory_column(ui, width * 0.64, draw_identity);
                        directory_column(ui, width * 0.30, draw_project);
                    });
                } else {
                    directory_column(ui, width, draw_identity);
                }
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 7.0;
                    directory_column(ui, width * 0.42, draw_status);
                    directory_column(ui, width * 0.21, draw_age);
                    ui.horizontal_wrapped(draw_actions);
                });
            }
            if expanded {
                if let Some(request_id) = records::recovery_request_id(record) {
                    ui.label(format!(
                        "{}: {request_id}",
                        translations::text(locale, "Request ID")
                    ));
                }
                ui.label(format!(
                    "{}: {}",
                    translations::text(locale, "Project root"),
                    root.unwrap_or(translations::text(locale, "Project not recorded"))
                ));
                let action = safe["action"].as_str().filter(|name| !name.is_empty());
                ui.label(format!(
                    "{}: {}",
                    translations::text(locale, "Action"),
                    action.unwrap_or(translations::text(locale, "Request action unreported"))
                ));
                if let Some(route) = safe["route"].as_str().filter(|route| !route.trim().is_empty()) {
                    ui.label(format!("{}: {route}", request_route_label(locale)));
                }
            }
        });
        ui.add_space(4.0);
    }
    if records.len() > REQUEST_PREVIEW || malformed_records {
        let shown = records.iter().filter(|row| row.is_object()).take(REQUEST_PREVIEW).count();
        ui.small(translations::text(locale, "{} of {} received HTTP records")
            .replacen("{}", &shown.to_string(), 1)
            .replacen("{}", &records.len().to_string(), 1));
    }
    action
}

fn project_request_label(root: &str) -> &str {
    root.rsplit(['/', '\\'])
        .find(|part| !part.is_empty())
        .unwrap_or(root)
}

fn recent_debug_trace_id(record: &Value) -> Option<&str> {
    record["debug_trace_id"].as_str().filter(|id| {
        id.len() == 32 && id.bytes().all(|byte| byte.is_ascii_hexdigit())
    })
}

fn recent_request_key(record: &Value, safe: &Value, index: usize) -> String {
    if let Some(id) = recent_debug_trace_id(record) {
        return format!("debug-trace:{id}");
    }
    let created_at = record["created_at"].to_string();
    if let Some(id) = records::recovery_request_id(record) {
        return format!("request:{}", serde_json::json!([id, created_at]));
    }
    let action = safe["action"].as_str().unwrap_or_default();
    let status = safe["status_code"].to_string();
    let root = safe["root"].as_str().unwrap_or_default();
    if created_at == "null" && action.is_empty() && status == "null" && root.is_empty() {
        format!("fallback:row-{index}")
    } else {
        format!("fallback:{}", serde_json::json!([created_at, action, status, root]))
    }
}

fn unique_recent_request_key(base: &str, seen: &mut std::collections::HashMap<String, usize>) -> String {
    let occurrence = seen.entry(base.to_owned()).or_default();
    let key = format!("{base}:{}", *occurrence);
    *occurrence += 1;
    key
}

impl Desktop {
    pub(super) fn open_home_request_history(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Requests").expect("Requests view");
        if !self.can_navigate() || !self.navigate(page, view) {
            return;
        }
        self.reset_request_filters();
        self.clear_response();
        self.refresh(ctx);
    }

    pub(super) fn home_global_overview(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        connection: HomeConnection,
        insight_id: egui::Id,
    ) {
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview");
        let snapshot_warming_state = snapshot.and_then(|value| value["snapshot_warming"].as_bool());
        let snapshot_warming = snapshot_warming_state == Some(true);
        let warming_refresh_id = egui::Id::unique((
            "overview_warming_refresh_attempted",
            self.scope_id,
            self.repo.as_str(),
        ));
        let refresh_attempted_before = ctx.data(|data| {
            data.get_temp::<bool>(warming_refresh_id).unwrap_or(false)
        });
        let (refresh_attempted, refresh_due) =
            overview_warming_refresh_state(snapshot_warming_state, refresh_attempted_before);
        if refresh_attempted != refresh_attempted_before {
            if refresh_attempted {
                ctx.data_mut(|data| data.insert_temp(warming_refresh_id, true));
            } else {
                ctx.data_mut(|data| data.remove_temp::<bool>(warming_refresh_id));
            }
        }
        let current_preprocessing = component(snapshot, "preprocessing", "preprocessing.status");
        let inventory_cache_id = egui::Id::unique((
            "overview_project_inventory_cache",
            self.scope_id,
            self.repo.as_str(),
        ));
        if let Some(cached_preprocessing) = current_preprocessing
            .filter(|_| {
                snapshot.is_some_and(|value| !records::preprocessing_status_stale(value))
            })
            .filter(|value| value["projects"].as_array().is_some())
            .filter(|_| {
                snapshot.is_some_and(|value| {
                    !project_snapshot_is_warming(Some(value))
                        && value["degraded"] != true
                        && value["success"] != false
                })
            })
        {
            let cached_preprocessing = cached_preprocessing.clone();
            ctx.data_mut(|data| data.insert_temp(inventory_cache_id, cached_preprocessing));
        }
        if let Some(projects) = current_preprocessing
            .filter(|_| {
                self.can_seed_registry_from_overview()
                    && snapshot.is_some_and(|value| !records::preprocessing_status_stale(value))
            })
            .and_then(|value| value["projects"].as_array())
        {
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique("registered_project_inventory"),
                    projects.clone(),
                );
            });
        }
        let overview_read_pending = self.latest_view_read.is_some_and(|(scope, view, request)| {
            scope == self.scope_id
                && view == self.view_id
                && self
                    .operations
                    .iter()
                    .any(|operation| operation.request_id == request)
        });
        let cached_inventory = ctx.data(|data| data.get_temp::<Value>(inventory_cache_id));
        let using_cached_inventory = project_inventory_retains_last_good(
            snapshot,
            overview_read_pending,
            cached_inventory.is_some(),
        );
        let cached_preprocessing = if using_cached_inventory {
            cached_inventory
        } else {
            None
        };
        let observability = component(snapshot, "observability", "telemetry.summary");
        let scheduler = component(snapshot, "scheduler", "scheduler");
        let measured = measured_summary(observability);
        let read_pending = self.current_read_is_pending();
        let mut action = None;
        let can_navigate = self.can_navigate();
        let panel_id = egui::Id::unique(("home_panel", self.scope_id));
        let mut panel = ctx.data(|data| data.get_temp::<HomePanel>(panel_id)).unwrap_or_default();
        let restore_target = take_overview_restore_target(
            ctx, self.scope_id, !read_pending && (snapshot.is_some() || self.response_error.is_some()),
        );
        if let Some(target) = &restore_target {
            panel = target.panel;
        }
        let panel_before_controls = panel;
        let snapshot_stale = snapshot.is_some_and(|value| {
            value["snapshot_stale"] == true
                || value["dependency_status"].as_object().is_some_and(|sources| {
                    sources.values().any(|source| source["stale"] == true)
                })
        });
        let snapshot_partial =
            snapshot.is_some_and(|value| value["degraded"] == true || value["success"] == false);
        let inventory_warming = project_snapshot_is_warming(snapshot);
        let has_existing_inventory = using_cached_inventory
            || current_preprocessing
                .and_then(|value| value["projects"].as_array())
                .is_some();
        let show_inline_refresh = has_existing_inventory
            && connection.online == Some(true)
            && !snapshot_stale
            && ((overview_read_pending && !snapshot_partial)
                || (inventory_warming && using_cached_inventory));
        let inline_refresh_detail = if inventory_warming {
            translations::text(
                self.locale,
                "Showing previous results while the overview loads.",
            )
        } else {
            translations::text(
                self.locale,
                "Refreshing… Showing previous results.",
            )
        };
        let tabs = [
            (HomePanel::Live, "Right now", "Right now", "Now"),
            (HomePanel::Usage, "Usage & estimates", "Usage & estimates", "Usage"),
            (HomePanel::Requests, "Requests", "Recent requests", "Requests"),
            (HomePanel::Projects, "Projects", "Project summary", "Projects"),
            (HomePanel::Tools, "Diagnostic tools", "Diagnostic tools", "Tools"),
        ];
        let mut tab_font = egui::TextStyle::Heading.resolve(ui.style());
        tab_font.size = 13.0;
        let available = ui.available_width() - 100.0 - ui.spacing().item_spacing.x * tabs.len() as f32;
        // Match theme::tab padding. Keep summary names until even the short
        // navigation labels would push the refresh indicator onto a new line.
        let fits = |short: [bool; 5]| {
            tabs.iter().zip(short).map(|((_, _, full, brief), compact)| {
                let key = if compact { *brief } else { *full };
                ui.painter().layout_no_wrap(
                    translations::text(self.locale, key).to_owned(),
                    tab_font.clone(),
                    ui.visuals().text_color(),
                ).size().x + 20.0
            }).sum::<f32>() <= available
        };
        let compact_tabs = [[false; 5], [true, true, false, false, true]]
            .into_iter()
            .find(|flags| fits(*flags))
            .unwrap_or([true; 5]);
        ui.horizontal_wrapped(|ui| {
            for (index, (target, ax_label, full_display_key, compact_label)) in
                tabs.into_iter().enumerate()
            {
                let full_label = translations::text(self.locale, ax_label);
                let full_display_label = translations::text(self.locale, full_display_key);
                let is_compact = compact_tabs[index];
                let display_label = if is_compact {
                    translations::text(self.locale, compact_label)
                } else {
                    full_display_label
                };
                let response = theme::tab(ui, display_label, panel == target);
                let response = if is_compact {
                    response.on_hover_text(full_display_label)
                } else {
                    response
                };
                response.widget_info(|| {
                    egui::WidgetInfo::selected(
                        egui::Role::Button,
                        ui.is_enabled(),
                        panel == target,
                        full_label,
                    )
                });
                if response.clicked() {
                    panel = target;
                }
            }
            ui.allocate_ui_with_layout(
                egui::vec2(100.0, ui.spacing().interact_size.y),
                egui::Layout::left_to_right(egui::Align::Center),
                |ui| {
                    if show_inline_refresh {
                        let label = if overview_read_pending { "Refreshing…" } else { "Last reported" };
                        let response = ui.add(egui::Label::new(
                            egui::RichText::new(translations::text(self.locale, label)).small()
                        ).truncate());
                        response
                            .on_hover_text(inline_refresh_detail)
                            .widget_info(|| {
                                egui::WidgetInfo::labeled(
                                    egui::Role::Label,
                                    true,
                                    inline_refresh_detail,
                                )
                            });
                    }
                },
            );
        });
        let manual_panel_navigation = panel != panel_before_controls;
        ctx.data_mut(|data| data.insert_temp(panel_id, panel));
        let note = match snapshot {
            Some(_) | None if show_inline_refresh => "",
            Some(_) if connection.online != Some(true) => "Last known data. Refresh when reconnected.",
            Some(_) if read_pending && snapshot_stale => "Refreshing… Some data is out of date.",
            Some(_) if snapshot_stale => "Some data is out of date. Refresh before acting.",
            Some(_) if using_cached_inventory => "Refreshing… Showing previous results.",
            None if read_pending && using_cached_inventory => "Refreshing… Showing previous results.",
            None if read_pending => "Loading overview…",
            None => "Overview not loaded. Refresh to try again.",
            Some(value) if project_snapshot_is_warming(Some(value)) && read_pending => "Preparing overview…",
            Some(value) if project_snapshot_is_warming(Some(value)) => "Overview still loading. Refresh to retry.",
            Some(_) if read_pending && snapshot_partial => "Refreshing… Some data is unavailable (—).",
            Some(_) if snapshot_partial => "Some data is unavailable (—).",
            Some(_) if read_pending => "Refreshing… Showing previous results.",
            Some(_) => "",
        };
        if !note.is_empty() {
            let note = translations::text(self.locale, note);
            if inventory_warming {
                ui.label(egui::RichText::new(note).color(theme::muted(ui)));
            } else {
                ui.colored_label(ui.visuals().warn_fg_color, note);
            }
        }
        if let Some(note) = cached_snapshot_note(self.locale, snapshot) {
            ui.small(egui::RichText::new(note).color(theme::muted(ui)));
        }
        let mut refresh_missing_snapshot = false;
        if snapshot.is_none() && !read_pending && connection.online == Some(true) {
            let label = translations::text(self.locale, "Refresh overview");
            let response = ui.add_enabled(can_navigate, egui::Button::new(label));
            response.widget_info(|| {
                egui::WidgetInfo::labeled(egui::Role::Button, can_navigate, label)
            });
            refresh_missing_snapshot = response.clicked();
        }
        match panel {
            HomePanel::Live => {
                action = current_work(
                    ui,
                    self.locale,
                    snapshot,
                    observability,
                    scheduler,
                    measured,
                    can_navigate,
                    restore_target.as_ref(),
                    Some(ctx),
                    Some((ctx, self.scope_id)),
                )
                .or(action);
                if savings_preview(ui, self.locale, measured, &self.selected_pricing_profile) {
                    panel = HomePanel::Usage;
                    ctx.data_mut(|data| data.insert_temp(panel_id, panel));
                    ctx.request_repaint();
                }
                summary::render_recent_patterns(ui, snapshot.unwrap_or(&Value::Null), self.locale,
                    connection.online != Some(true));
                super::home_live_charts(
                    ui,
                    self.locale,
                    &self.live_telemetry_samples,
                    self.auto_probe,
                );
                action = endpoint_metrics(ui, self.locale, snapshot, true).or(action);
                ui.horizontal_wrapped(|ui| {
                    if theme::quiet_button(ui, translations::text(self.locale, "Performance & health"))
                        .clicked()
                    {
                        ctx.data_mut(|data| data.insert_temp(insight_id, true));
                    }
                    if theme::quiet_button(ui, translations::text(self.locale, "Explore models")).clicked()
                    {
                        action = Some(Action::View("Models & search"));
                    }
                });
            }
            HomePanel::Usage => {
                action = runtime_metrics(
                    ui,
                    self.locale,
                    measured,
                    &mut self.selected_pricing_profile,
                ).or(action);
            }
            HomePanel::Requests => {
                action = recent_requests(
                    ui,
                    self.locale,
                    observability,
                    overview_read_pending,
                    can_navigate,
                    restore_target.as_ref(),
                    Some(ctx),
                    Some((ctx, self.scope_id)),
                )
                .or(action);
            }
            HomePanel::Projects => {
                let preprocessing = cached_preprocessing
                    .as_ref()
                    .or(current_preprocessing);
                let preprocessing_status_stale = !using_cached_inventory
                    && snapshot.is_some_and(records::preprocessing_status_stale);
                let summary_preprocessing = if using_cached_inventory {
                    preprocessing
                } else if inventory_warming
                    && current_preprocessing
                        .and_then(|value| value["projects"].as_array())
                        .is_some_and(|projects| projects.is_empty())
                {
                    None
                } else {
                    preprocessing
                };
                let mut projects = project_inventory(preprocessing);
                if inventory_warming
                    && !using_cached_inventory
                    && projects.groups.is_empty()
                    && projects.total == Some(0)
                {
                    projects.total = None;
                    projects.project_groups = None;
                    projects.worktrees = None;
                }
                let inventory_available = preprocessing
                    .and_then(|value| value["projects"].as_array())
                    .is_some()
                    && !(inventory_warming
                        && !using_cached_inventory
                        && projects.total.is_none());
                let inventory_loading = !inventory_available
                    && (inventory_warming
                        || !snapshot.is_some_and(|value| {
                            value["degraded"] == true || value["success"] == false
                        }))
                    && project_inventory_loading(snapshot, read_pending);
                let project_page_id =
                    egui::Id::unique(("home_project_page", self.scope_id));
                let indexing_disabled =
                    preprocessing.is_some_and(|value| value["enabled"] == false);
                self.home_projects_summary(
                    ui,
                    summary_preprocessing,
                    preprocessing_status_stale,
                );
                // A warming snapshot without an outstanding read already has a retry notice.
                if !inventory_warming || inventory_available || inventory_loading {
                    action = project_cards(
                        ui,
                        self.locale,
                        &projects,
                        project_page_id,
                        indexing_disabled,
                        inventory_loading,
                        can_navigate,
                        preprocessing_status_stale,
                        using_cached_inventory,
                    )
                    .or(action);
                }
            }
            HomePanel::Tools => {
                if let Some(view) = self.home_monitoring_shortcuts(ui) {
                    action = Some(Action::View(view));
                }
            }
        }
        match action {
            Some(Action::Endpoints(group)) => self.open_endpoint_group(ctx, group),
            Some(Action::View(view)) => {
                let (page, view) = view_destination(view).expect("Home destination");
                self.open_destination(ctx, page, view);
            }
            Some(Action::Project(root)) => self.open_project_view(ctx, root, "Overview"),
            Some(Action::Trace(request_id)) => {
                self.open_request_trace_search(ctx, request_id);
            }
            Some(Action::LinkedTrace(id)) => {
                self.open_linked_trace(ctx, id);
            }
            Some(Action::RequestHistory) => self.open_home_request_history(ctx),
            None => {}
        }
        if refresh_missing_snapshot
            && self.current() == "Overview"
            && self.snapshot_view == "Overview"
            && connection.online == Some(true)
            && !self.current_read_is_pending()
        {
            self.refresh(ctx);
        }
        let refresh_safe = snapshot_warming
            && self.current() == "Overview"
            && self.snapshot_view == "Overview"
            && connection.online == Some(true)
            && self.auto_probe
            && panel == HomePanel::Live
            && !manual_panel_navigation
            && !self.current_read_is_pending()
            && !overview_text_edit_focused(ctx)
            && !ctx.input(|input| input.pointer.any_pressed() || input.pointer.any_down());
        let retry_id = egui::Id::unique(("overview_warming_retry", self.scope_id, self.repo.as_str()));
        let now = ctx.input(|input| input.time);
        if !snapshot_warming {
            ctx.data_mut(|data| data.remove_temp::<f64>(retry_id));
        }
        let next_retry = ctx.data(|data| data.get_temp::<f64>(retry_id));
        if refresh_safe && (refresh_due || overview_warming_retry_due(now, next_retry)) {
            // A warmup can outlast the first follow-up. Retry at a bounded
            // interval while the live panel remains safe to refresh.
            ctx.data_mut(|data| {
                data.insert_temp(warming_refresh_id, true);
                data.insert_temp(retry_id, now + 5.0);
            });
            self.refresh(ctx);
        } else if refresh_safe {
            if let Some(at) = next_retry {
                ctx.request_repaint_after(std::time::Duration::from_secs_f64((at - now).max(0.1)));
            }
        }
    }
}

#[cfg(test)]
#[path = "home_global_tests.rs"]
mod tests;
