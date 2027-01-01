//! Native operator summary. Do not convert unknown or stale observations to zero.
#[path = "i18n/summary.rs"]
mod translations;

use eframe::egui;
use serde_json::Value;

/// Summary metrics share the same geometry across operational views. Values stay
/// explicit about missing evidence; a missing counter never produces a zero bar.
fn metric_display_value(value: &str, locale: crate::settings::Locale) -> String {
    match value {
        "Unavailable" => translations::text(locale, "Unavailable").to_owned(),
        "Unknown" => translations::text(locale, "Unknown").to_owned(),
        "Stale" => translations::text(locale, "Stale").to_owned(),
        "Offline" => translations::text(locale, "Offline").to_owned(),
        "Unverified" => translations::text(locale, "Unverified").to_owned(),
        "Attention" => translations::text(locale, "Attention").to_owned(),
        "Live" => translations::text(locale, "Live").to_owned(),
        _ => value.to_owned(),
    }
}

#[cfg(test)]
mod training_pipeline_status_ui_tests {
    use super::render_training_pipeline;
    use crate::settings::Locale;
    use eframe::egui;
    use serde_json::json;

    fn labels(snapshot: &serde_json::Value, locale: Locale) -> Vec<String> {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let output = crate::run_ui_frame(&ctx, Default::default(), |root_ui| {
            egui::CentralPanel::default().show(root_ui, |ui| {
                render_training_pipeline(ui, snapshot, locale);
            });
        });
        output
            .platform_output
            .accesskit_update
            .expect("accessibility tree")
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect()
    }

    #[test]
    fn training_pipeline_view_renders_only_aggregate_status_counts() {
        let snapshot = json!({"model_training_pipeline": {
            "storage_status": "available",
            "example_count": 7,
            "by_stage": {"approved": 2},
            "teacher_queue_count": 2,
            "teacher_queue_by_status": {"queued": 1, "running": 1, "paused": 0, "verified": 0, "abstained": 0, "cancelled": 0},
            "training_job_count": 3,
            "training_jobs_by_status": {"queued": 1, "running": 1, "paused": 0, "failed": 0, "complete": 1, "cancelled": 0},
            "teacher_route": {"status": "configured", "tasks": ["embedding"]},
            "capture_configuration": {"enabled": true, "mode": "metadata", "personal_root_count": 0, "personal_code_root_count": 0}
        }});
        let rendered = labels(&snapshot, Locale::English);
        for expected in [
            "Training pipeline",
            "Examples: 7",
            "Approved: 2",
            "Teacher queue: 2",
            "Training jobs: 3",
            "Queued: 1",
            "Complete: 1",
            "Teacher route: configured · tasks: 1",
            "Capture: enabled · mode: metadata · personal roots: 0",
        ] {
            assert!(rendered.iter().any(|label| label == expected), "missing {expected:?} in {rendered:?}");
        }
        assert!(!rendered.iter().any(|label| label.contains("job-")));
    }

    #[test]
    fn role_review_distinguishes_bound_groups_from_unbound_examples() {
        let snapshot = json!({"model_training_pipeline": {
            "storage_status": "available",
            "role_review": {"status": "available", "roles": {
                "decision": {"approved_groups": 2, "unbound_approved_examples": 1},
                "embedding": {"approved_groups": 0, "unbound_approved_examples": 3},
                "preprocessing": {"approved_groups": 4}
            }}
        }});
        let rendered = labels(&snapshot, Locale::English);
        for expected in [
            "Decision · Approved groups: 2 · Unbound examples: 1",
            "Embeddings · Approved groups: 0 · Unbound examples: 3",
            "Preprocessing · Approved groups: 4 · Unbound examples: Not verified",
            "Metadata counts do not establish model qualification.",
        ] {
            assert!(rendered.iter().any(|label| label == expected), "missing {expected:?} in {rendered:?}");
        }
        let missing = labels(&json!({"model_training_pipeline": {"storage_status": "available"}}), Locale::English);
        assert!(missing.iter().any(|label| label == "Role review not verified."));
    }

    #[test]
    fn artifact_status_is_independent_of_pipeline_storage() {
        let snapshot = json!({
            "decision_artifacts": {"status": "available", "revision": 3, "roles": {
                "context_budget": {"status": "unverified", "contract_version": "v1", "artifact_sha256": "abc"}
            }}
        });
        let rendered = labels(&snapshot, Locale::English);
        for expected in [
            "Pinned Decision artifacts",
            "Revision: 3",
            "context_budget · Not verified · v1 · SHA-256 abc",
            "File integrity does not establish runtime execution.",
            "Pipeline status unavailable; counts are not verified.",
        ] {
            assert!(rendered.iter().any(|label| label == expected), "missing {expected:?} in {rendered:?}");
        }
    }

    #[test]
    fn unavailable_pipeline_status_does_not_render_zero_counts() {
        let rendered = labels(&json!({}), Locale::English);
        assert!(rendered.iter().any(|label| label == "Pipeline status unavailable; counts are not verified."));
        assert!(!rendered.iter().any(|label| label.contains(": 0")));
    }
}

fn metric_grid(
    ui: &mut egui::Ui,
    values: &[(&'static str, String, &'static str)],
    locale: crate::settings::Locale,
) {
    let columns = if values.len() == 6 && ui.available_width() >= 600.0 {
        3
    } else if ui.available_width() >= 780.0 {
        4
    } else if ui.available_width() >= 450.0 {
        2
    } else {
        1
    };
    let common = values.first().map(|value| value.2)
        .filter(|detail| values.len() > 1 && !detail.is_empty() && values.iter().all(|v| v.2 == *detail));
    if let Some(detail) = common {
        ui.small(translations::text(locale, detail));
    }
    for row in values.chunks(columns) {
        ui.columns(columns.min(row.len()), |columns| {
                for (ui, (label, value, detail)) in columns.iter_mut().zip(row) {
                    egui::Frame::new().fill(ui.visuals().faint_bg_color).corner_radius(8)
                        .inner_margin(10).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 5.0;
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(translations::text(locale, label))
                                .size(12.0)
                                .color(crate::theme::muted(ui)),
                        )
                        .wrap(),
                    );
                    let unavailable = matches!(value.as_str(), "Unavailable" | "Unknown" | "Stale");
                    let value = metric_display_value(value, locale);
                    ui.add(
                        egui::Label::new(
                            crate::theme::title(&value, if unavailable || value.chars().count() > 9 { 18.0 } else { 25.0 })
                                .color(if unavailable {
                                    crate::theme::muted(ui)
                                } else {
                                    ui.visuals().text_color()
                                }),
                        )
                        .wrap(),
                    )
                    .on_hover_text(&value);
                    if common.is_none() && !detail.is_empty() {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(translations::text(locale, detail))
                                    .size(11.0)
                                    .color(crate::theme::muted(ui)),
                            )
                            .wrap(),
                        );
                    }
                });
            }
        });
        ui.add_space(7.0);
    }
}

fn section_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &'static str,
    subtitle: &'static str,
    content: impl FnOnce(&mut egui::Ui),
) {
    crate::theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        crate::theme::section_heading(
            ui,
            translations::text(locale, title),
            translations::text(locale, subtitle),
        );
        ui.add_space(12.0);
        content(ui);
    });
    ui.add_space(16.0);
}

fn numeric(value: &Value) -> Option<f64> {
    value.as_f64().filter(|value| value.is_finite())
}

fn percentage(value: &Value) -> Option<f32> {
    numeric(value)
        .filter(|value| (0.0..=100.0).contains(value))
        .map(|value| value as f32 / 100.0)
}

fn number_label(value: f64) -> String {
    if value.abs() >= 1_000_000.0 {
        format!("{:.1}m", value / 1_000_000.0)
    } else if value.abs() >= 10_000.0 {
        format!("{:.1}k", value / 1_000.0)
    } else if value.fract() == 0.0 {
        format!("{value:.0}")
    } else {
        format!("{value:.1}")
    }
}

/// A labelled comparison, not a composition: each bar is normalized to the
/// largest measured magnitude. Signed values retain a visible zero baseline.
fn comparison_bars(ui: &mut egui::Ui, rows: &[(String, f64)], unit: &str) {
    let maximum = rows
        .iter()
        .filter_map(|(_, value)| value.is_finite().then_some(value.abs()))
        .fold(0.0_f64, f64::max)
        .max(1.0);
    let comparable = rows.iter().filter(|(_, value)| value.is_finite()).nth(1).is_some();
    let signed = rows.iter().any(|(_, value)| *value < 0.0);
    for (label, value) in rows.iter().filter(|(_, value)| value.is_finite()) {
        ui.horizontal_top(|ui| {
            let row_width = ui.available_width();
            let value_width = (row_width * 0.25).clamp(72.0, 124.0);
            let label_width =
                (row_width - value_width - ui.spacing().item_spacing.x).max(1.0);
            ui.add_sized(
                egui::vec2(label_width, 0.0),
                egui::Label::new(crate::theme::title(label, 13.0)).wrap(),
            );
            ui.add_sized(
                egui::vec2(value_width, 0.0),
                egui::Label::new(crate::theme::title(
                    format!("{} {unit}", number_label(*value)),
                    13.0,
                ))
                .truncate()
                .halign(egui::Align::Max),
            )
            .on_hover_text(format!("{value} {unit}"));
        });
        if !comparable {
            continue;
        }
        let (rect, response) = ui.allocate_exact_size(
            egui::vec2(ui.available_width().max(1.0), 9.0),
            egui::Sense::hover(),
        );
        ui.painter()
            .rect_filled(rect, 4.0, ui.visuals().faint_bg_color);
        let zero = if signed { rect.center().x } else { rect.left() };
        let scale = rect.width() * if signed { 0.5 } else { 1.0 };
        let end = zero + (*value / maximum) as f32 * scale;
        if *value != 0.0 {
            ui.painter().rect_filled(
                egui::Rect::from_min_max(
                    egui::pos2(zero.min(end), rect.top()),
                    egui::pos2(zero.max(end), rect.bottom()),
                ),
                4.0,
                if *value < 0.0 {
                    ui.visuals().warn_fg_color
                } else {
                    crate::theme::accent(ui)
                },
            );
        }
        if signed {
            ui.painter().line_segment(
                [
                    egui::pos2(zero, rect.top() - 2.0),
                    egui::pos2(zero, rect.bottom() + 2.0),
                ],
                egui::Stroke::new(1.0, ui.visuals().weak_text_color()),
            );
        }
        response.on_hover_text(format!("{label}: {value} {unit}"));
        ui.add_space(12.0);
    }
}

pub fn health(snapshot: &Value, locale: crate::settings::Locale) -> (&'static str, Vec<String>) {
    let current = snapshot
        .get("current")
        .or_else(|| snapshot.get("headless"))
        .unwrap_or(snapshot);
    let state = ["health", "status", "service_status", "state"]
        .iter()
        .find_map(|key| current.get(*key).and_then(Value::as_str))
        .unwrap_or("")
        .to_lowercase();
    let online = snapshot
        .get("hub_online")
        .or_else(|| current.get("hub_online"))
        .and_then(Value::as_bool);
    if online == Some(false)
        || matches!(
            state.as_str(),
            "down" | "offline" | "unavailable" | "crashed" | "stopped"
        )
    {
        return (
            translations::text(locale, "Offline"),
            vec![translations::text(locale, "Server reports unavailable").into()],
        );
    }
    if snapshot["snapshot_stale"].as_bool() == Some(true)
        || current["heartbeat_stale"].as_bool() == Some(true)
        || snapshot["snapshot_warming"].as_bool() == Some(true)
    {
        return (
            translations::text(locale, "Unverified"),
            vec![translations::text(
                locale,
                "Status is stale or warming; current health is unknown",
            )
            .into()],
        );
    }
    let mut notes = Vec::new();
    if let Some(deps) = snapshot["dependency_status"].as_object() {
        for (name, dependency) in deps {
            if dependency["degraded"].as_bool() == Some(true) {
                notes.push(format!(
                    "{name}: {}",
                    dependency["reason"].as_str().unwrap_or("degraded")
                ));
            }
        }
    }
    if snapshot["ollama_online"]
        .as_bool()
        .or_else(|| current["ollama_online"].as_bool())
        == Some(false)
    {
        notes.push(translations::text(locale, "Model runtime offline").into());
    }
    if !notes.is_empty() || matches!(state.as_str(), "degraded" | "error" | "attention") {
        return (translations::text(locale, "Attention"), notes);
    }
    if online == Some(true) || matches!(state.as_str(), "running" | "healthy" | "ok" | "online") {
        return (
            translations::text(locale, "Live"),
            vec![translations::text(
                locale,
                "Process liveness reported; this does not prove all subsystems healthy",
            )
            .into()],
        );
    }
    (
        translations::text(locale, "Unverified"),
        vec![translations::text(locale, "No current liveness evidence").into()],
    )
}

pub fn count(value: Option<&Value>) -> Option<u64> {
    value.and_then(Value::as_u64)
}

fn one_line(value: &Value, maximum: usize) -> Option<String> {
    let text = value.as_str()?;
    let text = text
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .take(maximum)
        .collect::<String>();
    let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
    (!text.is_empty()).then_some(text)
}

pub fn change_draft_text(snapshot: &Value, locale: crate::settings::Locale) -> Option<String> {
    let (label, advisory) = match snapshot["summary_kind"].as_str()? {
        "pr_draft" => (
            translations::text(locale, "Pull request draft"),
            "Advisory PR draft; review before use.",
        ),
        "release_draft" => (
            translations::text(locale, "Release notes draft"),
            "Advisory release draft; review before use.",
        ),
        _ => return None,
    };
    let draft = snapshot.get("draft_summary")?;
    if draft["advisory_only"].as_bool() != Some(true) {
        return None;
    }
    let title = one_line(&draft["title"], 200)?;
    let items = draft["items"].as_array()?;
    let mut text = format!("# {label}\n\n{title}\n");
    for item in items.iter().take(8) {
        let group = one_line(&item["group"], 120)?;
        let description = one_line(&item["description"], 500)?;
        text.push_str(&format!("\n- {group}: {description}"));
        if let Some(heading) = one_line(&item["suggested_heading"], 120) {
            text.push_str(&format!(
                "\n  {} {heading}",
                translations::text(locale, "Suggested commit:")
            ));
        }
    }
    if let Some(remaining) = draft["remaining_groups"].as_u64().filter(|n| *n > 0) {
        text.push_str(&format!(
            "\n\n{remaining} {}",
            translations::text(locale, "more groups are not shown on this page.")
        ));
    }
    if let Some(verification) = one_line(&draft["verification"], 240) {
        text.push_str(&format!(
            "\n\n{} {verification}",
            translations::text(locale, "Verification:")
        ));
    }
    text.push_str(&format!("\n\n{}", translations::text(locale, advisory)));
    Some(text)
}

fn command_lines(snapshot: &Value, locale: crate::settings::Locale) -> Vec<String> {
    let Some(commands) = snapshot.get("commands").and_then(Value::as_object) else {
        return vec![translations::text(locale, "Command broker details unavailable").into()];
    };
    let mut lines = vec![format!(
        "{}: {} · {}: {} · {}: {}",
        translations::text(locale, "Broker"),
        commands
            .get("enabled")
            .and_then(Value::as_bool)
            .map(|enabled| translations::text(locale, if enabled { "enabled" } else { "disabled" }))
            .unwrap_or(translations::text(locale, "unknown")),
        translations::text(locale, "executed"),
        commands
            .get("executed")
            .map(crate::records::display)
            .unwrap_or_else(|| translations::text(locale, "Unavailable").into()),
        translations::text(locale, "blocked"),
        commands
            .get("blocked")
            .map(crate::records::display)
            .unwrap_or_else(|| translations::text(locale, "Unavailable").into()),
    )];
    if let Some(active) = commands.get("active").and_then(Value::as_array) {
        lines.push(format!(
            "{}: {}",
            translations::text(locale, "Active executions"),
            active.len()
        ));
        for item in active.iter().take(24) {
            let id = item
                .get("execution_id")
                .and_then(Value::as_str)
                .unwrap_or(translations::text(locale, "Unknown ID"));
            let class = item
                .get("class")
                .and_then(Value::as_str)
                .unwrap_or(translations::text(locale, "Unknown class"));
            let age = item
                .get("age_ms")
                .map(crate::records::display)
                .unwrap_or_else(|| translations::text(locale, "Unknown age").into());
            lines.push(format!("{id} · {class} · {age} ms"));
        }
    } else {
        lines.push(format!(
            "{}: {}",
            translations::text(locale, "Active executions"),
            translations::text(locale, "Unavailable")
        ));
    }
    if let Some(blocked) = commands.get("blocked_by_reason").and_then(Value::as_object) {
        lines.extend(blocked.iter().take(12).map(|(reason, count)| {
            format!(
                "{} · {reason}: {count}",
                translations::text(locale, "Blocked")
            )
        }));
    }
    lines
}

#[cfg(test)]
fn workload_count(snapshot: &Value, total_key: &str, rows_key: &str) -> Option<(u64, bool)> {
    workload_count_with_alias(snapshot, total_key, None, rows_key)
}

fn workload_count_with_alias(
    snapshot: &Value,
    total_key: &str,
    alias_key: Option<&str>,
    rows_key: &str,
) -> Option<(u64, bool)> {
    let scheduler = snapshot.get("scheduler")?;
    if let Some(total) = count(scheduler.get(total_key)) {
        return Some((total, true));
    }
    if let Some(total) = alias_key.and_then(|key| count(scheduler.get(key))) {
        return Some((total, true));
    }
    scheduler
        .get(rows_key)
        .and_then(Value::as_array)
        .and_then(|rows| u64::try_from(rows.len()).ok())
        .map(|rows| (rows, false))
}

#[derive(Debug, PartialEq, Eq)]
enum MetricCount {
    Unavailable,
    Unknown,
    Value(u64),
}

fn active_count(snapshot: &Value, path: &str, states: &[&str]) -> MetricCount {
    let Some(counts) = snapshot.pointer(path).and_then(Value::as_object) else {
        return MetricCount::Unavailable;
    };
    if path
        .rsplit_once('/')
        .map(|(parent, key)| format!("{parent}/{key}_truncated"))
        .and_then(|path| snapshot.pointer(&path))
        .and_then(Value::as_bool)
        == Some(true)
    {
        return MetricCount::Unknown;
    }
    let mut total = 0_u64;
    for state in states {
        if let Some(count) = counts.get(*state) {
            let Some(count) = count.as_u64().and_then(|count| total.checked_add(count)) else {
                return MetricCount::Unknown;
            };
            total = count;
        }
    }
    MetricCount::Value(total)
}

fn metric_stale(snapshot: &Value, dependency: &str) -> bool {
    snapshot["snapshot_stale"].as_bool() == Some(true)
        || snapshot
            .get("dependency_status")
            .and_then(|status| status.get(dependency))
            .and_then(|status| status.get("stale"))
            .and_then(Value::as_bool)
            == Some(true)
}

fn aggregate_stale(snapshot: &Value) -> bool {
    snapshot["snapshot_stale"] == true
        || snapshot["summary_cache_stale"] == true
        || snapshot["observability"]["stale"] == true
        || snapshot["observability"]["summary_cache_stale"] == true
}

type TelemetryBreakdownField = (&'static str, &'static str);
type TelemetryBreakdownGroup = (
    &'static str,
    &'static str,
    &'static [TelemetryBreakdownField],
);

fn render_telemetry_breakdowns(
    ui: &mut egui::Ui,
    snapshot: &Value,
    locale: crate::settings::Locale,
) {
    let groups: [TelemetryBreakdownGroup; 3] = [
        (
            "HTTP tail latency",
            "/observability/http_tail_latency/by_action",
            &[
                ("Action", "action"),
                ("Calls", "events"),
                ("p50", "p50_duration_ms"),
                ("p95", "p95_duration_ms"),
                ("p99", "p99_duration_ms"),
                ("Failures", "failures"),
            ],
        ),
        (
            "Agent tail latency",
            "/observability/agent_slo",
            &[
                ("Agent", "agent"),
                ("Samples", "events"),
                ("p50", "p50_duration_ms"),
                ("p95", "p95_duration_ms"),
                ("p99", "p99_duration_ms"),
            ],
        ),
        (
            "Provider token usage",
            "/observability/provider_token_usage",
            &[
                ("Action", "action"),
                ("Task", "task_type"),
                ("Model", "model"),
                ("Caller route", "caller_route"),
                ("Input", "input_tokens"),
                ("Cache read", "cache_read_tokens"),
                ("Output", "output_tokens"),
            ],
        ),
    ];
    for (heading, path, fields) in groups {
        let detail = if heading == "Provider token usage" {
            "Selected metrics period · reported provider counts"
        } else {
            "Selected metrics period · latency in milliseconds"
        };
        section_card(ui, locale, heading, detail, |ui| {
            let Some(rows) = snapshot
                .pointer(path)
                .and_then(Value::as_array)
                .filter(|_| {
                    snapshot["observability"]["data_available"] == true
                        && snapshot["observability"]["enabled"] != false
                })
            else {
                ui.weak(translations::text(locale, "Telemetry unavailable"));
                return;
            };
            if aggregate_stale(snapshot) {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(locale, "Stale · last reported"),
                );
            }
            if rows.is_empty() {
                ui.weak(translations::text(locale, "No records in this period"));
            }
            for row in rows {
                let line = fields
                    .iter()
                    .map(|(label, field)| {
                        let value = if heading == "Provider token usage"
                            && *field == "action"
                            && row[*field].as_str() == Some("<path>")
                        {
                            translations::text(locale, "Action redacted").to_owned()
                        } else if heading == "Provider token usage" && *field == "caller_route" {
                            row["caller_route"]
                                .as_str()
                                .filter(|route| !route.is_empty())
                                .map(str::to_owned)
                                .unwrap_or_else(|| {
                                    let key = match row["caller_route_status"]
                                        .as_str()
                                        .unwrap_or("unavailable")
                                    {
                                        "redacted" => "Caller route redacted",
                                        "ambiguous" => "Caller route ambiguous",
                                        _ => "Caller route unavailable",
                                    };
                                    translations::text(locale, key).to_owned()
                                })
                        } else {
                            crate::records::display(&row[*field])
                        };
                        format!("{}: {}", translations::text(locale, label), value)
                    })
                    .collect::<Vec<_>>()
                    .join(" · ");
                ui.add(egui::Label::new(line).wrap());
            }
        });
    }
}

fn recent_pattern_label(signal: &str) -> &'static str {
    match signal {
        "inference_failure_rate" => "Inference failure rate",
        "queue_wait" => "Average queue wait",
        "low_cache_hit_rate" => "Low cache hit rate",
        "frequent_model_fallbacks" => "Model fallback count",
        // The legacy event key mentions Ollama; the aggregate counts measured
        // retries across inference providers, not only Ollama.
        "frequent_ollama_retries" => "Inference retry count",
        "telemetry_queue_drops" => "Dropped telemetry records (writer status)",
        _ => "Other reported pattern",
    }
}

fn recent_pattern_value(
    signal: &str,
    ratio: Option<f64>,
    milliseconds: Option<f64>,
    count: Option<u64>,
) -> Option<String> {
    match signal {
        "inference_failure_rate" | "low_cache_hit_rate" => ratio
            .filter(|value| value.is_finite() && (0.0..=1.0).contains(value))
            .map(|value| format!("{:.1}%", value * 100.0)),
        "queue_wait" => milliseconds
            .filter(|value| value.is_finite() && *value >= 0.0)
            .map(|value| format!("{value:.0} ms")),
        "frequent_model_fallbacks" | "frequent_ollama_retries" | "telemetry_queue_drops" =>
            count.map(|value| value.to_string()),
        _ => None,
    }
}

fn recent_patterns_source(snapshot: &Value) -> Option<&Value> {
    let source = &snapshot["dependency_status"]["telemetry.summary"];
    if snapshot["outcome_unknown"] == true || snapshot["snapshot_warming"] == true
        || source["degraded"] == true
        || (snapshot["success"] == false && source["degraded"] != false)
    {
        return None;
    }
    snapshot.get("observability").filter(|source| source.is_object()
        && source["success"] != false && source["degraded"] != true)
}

// Both Home scopes and Performance & health reuse this compact, read-only
// projection of the existing snapshot. Never infer a clean bill of health
// from missing or stale telemetry.
pub(crate) fn render_recent_patterns(
    ui: &mut egui::Ui,
    snapshot: &Value,
    locale: crate::settings::Locale,
    last_reported: bool,
) {
    let t = |label| translations::text(locale, label);
    crate::theme::card(ui).inner_margin(12).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        crate::theme::section_heading(ui, t("Recent patterns"), t("Hub-wide telemetry · retained samples in selected period"));
        let observability = recent_patterns_source(snapshot);
        let Some(patterns) = observability.filter(|source| source["data_available"] == true
            && source["enabled"] != false).and_then(|source| source["hotspots"].as_array()) else {
            ui.weak(t(if observability.is_some_and(|source| source["enabled"] == false) {
                "Telemetry disabled"
            } else { "Patterns unavailable" }));
            return;
        };
        let stale = last_reported || snapshot["snapshot_cached"] == true || aggregate_stale(snapshot) || metric_stale(snapshot, "telemetry.summary")
            || snapshot["hub_online"] == false;
        if stale {
            ui.colored_label(ui.visuals().warn_fg_color, t("Patterns are stale; refresh before acting"));
        }
        if patterns.is_empty() {
            ui.weak(t(if stale { "No patterns in last report" }
                else { "No patterns reported in available telemetry" }));
            return;
        }
        let columns = if ui.available_width() >= 840.0 { 3 }
            else if ui.available_width() >= 450.0 { 2 } else { 1 };
        for row in patterns.chunks(columns) {
            ui.columns(row.len(), |cells| {
                for (cell, pattern) in cells.iter_mut().zip(row) {
                    let signal = pattern["signal"].as_str().unwrap_or("");
                    let label = recent_pattern_label(signal);
                    let metric = recent_pattern_value(signal, numeric(&pattern["value"]),
                        numeric(&pattern["value_ms"]), pattern["count"].as_u64());
                    cell.spacing_mut().item_spacing.y = 2.0;
                    let label_response = cell.add(egui::Label::new(egui::RichText::new(t(label)).size(12.0)
                        .color(crate::theme::muted(cell))).wrap());
                    if label == "Other reported pattern" && !signal.is_empty() {
                        let _ = label_response.on_hover_text(signal);
                    }
                    let color = if stale || metric.is_none() { crate::theme::muted(cell) }
                        else { cell.visuals().warn_fg_color };
                    cell.add(egui::Label::new(egui::RichText::new(metric.as_deref().unwrap_or(t("Unknown")))
                        .size(17.0).strong().color(color)).wrap());
                }
            });
        }
    });
    ui.add_space(8.0);
}

fn telemetry_line(snapshot: &Value, locale: crate::settings::Locale) -> String {
    let Some(obs) = snapshot.get("observability") else {
        return translations::text(locale, "Telemetry unavailable").into();
    };
    if obs["enabled"].as_bool() == Some(false) {
        return translations::text(locale, "Telemetry disabled").into();
    }
    if aggregate_stale(snapshot) {
        return translations::text(locale, "Telemetry stale").into();
    }
    if obs["mode"].as_str() == Some("minimal") {
        let requests = obs["requests_total"]
            .as_u64()
            .map(|value| value.to_string())
            .unwrap_or_else(|| translations::text(locale, "Unknown").into());
        let errors = obs["errors_total"]
            .as_u64()
            .map(|value| value.to_string())
            .unwrap_or_else(|| translations::text(locale, "Unknown").into());
        return format!(
            "{}: {requests} {} · {errors} {}",
            translations::text(locale, "Process totals"),
            translations::text(locale, "requests"),
            translations::text(locale, "errors")
        );
    }
    if obs["data_available"].as_bool() != Some(true) {
        return translations::text(locale, "Telemetry unavailable").into();
    }
    let failures = obs["failures"]
        .as_u64()
        .map(|value| value.to_string())
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    let failure_rate = obs["failure_rate"]
        .as_f64()
        .filter(|value| value.is_finite() && (0.0..=1.0).contains(value))
        .map(|value| format!("{:.1}%", value * 100.0))
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    let p95 = obs["p95_duration_ms"]
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
        .map(|value| format!("{value:.1} ms"))
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    let queue = obs["avg_queue_wait_ms"]
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
        .map(|value| format!("{value:.1} ms"))
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    let scope = obs["scope"].as_str().unwrap_or("unknown");
    format!(
        "{}: {failures} · {}: {failure_rate} · p95: {p95} · {}: {queue} · {scope} {}",
        translations::text(locale, "Failures"),
        translations::text(locale, "failure rate"),
        translations::text(locale, "avg queue wait"),
        translations::text(locale, "scope")
    )
}

fn detected_capacity(value: &Value, locale: crate::settings::Locale) -> String {
    if value
        .as_f64()
        .is_some_and(|capacity| capacity.is_finite() && capacity > 0.0)
    {
        crate::records::display(value)
    } else {
        translations::text(locale, "Unknown").into()
    }
}

fn reported_percent(value: Option<&Value>, locale: crate::settings::Locale) -> String {
    match value {
        None | Some(Value::Null) => translations::text(locale, "Unavailable").into(),
        Some(value) => value
            .as_f64()
            .filter(|percent| percent.is_finite() && (0.0..=100.0).contains(percent))
            .map(|percent| format!("{percent:.1}%"))
            .unwrap_or_else(|| translations::text(locale, "Unknown").into()),
    }
}

/// The system telemetry producer reports these engine counters independently
/// from the GPU sample and from device/runtime inventory.
fn has_reported_engine_percent(value: &Value) -> bool {
    value.as_f64()
        .is_some_and(|percent| percent.is_finite() && (0.0..=100.0).contains(&percent))
}

fn accelerator_engine_line(
    snapshot: &Value,
    key: &str,
    label: &'static str,
    locale: crate::settings::Locale,
) -> Option<String> {
    let value = snapshot.get(key)?;
    let measurement = if snapshot["snapshot_stale"] == true && has_reported_engine_percent(value) {
        translations::text(locale, "Stale").into()
    } else {
        reported_percent(Some(value), locale)
    };
    Some(format!("{}: {measurement}", translations::text(locale, label)))
}

fn empty_npu_inventory_label(snapshot: &Value, locale: crate::settings::Locale) -> &'static str {
    match snapshot["npu_available"].as_bool() {
        Some(true) if has_reported_engine_percent(&snapshot["npu_utilization_pct"]) =>
            translations::text(locale, "NPU engine sample reported; device inventory unavailable"),
        Some(true) => translations::text(locale, "NPU inventory: Unknown"),
        _ => translations::text(locale, "NPU inventory: None detected"),
    }
}

fn gpu_utilization(gpu: &Value, locale: crate::settings::Locale) -> String {
    if gpu["telemetry_stale"].as_bool() == Some(true) {
        translations::text(locale, "Stale").into()
    } else if gpu["live_metrics"].as_bool() == Some(false) {
        translations::text(locale, "Unavailable").into()
    } else {
        reported_percent(gpu.get("gpu_utilization_pct"), locale)
    }
}

fn gpu_inventory_fields(gpu: &Value, locale: crate::settings::Locale) -> (String, String, String) {
    let name = gpu
        .get("name")
        .or_else(|| gpu.get("gpu_name"))
        .unwrap_or(&Value::Null);
    let shared =
        gpu["integrated"].as_bool() == Some(true) || gpu["shared_memory"].as_bool() == Some(true);
    let memory = if shared {
        gpu.get("unified_memory_mb")
            .filter(|value| value.as_f64().is_some_and(|number| number > 0.0))
            .or_else(|| gpu.get("vram_total_mb"))
    } else {
        gpu.get("vram_mb")
            .filter(|value| !value.is_null())
            .or_else(|| gpu.get("vram_total_mb"))
    };
    let memory_label = if shared {
        translations::text(locale, "shared/unified memory")
    } else {
        translations::text(locale, "dedicated VRAM")
    };
    let capacity = memory
        .map(|value| detected_capacity(value, locale))
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    (crate::records::display(name), capacity, memory_label.to_owned())
}

fn gpu_inventory_line(gpu: &Value, locale: crate::settings::Locale) -> String {
    let (name, capacity, memory_label) = gpu_inventory_fields(gpu, locale);
    format!(
        "{}: {name} · {capacity} MB {memory_label} · {} {}",
        translations::text(locale, "GPU"),
        translations::text(locale, "utilization"),
        gpu_utilization(gpu, locale),
    )
}

fn gpu_inventory_row(ui: &mut egui::Ui, gpu: &Value, locale: crate::settings::Locale) {
    let (name, capacity, memory_label) = gpu_inventory_fields(gpu, locale);
    let load = gpu_utilization(gpu, locale);
    let name_cell = |ui: &mut egui::Ui| {
        ui.small(translations::text(locale, "GPU"));
        ui.add(egui::Label::new(egui::RichText::new(name).strong()).wrap());
    };
    let memory_cell = |ui: &mut egui::Ui| {
        ui.small(memory_label);
        if capacity == translations::text(locale, "Unknown") {
            ui.weak(capacity);
        } else {
            ui.strong(format!("{capacity} MB"));
        }
    };
    let load_cell = |ui: &mut egui::Ui| {
        ui.small(translations::text(locale, "utilization"));
        if gpu["telemetry_stale"] == true {
            ui.colored_label(ui.visuals().warn_fg_color, load);
        } else if let Some(percent) = gpu["gpu_utilization_pct"].as_f64()
            .filter(|p| gpu["live_metrics"] != false && (0.0..=100.0).contains(p))
        {
            ui.strong(load);
            crate::theme::meter(ui, percent as f32 / 100.0, None, ui.available_width(), crate::theme::accent(ui));
        } else {
            ui.weak(load);
        }
    };
    if ui.available_width() >= 525.0 {
        ui.columns(3, |cells| {
            name_cell(&mut cells[0]);
            memory_cell(&mut cells[1]);
            load_cell(&mut cells[2]);
        });
    } else {
        name_cell(ui);
        ui.columns(2, |cells| {
            memory_cell(&mut cells[0]);
            load_cell(&mut cells[1]);
        });
    }
    ui.add_space(6.0);
}

/// Windows WMI AdapterRAM reports a capacity, not dedicated usage.  The
/// provider emits `reported_adapter_memory_mb` even when its value is zero.
/// Match the backend balancer's inventory-only sentinel; unknown live_metrics
/// is allowed for older/native CUDA samples that carry actual measurements.
pub(super) fn dedicated_memory_sample_allowed(
    integrated: bool, shared: bool, inventory_sentinel: bool, live_metrics: Option<bool>,
) -> bool {
    !integrated && !shared && !inventory_sentinel && live_metrics != Some(false)
}

fn accelerator_memory_line(snapshot: &Value, locale: crate::settings::Locale) -> String {
    let memory = &snapshot["vram_balancer"];
    if !memory.is_object() {
        let gpu = &snapshot["gpu"];
        if !gpu.is_object() {
            return translations::text(locale, "Accelerator memory telemetry: Unknown").into();
        }
        if gpu["telemetry_stale"].as_bool() == Some(true) {
            return translations::text(locale, "Accelerator memory telemetry: Stale").into();
        }
        if gpu["available"].as_bool() == Some(false) {
            return translations::text(locale, "Accelerator memory telemetry: Unavailable").into();
        }
        if gpu["available"].as_bool() != Some(true) {
            return translations::text(locale, "Accelerator memory telemetry: Unavailable").into();
        }
        let integrated = gpu["integrated"].as_bool() == Some(true);
        let shared_memory = gpu["shared_memory"].as_bool() == Some(true);
        let shared = integrated || shared_memory;
        let shared_measured = shared
            && gpu["unified_memory_mb"].as_f64().is_some_and(|total| total.is_finite() && total > 0.0)
            && ["unified_memory_used_mb", "shared_memory_used_mb", "unified_memory_used_pct", "shared_memory_used_pct"]
                .iter().any(|key| gpu[*key].as_f64().is_some_and(|n| n.is_finite() && n >= 0.0));
        let dedicated_measured = dedicated_memory_sample_allowed(
            integrated, shared_memory, gpu.get("reported_adapter_memory_mb").is_some(), gpu["live_metrics"].as_bool(),
        ) && (gpu["live_metrics"].as_bool() == Some(true) || gpu["vram_used_mb"].as_f64().is_some());
        if !shared_measured && !dedicated_measured {
            return translations::text(
                locale,
                "GPU telemetry: inventory only; live memory use unavailable",
            ).into();
        }
        let (label, used, total, utilization) = if shared {
            (
                translations::text(locale, "Shared or unified memory"),
                gpu.get("unified_memory_used_mb")
                    .or_else(|| gpu.get("shared_memory_used_mb")),
                gpu.get("unified_memory_mb"),
                gpu.get("unified_memory_used_pct")
                    .or_else(|| gpu.get("shared_memory_used_pct")),
            )
        } else {
            (
                translations::text(locale, "Dedicated VRAM"),
                gpu.get("vram_used_mb"),
                gpu.get("vram_total_mb"),
                gpu.get("vram_used_pct"),
            )
        };
        return format!(
            "{label}: {} / {} MB {} · {} {}",
            used.map(crate::records::display)
                .unwrap_or_else(|| translations::text(locale, "Unavailable").into()),
            total
                .map(|value| detected_capacity(value, locale))
                .unwrap_or_else(|| translations::text(locale, "Unknown").into()),
            translations::text(locale, "used"),
            translations::text(locale, "utilization"),
            reported_percent(utilization, locale),
        );
    }
    if memory["telemetry_stale"].as_bool() == Some(true) {
        return translations::text(locale, "Accelerator memory telemetry: Stale").into();
    }
    if memory["available"].as_bool() != Some(true) {
        return if memory["available"].as_bool() == Some(false) {
            translations::text(locale, "Accelerator memory telemetry: Unavailable").into()
        } else {
            translations::text(locale, "Accelerator memory telemetry: Unknown").into()
        };
    }
    let (label, used, utilization) = match memory["policy_measurement_basis"].as_str() {
        Some("dedicated_observed") => (
            translations::text(locale, "Dedicated VRAM"),
            &memory["vram_used_mb"],
            &memory["vram_used_pct"],
        ),
        Some("shared_unified_observed") => (
            translations::text(locale, "Shared or unified memory"),
            memory
                .get("unified_memory_used_mb")
                .or_else(|| memory.get("shared_memory_used_mb"))
                .unwrap_or(&Value::Null),
            memory
                .get("unified_memory_used_pct")
                .or_else(|| memory.get("shared_memory_used_pct"))
                .unwrap_or(&Value::Null),
        ),
        _ => {
            return translations::text(
                locale,
                "Accelerator memory telemetry: Unknown measurement basis",
            )
            .into();
        }
    };
    let utilization = utilization
        .as_f64()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value))
        .map(|value| format!("{value:.1}%"))
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    let pressure = memory["policy_pressure_pct"]
        .as_f64()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value))
        .map(|value| {
            format!(
                "{value:.1}% ({})",
                if memory["policy_pressure_is_derived"].as_bool() == Some(true) {
                    translations::text(locale, "derived")
                } else {
                    translations::text(locale, "measured")
                }
            )
        })
        .unwrap_or_else(|| translations::text(locale, "Unknown").into());
    format!(
        "{label}: {} / {} MB {} · {} {utilization} · {} {pressure}",
        crate::records::display(used),
        crate::records::display(&memory["vram_total_mb"]),
        translations::text(locale, "used"),
        translations::text(locale, "utilization"),
        translations::text(locale, "policy pressure"),
    )
}

fn hardware_lines(snapshot: &Value, locale: crate::settings::Locale) -> Vec<String> {
    let hardware = snapshot.get("hardware").unwrap_or(snapshot);
    let cpu = &hardware["cpu"];
    let ram = &hardware["ram"];
    let ram_used = detected_capacity(&ram["used_gb"], locale);
    let ram_percent = reported_percent(ram.get("used_pct"), locale);
    let ram_usage = if ram["total_gb"].is_null() {
        translations::text(locale, "Unknown").into()
    } else {
        match (ram_used.as_str(), ram_percent.as_str()) {
            (used, percent)
                if used != translations::text(locale, "Unknown")
                    && percent != translations::text(locale, "Unavailable") =>
            {
                format!("{used} GB ({percent})")
            }
            (used, _) if used != translations::text(locale, "Unknown") => format!(
                "{used} GB; {} {}",
                translations::text(locale, "utilization"),
                translations::text(locale, "unavailable")
            ),
            (_, percent) if percent != translations::text(locale, "Unavailable") => {
                format!("{} {percent}", translations::text(locale, "utilization"))
            }
            _ => translations::text(locale, "Unavailable").into(),
        }
    };
    let mut lines = vec![
        format!(
            "{}: {} · {} {} · {} {}",
            translations::text(locale, "CPU"),
            crate::records::display(&cpu["name"]),
            crate::records::display(&cpu["logical_cores"]),
            translations::text(locale, "logical cores"),
            translations::text(locale, "utilization"),
            reported_percent(snapshot.get("cpu_utilization_pct"), locale),
        ),
        format!(
            "{}: {} GB {} · {} GB {} · {} {ram_usage}",
            translations::text(locale, "RAM"),
            detected_capacity(&ram["total_gb"], locale),
            translations::text(locale, "total"),
            detected_capacity(&ram["available_gb"], locale),
            translations::text(locale, "available at detection"),
            translations::text(locale, "estimated use"),
        ),
    ];
    if let Some(gpus) = hardware.get("gpus").and_then(Value::as_array) {
        if gpus.is_empty() {
            lines.push(translations::text(locale, "GPU inventory: None detected").into());
        }
        for gpu in gpus.iter().take(8) {
            lines.push(gpu_inventory_line(gpu, locale));
        }
        if gpus.len() > 8 {
            lines.push(format!(
                "{} {}",
                gpus.len() - 8,
                translations::text(locale, "more GPUs omitted")
            ));
        }
        if snapshot["gpu"].is_object() {
            lines.push(format!(
                "{}: {} · {} {}",
                translations::text(locale, "Current GPU sample"),
                crate::records::display(&snapshot["gpu"]["gpu_name"]),
                translations::text(locale, "utilization"),
                gpu_utilization(&snapshot["gpu"], locale),
            ));
        }
    } else if snapshot["gpu"].is_object() {
        lines.push(gpu_inventory_line(&snapshot["gpu"], locale));
    } else {
        lines.push(translations::text(locale, "GPU inventory: Unknown").into());
    }
    if let Some(npus) = hardware.get("npus").and_then(Value::as_array) {
        if npus.is_empty() {
            lines.push(empty_npu_inventory_label(snapshot, locale).into());
        }
        for npu in npus.iter().take(8) {
            let runtime = match npu["runtime_available"].as_bool() {
                Some(true) => translations::text(locale, "runtime available"),
                Some(false) => translations::text(locale, "runtime unavailable"),
                None => translations::text(locale, "runtime unknown"),
            };
            lines.push(format!(
                "{}: {} · {runtime}",
                translations::text(locale, "NPU"),
                crate::records::display(&npu["name"]),
            ));
        }
        if npus.len() > 8 {
            lines.push(format!(
                "{} {}",
                npus.len() - 8,
                translations::text(locale, "more NPUs omitted")
            ));
        }
    } else {
        lines.push(translations::text(locale, "NPU inventory: Unknown").into());
    }
    if let Some(line) = accelerator_engine_line(snapshot, "npu_utilization_pct", "NPU utilization", locale) {
        lines.push(line);
    }
    if let Some(line) = accelerator_engine_line(
        snapshot, "igpu_utilization_pct", "Integrated GPU utilization", locale,
    ) {
        lines.push(line);
    }
    lines.push(accelerator_memory_line(snapshot, locale));
    lines
}

fn render_hardware(ui: &mut egui::Ui, snapshot: &Value, locale: crate::settings::Locale) {
    let hardware = snapshot.get("hardware").unwrap_or(snapshot);
    let cpu = &hardware["cpu"];
    let ram = &hardware["ram"];
    let gpu = &snapshot["gpu"];
    let gpus = hardware["gpus"].as_array();
    let npus = hardware["npus"].as_array();
    let gpu_current = gpu["telemetry_stale"] != true && gpu["live_metrics"] != false;
    let current = snapshot["snapshot_stale"] != true;
    section_card(
        ui,
        locale,
        "Hardware at a glance",
        "Detected capacity, with live usage when the host reports it.",
        |ui| {
            if !cpu.is_object()
                && !ram.is_object()
                && gpus.is_none()
                && npus.is_none()
                && !gpu.is_object()
            {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "Hardware has not been reported"),
                    translations::text(
                        locale,
                        "Refresh Hardware to read the host inventory and available measurements.",
                    ),
                );
                return;
            }
            let cpu_capacity = count(cpu.get("logical_cores"))
                .map(|cores| format!("{cores} {}", translations::text(locale, "cores")))
                .unwrap_or_else(|| translations::text(locale, "Unknown").into());
            let ram_capacity = detected_capacity(&ram["total_gb"], locale);
            let ram_capacity = if ram_capacity == translations::text(locale, "Unknown") {
                ram_capacity
            } else {
                format!("{ram_capacity} GB")
            };
            let gpu_capacity = match gpus {
                Some(devices) if devices.is_empty() => {
                    translations::text(locale, "None detected").into()
                }
                Some(devices) => format!(
                    "{} {}",
                    devices.len(),
                    translations::text(locale, "detected")
                ),
                None => translations::text(locale, "Unknown inventory").into(),
            };
            let readings = [
                (
                    "Processor",
                    cpu_capacity,
                    crate::records::display(&cpu["name"]),
                    translations::text(locale, "Live utilization"),
                    if current {
                        reported_percent(snapshot.get("cpu_utilization_pct"), locale)
                    } else {
                        translations::text(locale, "Stale").into()
                    },
                    current
                        .then(|| percentage(&snapshot["cpu_utilization_pct"]))
                        .flatten(),
                ),
                (
                    translations::text(locale, "Memory"),
                    ram_capacity,
                    format!(
                        "{} GB {}",
                        detected_capacity(&ram["available_gb"], locale),
                        translations::text(locale, "available at detection")
                    ),
                    translations::text(locale, "Use at detection"),
                    reported_percent(ram.get("used_pct"), locale),
                    percentage(&ram["used_pct"]),
                ),
                (
                    translations::text(locale, "Graphics"),
                    gpu_capacity,
                    translations::text(locale, "Detected GPU inventory").into(),
                    translations::text(locale, "Live utilization"),
                    if current {
                        gpu_utilization(gpu, locale)
                    } else {
                        translations::text(locale, "Stale").into()
                    },
                    (current && gpu_current)
                        .then(|| percentage(&gpu["gpu_utilization_pct"]))
                        .flatten(),
                ),
            ];
            let columns_count = if ui.available_width() < 610.0 { 1 } else { 3 };
            let original_gap = ui.spacing().item_spacing.x;
            ui.spacing_mut().item_spacing.x = 24.0;
            ui.columns(columns_count, |columns| {
                for (index, (label, capacity, detail, measurement, value, percent)) in
                    readings.iter().enumerate()
                {
                    let ui = &mut columns[index % columns_count];
                    ui.vertical(|ui| {
                        ui.spacing_mut().item_spacing = egui::vec2(original_gap, 5.0);
                        crate::theme::section(ui, translations::text(locale, label));
                        let unknown = capacity.starts_with(translations::text(locale, "Unknown"))
                            || capacity == translations::text(locale, "None detected");
                        ui.add(
                            egui::Label::new(crate::theme::title(
                                capacity,
                                if unknown { 20.0 } else { 28.0 },
                            ))
                            .wrap(),
                        );
                    // Reserve two lines for a processor name so adjacent meters line up.
                    ui.allocate_ui(egui::vec2(ui.available_width(), 32.0), |ui| {
                        ui.set_min_height(32.0);
                        ui.add(egui::Label::new(
                            egui::RichText::new(detail).size(12.0).color(crate::theme::muted(ui)),
                        ).wrap().halign(egui::Align::Min));
                    });
                        ui.add_space(10.0);
                        ui.horizontal_wrapped(|ui| {
                            ui.label(
                                egui::RichText::new(*measurement)
                                    .size(12.0)
                                    .color(crate::theme::muted(ui)),
                            );
                            ui.label(crate::theme::title(value, 13.0).color(
                                if percent.is_some() {
                                    crate::theme::accent(ui)
                                } else {
                                    crate::theme::muted(ui)
                                },
                            ));
                        });
                        if let Some(percent) = percent {
                        crate::theme::meter(ui, *percent, None, ui.available_width(), crate::theme::section_color(ui, [1, 3, 4][index]));
                        }
                        ui.add_space(12.0);
                    });
                }
            });
            ui.spacing_mut().item_spacing.x = original_gap;
            if gpus.is_some_and(|devices| !devices.is_empty())
                || npus.is_some_and(|devices| !devices.is_empty())
            {
                ui.add_space(4.0);
                crate::theme::section(ui, translations::text(locale, "Detected accelerators"));
                if let Some(devices) = gpus {
                    for gpu in devices.iter().take(8) {
                        gpu_inventory_row(ui, gpu, locale);
                    }
                    if devices.len() > 8 {
                        ui.small(format!(
                            "{} {}",
                            devices.len() - 8,
                            translations::text(locale, "additional GPUs in technical data")
                        ));
                    }
                }
                if let Some(devices) = npus {
                    for npu in devices.iter().take(8) {
                        let runtime = match npu["runtime_available"].as_bool() {
                            Some(true) => translations::text(locale, "runtime available"),
                            Some(false) => translations::text(locale, "runtime unavailable"),
                            None => translations::text(locale, "runtime unknown"),
                        };
                        ui.add(
                            egui::Label::new(format!(
                                "{}: {} · {runtime}",
                                translations::text(locale, "NPU"),
                                crate::records::display(&npu["name"])
                            ))
                            .wrap(),
                        );
                    }
                    if devices.len() > 8 {
                        ui.small(format!(
                            "{} {}",
                            devices.len() - 8,
                            translations::text(locale, "additional NPUs in technical data")
                        ));
                    }
                }
            }
            if npus.is_some_and(Vec::is_empty) {
                match snapshot["npu_available"].as_bool() {
                    Some(true) => {
                        ui.small(empty_npu_inventory_label(snapshot, locale));
                    }
                    Some(false) => {
                        ui.small(translations::text(locale, "No NPU detected."));
                    }
                    None if !gpus.is_some_and(|devices| !devices.is_empty()) => {
                        ui.small(translations::text(locale, "No NPU detected."));
                    }
                    None => (),
                };
            }
            for (available_key, metric_key, label) in [
                ("npu_available", "npu_utilization_pct", "NPU utilization"),
                ("igpu_available", "igpu_utilization_pct", "Integrated GPU utilization"),
            ] {
                if snapshot[available_key] == true {
                    if let Some(line) = accelerator_engine_line(snapshot, metric_key, label, locale) {
                        ui.small(line);
                    }
                }
            }
            ui.add_space(6.0);
            egui::CollapsingHeader::new(translations::text(locale, "Reported hardware details"))
                .id_salt("hardware_reported_details")
                .show(ui, |ui| {
                    ui.small(translations::text(locale, "Capacity is detected inventory. Utilization is only live when a current measurement is reported."));
                    for line in hardware_lines(snapshot, locale) {
                        ui.add(egui::Label::new(line).wrap());
                    }
                });
        },
    );
}

pub fn project_progress(project: &Value) -> Option<f32> {
    project["overall_progress_pct"]
        .as_f64()
        .filter(|x| x.is_finite())
        .map(|x| x.clamp(0.0, 100.0) as f32 / 100.0)
}

fn realtime_watch_value(value: &Value, locale: crate::settings::Locale) -> String {
    match value {
        Value::Null => "—".into(),
        Value::Bool(value) => {
            translations::text(locale, if *value { "Yes" } else { "No" }).into()
        }
        _ => crate::records::display(value),
    }
}

fn localized_project_state(value: &Value, locale: crate::settings::Locale) -> String {
    let translated = value.as_str().and_then(|value| match value {
        "queued" => Some("Queued"),
        "running" => Some("Running"),
        "waiting" => Some("Waiting"),
        "ready" => Some("Ready"),
        "paused" => Some("Paused"),
        "error" => Some("Error"),
        "degraded" => Some("Degraded"),
        "unavailable" => Some("Unavailable"),
        "unknown" => Some("Unknown"),
        "missing" => Some("Missing"),
        "inventory" => Some("Inventory"),
        "indexing" => Some("Indexing"),
        "complete" | "completed" => Some("Completed"),
        "cancelled" => Some("Cancelled"),
        "stopped" => Some("Stopped"),
        _ => None,
    });
    translated.map_or_else(
        || crate::records::display(value),
        |label| translations::text(locale, label).to_owned(),
    )
}

pub fn resident_inventory(snapshot: &Value) -> &'static str {
    if snapshot["snapshot_stale"].as_bool() == Some(true)
        || snapshot["loaded_model_inventory_stale"].as_bool() == Some(true)
    {
        return "Stale";
    }
    let partial = snapshot["success"] == true
        && snapshot["loaded_model_inventory_partial"] == true
        && snapshot["loaded_models_available"] == false;
    if !partial
        && (snapshot["loaded_models_available"] == false
            || snapshot["model_inventory_available"] == false)
    {
        return "Unknown";
    }
    let details = snapshot.get("loaded_model_details");
    let names = snapshot.get("loaded_models");
    if details.is_some_and(|v| !v.is_array()) || names.is_some_and(|v| !v.is_array()) {
        return "Unknown";
    }
    let details = details.and_then(Value::as_array);
    let names = names.and_then(Value::as_array);
    if details.is_some_and(|a| {
        a.iter()
            .any(|x| x["name"].as_str().is_none_or(str::is_empty))
    }) || names.is_some_and(|a| a.iter().any(|x| x.as_str().is_none_or(str::is_empty)))
    {
        return "Unknown";
    }
    if partial {
        return if details.is_some() {
            "Partial"
        } else {
            "Unknown"
        };
    }
    if details.is_some_and(|a| !a.is_empty()) || names.is_some_and(|a| !a.is_empty()) {
        "Loaded"
    } else if details.is_some() || names.is_some() {
        "None loaded"
    } else {
        "Unknown"
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct LiveTelemetrySample {
    pub scope: String,
    pub observed_at_s: u64,
    pub requests: Option<u64>,
    pub p95_ms: Option<f64>,
    pub queue_ms: Option<f64>,
}

pub fn observe_live_telemetry(samples: &mut Vec<LiveTelemetrySample>, snapshot: &Value) {
    let Some(observability) = snapshot.get("observability") else {
        samples.clear();
        return;
    };
    if observability["data_available"] != true || aggregate_stale(snapshot) {
        samples.clear();
        return;
    }
    let Some(scope) = observability["scope"]
        .as_str()
        .filter(|scope| !scope.is_empty())
    else {
        samples.clear();
        return;
    };
    let nonnegative = |value: &Value| {
        value
            .as_f64()
            .filter(|value| value.is_finite() && *value >= 0.0)
    };
    let requests = observability
        .pointer("/cohorts/agent_http/events")
        .and_then(Value::as_u64);
    let sample = LiveTelemetrySample {
        scope: scope.to_owned(),
        observed_at_s: std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .ok()
            .map(|duration| duration.as_secs())
            .unwrap_or_default(),
        requests,
        p95_ms: requests
            .filter(|count| *count > 0)
            .and_then(|_| nonnegative(&observability["cohorts"]["agent_http"]["p95_duration_ms"])),
        queue_ms: nonnegative(&observability["avg_measured_queue_wait_ms"]),
    };
    if samples
        .last()
        .is_some_and(|last| last.scope != sample.scope)
    {
        samples.clear();
    }
    if sample.requests.is_none() && sample.p95_ms.is_none() && sample.queue_ms.is_none() {
        return;
    }
    samples.push(sample);
    if samples.len() > 30 {
        samples.remove(0);
    }
}

fn measured_series(values: &[Option<f64>]) -> Vec<Option<f64>> {
    values
        .iter()
        .map(|value| value.filter(|value| value.is_finite() && *value >= 0.0))
        .collect()
}

fn chart_axes(ui: &egui::Ui, rect: egui::Rect, maximum: f64, unit: &str) -> egui::Rect {
    let plot = egui::Rect::from_min_max(
        rect.min + egui::vec2(if unit.is_empty() { 42.0 } else { 58.0 }, 9.0),
        rect.max - egui::vec2(10.0, 24.0),
    );
    for fraction in [0.0, 0.5, 1.0] {
        let y = plot.bottom() - fraction * plot.height();
        ui.painter().line_segment(
            [egui::pos2(plot.left(), y), egui::pos2(plot.right(), y)],
            egui::Stroke::new(1.0, ui.visuals().window_stroke.color),
        );
        let label = if unit.is_empty() {
            number_label(maximum * f64::from(fraction))
        } else {
            format!("{} {unit}", number_label(maximum * f64::from(fraction)))
        };
        ui.painter().text(
            egui::pos2(plot.left() - 7.0, y),
            egui::Align2::RIGHT_CENTER,
            label,
            egui::FontId::proportional(10.0),
            crate::theme::muted(ui),
        );
    }
    plot
}

fn render_live_series(
    ui: &mut egui::Ui,
    label: &'static str,
    values: &[Option<f64>],
    color: egui::Color32,
    locale: crate::settings::Locale,
) {
    let values = measured_series(values);
    let measured: Vec<_> = values.iter().flatten().copied().collect();
    let label = translations::text(locale, label);
    ui.add(egui::Label::new(crate::theme::title(label, 13.0)).wrap());
    if measured.is_empty() {
        ui.label(
            egui::RichText::new(format!(
                "{label}: {}",
                translations::text(locale, "unavailable")
            ))
            .color(crate::theme::muted(ui)),
        );
        ui.add_space(16.0);
        return;
    }
    let last_reported = measured.last().copied().unwrap_or_default();
    let latest = values.last().copied().flatten();
    ui.label(
        crate::theme::title(
            latest
                .map(number_label)
                .unwrap_or_else(|| translations::text(locale, "Unavailable").into()),
            if latest.is_some() { 28.0 } else { 20.0 },
        )
        .color(if latest.is_some() {
            ui.visuals().text_color()
        } else {
            crate::theme::muted(ui)
        }),
    );
    let missing_sample_prefix = if latest.is_none() {
        translations::text(locale, "Latest sample missing · ")
    } else {
        ""
    };
    ui.label(
        egui::RichText::new(format!(
            "{missing_sample_prefix}{} {last_reported:.1} · {} {}",
            translations::text(locale, "last reported"),
            measured.len(),
            translations::text(locale, "measured samples"),
        ))
        .size(11.0)
        .color(crate::theme::muted(ui)),
    );
    let maximum = measured.iter().copied().fold(0.0, f64::max).max(1.0);
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(ui.available_width().max(1.0), 124.0),
        egui::Sense::hover(),
    );
    let plot = chart_axes(ui, rect, maximum, "");
    let denominator = values.len().saturating_sub(1).max(1) as f32;
    let positions: Vec<_> = values
        .iter()
        .enumerate()
        .map(|(index, value)| {
            value.map(|value| {
                egui::pos2(
                    plot.left() + plot.width() * index as f32 / denominator,
                    plot.bottom() - (value / maximum) as f32 * plot.height(),
                )
            })
        })
        .collect();
    for pair in positions.windows(2) {
        if let [Some(from), Some(to)] = pair {
            ui.painter().add(egui::Shape::convex_polygon(
                vec![
                    *from,
                    *to,
                    egui::pos2(to.x, plot.bottom()),
                    egui::pos2(from.x, plot.bottom()),
                ],
                color.gamma_multiply(0.10),
                egui::Stroke::NONE,
            ));
            ui.painter()
                .line_segment([*from, *to], egui::Stroke::new(2.0, color));
        }
    }
    // Dots preserve isolated and measured-zero observations; gaps are never filled.
    for point in positions.iter().flatten() {
        ui.painter().circle_filled(*point, 2.5, color);
    }
    for (x, alignment, text) in [
        (
            plot.left(),
            egui::Align2::LEFT_BOTTOM,
            translations::text(locale, "Older samples"),
        ),
        (
            plot.right(),
            egui::Align2::RIGHT_BOTTOM,
            translations::text(locale, "Latest"),
        ),
    ] {
        ui.painter().text(
            egui::pos2(x, rect.bottom() - 1.0),
            alignment,
            text,
            egui::FontId::proportional(10.0),
            crate::theme::muted(ui),
        );
    }
    if let Some(pointer) = response.hover_pos() {
        let index = (((pointer.x - plot.left()) / plot.width().max(1.0)).clamp(0.0, 1.0)
            * denominator)
            .round() as usize;
        let x = plot.left() + plot.width() * index as f32 / denominator;
        ui.painter().line_segment(
            [egui::pos2(x, plot.top()), egui::pos2(x, plot.bottom())],
            egui::Stroke::new(1.0, color.gamma_multiply(0.45)),
        );
        if let Some(point) = positions.get(index).copied().flatten() {
            ui.painter()
                .circle_stroke(point, 4.5, egui::Stroke::new(1.5, color));
        }
        if let Some(value) = values.get(index).copied().flatten() {
            response.on_hover_text(format!(
                "{} {} · {label}: {value:.2}",
                translations::text(locale, "Observation"),
                index + 1
            ));
        } else {
            response.on_hover_text(format!(
                "{} {} · {}",
                translations::text(locale, "Observation"),
                index + 1,
                translations::text(locale, "no measurement")
            ));
        }
    }
}

pub fn render_live_telemetry(
    ui: &mut egui::Ui,
    samples: &[LiveTelemetrySample],
    sampling: bool,
    locale: crate::settings::Locale,
) {
    section_card(
        ui,
        locale,
        "Live telemetry samples",
        "Up to 30 focused Overview observations · current app session only · not complete server history.",
        |ui| {
            ui.horizontal_wrapped(|ui| {
                let accent = crate::theme::accent(ui);
                let muted = crate::theme::muted(ui);
                crate::theme::badge(
                    ui,
                    translations::text(
                        locale,
                        if sampling {
                            "Sampling enabled"
                        } else {
                            "Paused"
                        },
                    ),
                    if sampling { accent } else { muted },
                );
                if let Some(latest) = samples.last() {
                    ui.small(format!(
                        "{} {} · {} {}",
                        samples.len(),
                        translations::text(locale, "samples"),
                        translations::text(locale, "scope"),
                        latest.scope
                    ));
                }
            });
            if !sampling {
                ui.weak(translations::text(
                    locale,
                    "Automatic sampling paused; Load / refresh can add a sample.",
                ));
            }
            if samples.is_empty() {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "No current telemetry samples."),
                    translations::text(
                        locale,
                        "Refresh Overview to collect a current observation.",
                    ),
                );
                return;
            }
            ui.add_space(8.0);
            let columns_count = if ui.available_width() >= 680.0 { 3 } else { 1 };
            let series = [
                (
                    "Reported HTTP event total",
                    samples
                        .iter()
                        .map(|sample| sample.requests.map(|value| value as f64))
                        .collect::<Vec<_>>(),
                    crate::theme::status_color(ui, Some(true)),
                ),
                (
                    "HTTP p95 latency (ms)",
                    samples.iter().map(|sample| sample.p95_ms).collect(),
                    ui.visuals().warn_fg_color,
                ),
                (
                    "Average queue wait (ms)",
                    samples.iter().map(|sample| sample.queue_ms).collect(),
                    crate::theme::accent(ui),
                ),
            ];
            ui.columns(columns_count, |columns| {
                for (index, (label, values, color)) in series.iter().enumerate() {
                    let ui = &mut columns[index % columns_count];
                    render_live_series(ui, label, values, *color, locale);
                    if columns_count == 1 {
                        ui.add_space(12.0);
                    }
                }
            });
        },
    );
}

pub fn render_realtime_watch_status(
    ui: &mut egui::Ui,
    snapshot: &Value,
    locale: crate::settings::Locale,
) {
    section_card(
        ui,
        locale,
        "Live service status",
        "The latest reported service, scheduler and indexing activity",
        |ui| {
            if snapshot["success"] != true {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "Live service status unavailable."),
                    translations::text(locale, "Refresh to read the latest service state."),
                );
                return;
            }
            let (health_label, notes) = health(snapshot, locale);
            let color = match health(snapshot, crate::settings::Locale::English).0 {
                "Live" => crate::theme::status_color(ui, Some(true)),
                "Attention" | "Offline" => ui.visuals().warn_fg_color,
                _ => crate::theme::muted(ui),
            };
            crate::theme::badge(
                ui,
                &format!("{}: {health_label}", translations::text(locale, "Hub")),
                color,
            );
            for note in notes {
                ui.small(note);
            }
            let headless = snapshot.get("headless").unwrap_or(&Value::Null);
            let scheduler = &snapshot["scheduler"];
            let observability = &snapshot["observability"];
            let preprocessing = &snapshot["preprocessing"];
            let observability_state = if aggregate_stale(snapshot) {
                translations::text(locale, "Stale; displayed values are last reported")
            } else if observability["enabled"] == false {
                translations::text(locale, "Disabled")
            } else if observability["data_available"] == true {
                translations::text(locale, "Current sample")
            } else {
                translations::text(locale, "Unavailable")
            };
            ui.small(format!(
                "{}: {observability_state}",
                translations::text(locale, "Observability")
            ));
            let active_requests = realtime_watch_value(
                &observability["active_request_count"],
                locale,
            );
            let queued = realtime_watch_value(&scheduler["queued"], locale);
            let inflight = realtime_watch_value(&scheduler["inflight"], locale);
            let active_model = realtime_watch_value(&scheduler["active_model"], locale);
            ui.add(
                egui::Label::new(format!(
                    "{} · {} | {} · {} | {} · {} | {} · {}",
                    translations::text(locale, "Active requests"),
                    active_requests,
                    translations::text(locale, "Queued"),
                    queued,
                    translations::text(locale, "Inflight"),
                    inflight,
                    translations::text(locale, "Active model"),
                    active_model
                ))
                .wrap(),
            );
            ui.small(translations::text(
                locale,
                "Active request count covers the current Hub process.",
            ));
            ui.add_space(4.0);
            let groups = [
                (
                    translations::text(locale, "Execution"),
                    vec![
                        (
                            translations::text(locale, "Active model"),
                            &scheduler["active_model"],
                        ),
                        ("Queue", &scheduler["queued"]),
                        ("Inflight", &scheduler["inflight"]),
                        (
                            translations::text(locale, "Background queue"),
                            &scheduler["background_queued"],
                        ),
                        (
                            translations::text(locale, "Active requests"),
                            &observability["active_request_count"],
                        ),
                    ],
                ),
                (
                    translations::text(locale, "Service & efficiency"),
                    vec![
                        ("Ollama", &snapshot["ollama_online"]),
                        ("Supervisor", &headless["state"]),
                        ("Supervisor restarts", &headless["restarts"]),
                        ("Cache hits", &observability["cache_hits"]),
                        ("Fallbacks", &observability["fallback_count"]),
                        (
                            translations::text(locale, "Net cloud token delta"),
                            &observability["net_cloud_token_delta_est"],
                        ),
                        (
                            translations::text(locale, "Agent protocol tokens"),
                            &observability["agent_protocol_tokens_est"],
                        ),
                    ],
                ),
                (
                    translations::text(locale, "Preprocessing"),
                    vec![
                        (
                            translations::text(locale, "Preprocessing paused"),
                            &preprocessing["paused"],
                        ),
                        (
                            translations::text(locale, "Preprocessing steps"),
                            &preprocessing["steps"],
                        ),
                        (
                            translations::text(locale, "Preprocessing errors"),
                            &preprocessing["errors"],
                        ),
                        (
                            translations::text(locale, "Preprocessing yields"),
                            &preprocessing["yields"],
                        ),
                    ],
                ),
            ];
            egui::CollapsingHeader::new(translations::text(locale, "Additional statistics"))
                .id_salt("realtime_watch_additional_statistics")
                .default_open(false)
                .show(ui, |ui| {
                    let columns_count = if ui.available_width() >= 850.0 { 3 } else { 1 };
                    ui.columns(columns_count, |columns| {
                        for (index, (heading, facts)) in groups.iter().enumerate() {
                            let ui = &mut columns[index % columns_count];
                            crate::theme::section(ui, translations::text(locale, heading));
                            for (label, value) in facts {
                                ui.label(format!(
                                    "{}: {}",
                                    translations::text(locale, label),
                                    realtime_watch_value(value, locale)
                                ));
                            }
                            ui.add_space(10.0);
                        }
                    });
                });
            let registered_projects = preprocessing["projects"]
                .as_array()
                .map(|projects| registered_project_rows(projects));
            let projects_count = registered_projects.as_ref().map_or_else(
                || translations::text(locale, "Unavailable").to_owned(),
                |projects| projects.len().to_string(),
            );
            egui::CollapsingHeader::new(format!(
                "{} ({projects_count})",
                translations::text(locale, "Registered projects")
            ))
            .id_salt("realtime_watch_registered_projects")
            .default_open(false)
            .show(ui, |ui| {
                if let Some(registered_projects) = &registered_projects {
                    for project in registered_projects.iter().take(12) {
                        let progress = project_progress(project);
                        let progress_label = progress.map_or_else(
                            || translations::text(locale, "Unavailable").to_owned(),
                            |progress| format!("{:.1}%", progress * 100.0),
                        );
                        ui.horizontal_wrapped(|ui| {
                            ui.label(format!(
                                "{} · {} · {} · {} {}",
                                crate::records::display(&project["project"]),
                                localized_project_state(&project["status"], locale),
                                localized_project_state(&project["phase"], locale),
                                translations::text(locale, "progress"),
                                progress_label
                            ));
                        });
                        if let Some(progress) = progress {
                            crate::theme::meter(ui, progress, None, 280.0, crate::theme::accent(ui));
                        }
                    }
                } else {
                    ui.small(format!(
                        "{}: {}",
                        translations::text(locale, "Projects"),
                        translations::text(locale, "Unavailable")
                    ));
                }
                if let Some(registered_projects) = &registered_projects {
                    if registered_projects.len() > 12 {
                        ui.small(format!(
                            "{} {}",
                            registered_projects.len() - 12,
                            translations::text(locale, "more projects omitted")
                        ));
                    }
                }
            });
        },
    );
}

fn registered_project_rows(projects: &[Value]) -> Vec<&Value> {
    projects
        .iter()
        .filter(|project| {
            project["registration_status"] != "unregistered"
                && project["root"]
                    .as_str()
                    .is_some_and(|root| !root.trim().is_empty())
        })
        .collect()
}

fn recent_durations(snapshot: &Value, period: &str, now_epoch_seconds: f64) -> Vec<f64> {
    snapshot
        .pointer("/observability/recent_http")
        .and_then(Value::as_array)
        .map(|rows| {
            rows.iter()
                .take(200)
                .filter(|row| {
                    crate::records::request_period_matches(row, period, now_epoch_seconds)
                })
                .filter_map(|row| row["duration_ms"].as_f64())
                .filter(|ms| ms.is_finite() && *ms >= 0.0)
                .collect()
        })
        .unwrap_or_default()
}

fn gpu_reservation_lines(status: &Value, locale: crate::settings::Locale) -> Vec<String> {
    if status["success"] != true {
        return vec![translations::text(locale, "GPU reservation status unavailable").into()];
    }
    let state = match status["state"].as_str().unwrap_or("unknown") {
        "free" => translations::text(locale, "free"),
        "active" => translations::text(locale, "active"),
        "reserved" => translations::text(locale, "reserved"),
        "unknown" => translations::text(locale, "unknown"),
        other => other,
    };
    let mut lines = vec![format!("{}: {state}", translations::text(locale, "State"))];
    if let Some(owner) = status["owner"].as_str() {
        lines.push(format!("{}: {owner}", translations::text(locale, "Owner")));
    }
    if let Some(generation) = status["generation"].as_str() {
        lines.push(format!(
            "{}: {generation}",
            translations::text(locale, "Generation")
        ));
    }
    if status["expires_at"].is_number() {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
            .ok().map(|duration| duration.as_secs_f64());
        lines.push(format!(
            "{}: {}",
            translations::text(locale, "Expires at"),
            crate::records::localized_relative_time(locale, "expires_at", &status["expires_at"], now)
                .unwrap_or_else(|| translations::text(locale, "Unknown").into())
        ));
    }
    if status["manual_intervention_required"] == true {
        lines.push(translations::text(locale, "Manual intervention required").into());
    }
    if status["reaped"] == true {
        lines.push(translations::text(locale, "Expired reservation was cleared").into());
    }
    if let Some(reason) = status["reason_code"].as_str() {
        let reason = match reason {
            "expired_internal_fence_waiting_capacity_lease" => translations::text(locale, "Waiting for the local runtime to release its GPU memory"),
            other => other,
        };
        lines.push(format!(
            "{}: {reason}",
            translations::text(locale, "Reason")
        ));
    }
    lines
}

fn render_health_workload(
    ui: &mut egui::Ui,
    snapshot: &Value,
    overview: bool,
    locale: crate::settings::Locale,
) {
    let (label, notes) = health(snapshot, locale);
    let mut metrics = Vec::new();
    if !overview {
        let telemetry = &snapshot["dependency_status"]["telemetry.summary"];
        let stale = metric_stale(snapshot, "telemetry.summary")
            || aggregate_stale(snapshot)
            || snapshot["hub_online"] == false;
        let active = (snapshot["snapshot_warming"] != true
            && snapshot["observability"]["enabled"] != false
            && (telemetry["degraded"] != true || stale))
            .then(|| {
                snapshot
                    .pointer("/observability/active_request_count")
                    .and_then(Value::as_u64)
            })
            .flatten();
        metrics.push((
            "Active API requests",
            active
                .map(|n| n.to_string())
                .unwrap_or_else(|| translations::text(locale, "Unavailable").into()),
            if active.is_none() {
                "No current count"
            } else if stale {
                "Stale · last reported"
            } else {
                "Server total"
            },
        ));
        for (label, total_key, alias_key, rows_key) in [
            (
                "Queued jobs",
                "pending_jobs_total",
                Some("queued"),
                "pending_jobs",
            ),
            ("Running jobs", "inflight", None, "inflight_jobs"),
        ] {
            let (value, detail) =
                workload_count_with_alias(snapshot, total_key, alias_key, rows_key)
                    .map(|(count, total)| {
                        (
                            count.to_string(),
                            if total {
                                "Server total"
                            } else {
                                "Rows returned"
                            },
                        )
                    })
                    .unwrap_or_else(|| {
                        (
                            translations::text(locale, "Unavailable").into(),
                            "No current count",
                        )
                    });
            metrics.push((label, value, detail));
        }
    }
    for (label, path, dependency, states) in [
        (
            "Active async jobs",
            "/async_jobs/counts",
            "async_jobs",
            &["queued", "running"][..],
        ),
        (
            "Active work orders",
            "/work_orchestrator/states",
            "work_orchestrator",
            &[
                "queued",
                "planning",
                "executing",
                "integrating",
                "verifying",
            ][..],
        ),
    ] {
        let value = match active_count(snapshot, path, states) {
            MetricCount::Unavailable => translations::text(locale, "Unavailable").into(),
            MetricCount::Unknown => translations::text(locale, "Unknown").into(),
            MetricCount::Value(count) => count.to_string(),
        };
        metrics.push((
            label,
            value,
            if metric_stale(snapshot, dependency) {
                "Stale · last reported"
            } else {
                "Reported active states"
            },
        ));
    }
    section_card(
        ui,
        locale,
        "Hub health",
        "Service and workload at a glance",
        |ui| {
            let color = match health(snapshot, crate::settings::Locale::English).0 {
                "Live" => crate::theme::status_color(ui, Some(true)),
                "Attention" | "Offline" => ui.visuals().warn_fg_color,
                _ => crate::theme::muted(ui),
            };
            crate::theme::badge(
                ui,
                &format!("{}: {label}", translations::text(locale, "Hub health")),
                color,
            );
            for note in notes {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(note)
                            .size(12.0)
                            .color(crate::theme::muted(ui)),
                    )
                    .wrap(),
                );
            }
            ui.add_space(12.0);
            metric_grid(ui, &metrics, locale);
        },
    );
}

fn render_request_durations(
    ui: &mut egui::Ui,
    snapshot: &Value,
    request_period: &mut String,
    locale: crate::settings::Locale,
) -> bool {
    let mut open_filtered_requests = false;
    section_card(
        ui,
        locale,
        "Recent request durations",
        "Measured latency · milliseconds",
        |ui| {
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(locale, "Request period"))
                    .selected_text(translations::text(
                        locale,
                        crate::records::request_period_label(request_period),
                    ))
                    .show_ui(ui, |ui| {
                        for (period, label) in crate::records::REQUEST_PERIODS {
                            ui.selectable_value(
                                &mut *request_period,
                                period.into(),
                                translations::text(locale, label),
                            );
                        }
                    });
                if crate::theme::quiet_button(
                    ui,
                    translations::text(locale, "Open filtered Requests"),
                )
                .clicked()
                {
                    open_filtered_requests = true;
                }
            });
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0.0, |duration| duration.as_secs_f64());
            let samples = recent_durations(snapshot, request_period, now);
            if samples.is_empty() {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "No loaded duration samples in the selected period"),
                    translations::text(
                        locale,
                        "Choose a wider period or refresh when requests have completed.",
                    ),
                );
                return;
            }
            let peak = samples.iter().copied().fold(0.0_f64, f64::max);
            let maximum = peak.max(1.0);
            let mut ordered = samples.clone();
            ordered.sort_by(f64::total_cmp);
            let middle = ordered.len() / 2;
            let median = if ordered.len().is_multiple_of(2) {
                ordered[middle - 1] / 2.0 + ordered[middle] / 2.0
            } else {
                ordered[middle]
            };
            ui.add_space(10.0);
            metric_grid(
                ui,
                &[
                    (
                        "Median loaded latency",
                        format!("{median:.1} ms"),
                        "Middle of the loaded sample",
                    ),
                    (
                        "Slowest loaded request",
                        format!("{peak:.1} ms"),
                        "Highest measured duration",
                    ),
                ],
                locale,
            );
            ui.small(format!(
                "{} {} · {} · {}",
                samples.len(),
                translations::text(locale, "loaded samples"),
                crate::records::request_period_label(request_period),
                translations::text(locale, "bounded server response")
            ));
            let (rect, response) = ui.allocate_exact_size(
                egui::vec2(ui.available_width().max(1.0), 150.0),
                egui::Sense::hover(),
            );
            let plot = chart_axes(ui, rect, maximum, "ms");
            let width = plot.width() / samples.len() as f32;
            for (index, duration) in samples.iter().enumerate() {
                let height = (*duration / maximum) as f32 * plot.height();
                let x = plot.left() + index as f32 * width;
                ui.painter().rect_filled(
                    egui::Rect::from_min_max(
                        egui::pos2(x, plot.bottom() - height),
                        egui::pos2(x + width * 0.78, plot.bottom()),
                    ),
                    2.0,
                    crate::theme::accent(ui),
                );
            }
            ui.painter().text(
                egui::pos2(plot.left(), rect.bottom() - 1.0),
                egui::Align2::LEFT_BOTTOM,
                translations::text(locale, "Loaded request order"),
                egui::FontId::proportional(10.0),
                ui.visuals().weak_text_color(),
            );
            if let Some(pointer) = response.hover_pos() {
                let index = (((pointer.x - plot.left()) / width.max(0.001)).max(0.0) as usize)
                    .min(samples.len() - 1);
                let x = plot.left() + (index as f32 + 0.39) * width;
                ui.painter().line_segment(
                    [egui::pos2(x, plot.top()), egui::pos2(x, plot.bottom())],
                    egui::Stroke::new(1.0, crate::theme::accent(ui).gamma_multiply(0.4)),
                );
                response.on_hover_text(format!(
                    "{} {} · {:.2} ms",
                    translations::text(locale, "Loaded request"),
                    index + 1,
                    samples[index]
                ));
            }
        },
    );
    open_filtered_requests
}

#[derive(Debug, PartialEq)]
pub(crate) struct TokenEfficiencyBreakdown {
    pub(crate) strict_input: Option<f64>,
    pub(crate) strict_output: Option<f64>,
    pub(crate) realistic_input: Option<f64>,
    pub(crate) realistic_output: Option<f64>,
    pub(crate) realistic_cache_read: Option<f64>,
    pub(crate) strict_total: Option<f64>,
    pub(crate) realistic_total: Option<f64>,
    pub(crate) strict_cost_usd: Option<f64>,
    pub(crate) realistic_cost_usd: Option<f64>,
}

pub(crate) fn token_efficiency_breakdown(
    scenario: &Value,
    rates: Option<[f64; 3]>,
) -> TokenEfficiencyBreakdown {
    let accounting = &scenario["recorded_accounting"];
    let scenario_tokens = &scenario["estimated_tokens"];
    let accounting_available = accounting["status"] == "available";
    let strict_input = accounting_available
        .then(|| numeric(&accounting["estimated_tokens"]["input"]))
        .flatten();
    let strict_output = accounting_available
        .then(|| numeric(&accounting["estimated_tokens"]["output"]))
        .flatten();
    let slice = numeric(&scenario_tokens["repository_slice"]).filter(|value| *value >= 0.0);
    let output_avoided = numeric(&scenario_tokens["agent_output"]).filter(|value| *value >= 0.0);
    let cache_read = numeric(&scenario_tokens["cache_read"]).filter(|value| *value >= 0.0);
    let realistic_input = strict_input.zip(slice).map(|(value, extra)| value + extra);
    let realistic_output = strict_output
        .zip(output_avoided)
        .map(|(value, extra)| value + extra);
    let rates = rates.filter(|values| values.iter().all(|value| value.is_finite() && *value >= 0.0));
    let strict_cost_usd = strict_input
        .zip(strict_output)
        .zip(rates)
        .map(|((input, output), [input_rate, output_rate, _])| {
            input * input_rate / 1_000_000.0 + output * output_rate / 1_000_000.0
        });
    let realistic_cost_usd = realistic_input
        .zip(realistic_output)
        .zip(cache_read)
        .zip(rates)
        .map(|(((input, output), cache), [input_rate, output_rate, cache_rate])| {
            input * input_rate / 1_000_000.0
                + output * output_rate / 1_000_000.0
                + cache * cache_rate / 1_000_000.0
        });
    let strict_total = strict_input.zip(strict_output).map(|(input, output)| input + output);
    let realistic_total = realistic_input
        .zip(realistic_output)
        .zip(cache_read)
        .map(|((input, output), cache)| input + output + cache);
    TokenEfficiencyBreakdown {
        strict_input,
        strict_output,
        realistic_input,
        realistic_output,
        realistic_cache_read: cache_read,
        strict_total,
        realistic_total,
        strict_cost_usd,
        realistic_cost_usd,
    }
}

pub(crate) fn selected_token_efficiency(obs: &Value, selected_profile: &str) -> Option<TokenEfficiencyBreakdown> {
    let scenario = obs.get("cloud_usage_scenario")?;
    let profile = obs["pricing_profiles"].get(selected_profile);
    let rates = profile
        .and_then(|profile| {
            Some([
                numeric(&profile["input"] )?,
                numeric(&profile["output"] )?,
                numeric(&profile["cache_read"] )?,
            ])
        })
        .or_else(|| {
            // Only an explicit backend selection may use backend rates.
            // A missing or incomplete selected profile must not silently change the estimate.
            if !selected_profile.is_empty() {
                return None;
            }
            let pricing = &scenario["pricing"];
            Some([
                numeric(&pricing["input_usd_per_million"] )?,
                numeric(&pricing["output_usd_per_million"] )?,
                numeric(&pricing["cache_read_usd_per_million"] )?,
            ])
        });
    Some(token_efficiency_breakdown(scenario, rates))
}

fn signed_metric(value: Option<f64>, locale: crate::settings::Locale) -> String {
    value
        .map(|value| format!("{value:+.0}"))
        .unwrap_or_else(|| translations::text(locale, "Unknown").to_owned())
}

fn scenario_assumption_summary(assumptions: &Value, locale: crate::settings::Locale) -> String {
    let mut values = Vec::new();
    for (key, label) in [
        ("repository_slice_tokens_per_event", "Repository input per event"),
        ("agent_output_tokens_per_event", "Additional output per event"),
        ("cache_read_tokens_per_event", "Cache read per event"),
        ("calls_per_session_estimate", "Estimated calls per session"),
    ] {
        if let Some(value) = numeric(&assumptions[key]) {
            values.push(format!(
                "{}: {}",
                translations::text(locale, label),
                number_label(value)
            ));
        }
    }
    if values.is_empty() {
        translations::text(locale, "No scenario assumptions reported").into()
    } else {
        values.join(" · ")
    }
}

fn render_token_efficiency(
    ui: &mut egui::Ui,
    snapshot: &Value,
    selected_pricing_profile: &mut String,
    locale: crate::settings::Locale,
) {
    section_card(
        ui,
        locale,
        "Recorded token efficiency",
        "Estimated cloud usage avoided by local work",
        |ui| {
            let obs = &snapshot["observability"];
            if aggregate_stale(snapshot) {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "Token estimates are stale"),
                    translations::text(
                        locale,
                        "Refresh to load a current aggregate. Cached estimates are not charted as current measurements.",
                    ),
                );
                return;
            }
            if obs["data_available"] != true {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "Token estimates unavailable"),
                    translations::text(
                        locale,
                        "Refresh to load a measured aggregate. Missing values are not treated as zero.",
                    ),
                );
                return;
            }
            let scenario = obs
                .get("cloud_usage_scenario")
                .filter(|value| value["interpretation"] == "modeled_not_measured");
            if let Some(scenario) = scenario {
                let profiles = obs["pricing_profiles"].as_object();
                if profiles.is_some() || !selected_pricing_profile.is_empty() {
                    let displayed = if selected_pricing_profile.is_empty() {
                        scenario["pricing"]["profile"].as_str()
                            .unwrap_or_else(|| translations::text(locale, "Backend pricing profile"))
                            .to_owned()
                    } else {
                        profiles.and_then(|entries| entries.get(selected_pricing_profile.as_str()))
                            .and_then(|profile| profile["name"].as_str())
                            .unwrap_or(selected_pricing_profile.as_str())
                            .to_owned()
                    };
                    egui::ComboBox::from_label(translations::text(locale, "Pricing profile"))
                        .selected_text(displayed)
                        .show_ui(ui, |ui| {
                            ui.selectable_value(selected_pricing_profile, String::new(), translations::text(locale, "Backend pricing profile"));
                            for (id, profile) in profiles.into_iter().flatten() {
                                ui.selectable_value(
                                    selected_pricing_profile,
                                    id.clone(),
                                    profile["name"].as_str().unwrap_or(id),
                                );
                            }
                        });
                }
                let breakdown = selected_token_efficiency(obs, selected_pricing_profile);
                let cost_range = breakdown.as_ref().map(|value| {
                    let strict = value.strict_cost_usd.map(|number| format!("{number:+.4}"));
                    let realistic = value
                        .realistic_cost_usd
                        .map(|number| format!("{number:+.4}"));
                    match (strict, realistic) {
                        (Some(strict), Some(realistic)) => format!("{strict} .. {realistic} USD"),
                        _ => translations::text(locale, "Unknown").to_owned(),
                    }
                }).unwrap_or_else(|| translations::text(locale, "Unknown").to_owned());
                metric_grid(ui, &[("Cost estimate (USD)", cost_range, "Strict input/output subtotal excludes cache; realistic adds modeled cache.")], locale);
                let value = breakdown.as_ref();
                ui.strong(translations::text(locale, "Token delta estimate (strict → realistic)"));
                egui::Grid::new("token_efficiency_breakdown")
                    .num_columns(3)
                    .striped(true)
                    .show(ui, |ui| {
                        ui.label("");
                        ui.strong(translations::text(locale, "Conservative"));
                        ui.strong(translations::text(locale, "Modeled"));
                        ui.end_row();

                        for (label, conservative, modeled) in [
                            (
                                "Total change",
                                value.and_then(|item| item.strict_total),
                                value.and_then(|item| item.realistic_total),
                            ),
                            (
                                "Input",
                                value.and_then(|item| item.strict_input),
                                value.and_then(|item| item.realistic_input),
                            ),
                            (
                                "Output",
                                value.and_then(|item| item.strict_output),
                                value.and_then(|item| item.realistic_output),
                            ),
                            (
                                "Cache reads",
                                None,
                                value.and_then(|item| item.realistic_cache_read),
                            ),
                        ] {
                            ui.label(translations::text(locale, label));
                            ui.label(signed_metric(conservative, locale));
                            ui.label(signed_metric(modeled, locale));
                            ui.end_row();
                        }
                    });
                ui.small(translations::text(
                    locale,
                    "Conservative cache is unknown; modeled cache reads are estimates.",
                ));
                ui.label(translations::text(locale, "Scenario assumptions"));
                ui.label(scenario_assumption_summary(
                    &scenario["assumptions"],
                    locale,
                ));
                if scenario["status"] == "incomplete" {
                    ui.small(translations::text(
                        locale,
                        "Scenario accounting boundary is incomplete; totals may omit records.",
                    ));
                }
                ui.small(translations::text(locale, "Positive token and cost deltas mean modeled savings; negative values mean modeled overhead. Scenario deltas are heuristic, not billed savings."));
            } else {
                ui.label(translations::text(locale, "Modeled scenario unavailable"));
            }
            let metrics = [("Gross estimated avoided cloud tokens", "gross_cloud_tokens_avoided_est"), ("Strict estimated net cloud-token delta", "net_cloud_token_delta_est"), ("Realistic estimated net cloud-token delta", "realistic_net_cloud_token_delta_est")];
            let mut measured = Vec::new();
            for (label, key) in metrics {
                if let Some(value) = numeric(&obs[key]) {
                    measured.push((translations::text(locale, label).to_owned(), value));
                } else {
                    ui.label(format!(
                        "{}: {}",
                        translations::text(locale, label),
                        crate::records::display(&obs[key])
                    ));
                }
            }
            comparison_bars(ui, &measured, translations::text(locale, "tokens"));
            if measured.iter().any(|(_, value)| *value < 0.0) {
                ui.small(translations::text(
                    locale,
                    "Values left of zero represent a negative estimated token delta.",
                ));
            }
            ui.collapsing(translations::text(locale, "How the modeled scenario is built"), |ui| {
                ui.label(translations::text(locale, "Gross token estimates use recorded local work. Net estimates subtract estimated tool request and response tokens."));
                ui.label(translations::text(locale, "Scenario assumptions and token components come from the backend. Values are heuristic, not measured savings or an upper bound."));
                ui.label(translations::text(locale, "Strict cost is only a recorded input/output subtotal and excludes cache; the realistic estimate includes modeled cache. Both use the selected profile rates, remain heuristic, and are not billing data."));
            });
        },
    );
}

fn render_circuit_breakers(ui: &mut egui::Ui, snapshot: &Value, locale: crate::settings::Locale) {
    section_card(
        ui,
        locale,
        "Circuit breakers",
        "Availability of protected runtime connections",
        |ui| {
            let Some(rows) = snapshot["circuit_breakers"].as_object() else {
                ui.weak(translations::text(locale, "Unavailable"));
                return;
            };
            if rows.is_empty() {
                ui.weak(translations::text(
                    locale,
                    "No circuit breaker records returned",
                ));
            }
            for (target, state) in rows.iter().take(100) {
                ui.horizontal_wrapped(|ui| {
                    ui.strong(target);
                    let (status, color) = match state["open"].as_bool() {
                        Some(true) => (
                            translations::text(locale, "Open"),
                            ui.visuals().warn_fg_color,
                        ),
                        Some(false) => (
                            translations::text(locale, "Closed"),
                            crate::theme::status_color(ui, Some(true)),
                        ),
                        None => (
                            translations::text(locale, "Unknown"),
                            crate::theme::muted(ui),
                        ),
                    };
                    crate::theme::badge(ui, status, color);
                    ui.small(format!(
                        "{}: {} · {}: {} s",
                        translations::text(locale, "Failures"),
                        crate::records::display(&state["failures"]),
                        translations::text(locale, "cooldown"),
                        crate::records::display(&state["cooldown_remaining_seconds"])
                    ));
                });
            }
            if rows.len() > 100 {
                ui.small(format!(
                    "{} {}",
                    rows.len() - 100,
                    translations::text(
                        locale,
                        "additional records are available in technical data"
                    )
                ));
            }
        },
    );
}

fn metric_group_label(view: &str, row: &Value, label_key: &str) -> Option<String> {
    let label = row[label_key].as_str()?;
    if view == "Execution routes" {
        Some(format!(
            "{label} · {} · {}",
            crate::records::display(&row["task_type"]),
            crate::records::display(&row["complexity"])
        ))
    } else {
        Some(label.to_owned())
    }
}

fn model_inference_attempt_series(
    view: &str,
    label_key: &str,
    rows: &[Value],
) -> (Vec<(String, f64)>, usize) {
    let mut measured = Vec::new();
    let mut unknown = 0;
    for row in rows {
        let label = metric_group_label(view, row, label_key);
        let attempts = (row["inference_attempts_status"].as_str() == Some("observed"))
            .then(|| row["inference_attempts"].as_u64())
            .flatten()
            .filter(|value| *value > 0);
        match (label, attempts) {
            (Some(label), Some(attempts)) => measured.push((label, attempts as f64)),
            _ => unknown += 1,
        }
    }
    (measured, unknown)
}

fn top_comparison_series(mut measured: Vec<(String, f64)>) -> (Vec<(String, f64)>, usize) {
    measured.sort_by(|left, right| right.1.total_cmp(&left.1));
    let total = measured.len();
    measured.truncate(8);
    (measured, total)
}

fn laya_runtime_value(locale: crate::settings::Locale, field: &str, value: &Value) -> String {
    let label = match (field, value.as_str()) {
        ("runtime_verification", Some("NOT_VERIFIED" | "not_verified")) => {
            Some("Not verified")
        }
        ("runtime_verification", Some("verified")) => Some("Verified"),
        ("model_configuration", Some("configured_unverified")) => {
            Some("Configured, not verified")
        }
        ("model_configuration", Some("unconfigured")) => Some("Not configured"),
        ("model_configuration", Some("partial")) => Some("Partially configured"),
        _ => None,
    };
    label.map_or_else(
        || metric_display_value(&crate::records::display(value), locale),
        |label| translations::text(locale, label).to_owned(),
    )
}

fn telemetry_gap(snapshot: &Value) -> Option<&'static str> {
    let obs = &snapshot["observability"];
    if obs["enabled"] == false {
        Some("Telemetry disabled")
    } else if aggregate_stale(snapshot) || metric_stale(snapshot, "telemetry.summary") {
        Some("Telemetry stale")
    } else if snapshot["dependency_status"]["telemetry.summary"]["degraded"] == true
        || obs["data_available"] != true
    {
        Some("Telemetry unavailable")
    } else {
        None
    }
}

#[test]
fn telemetry_gap_distinguishes_disabled_stale_and_missing_samples() {
    let mut snapshot = serde_json::json!({"observability":{"data_available": true}});
    assert_eq!(telemetry_gap(&snapshot), None);
    snapshot["dependency_status"] = serde_json::json!({"telemetry.summary":{"degraded":true}});
    assert_eq!(telemetry_gap(&snapshot), Some("Telemetry unavailable"));
    snapshot["dependency_status"]["telemetry.summary"]["stale"] = true.into();
    assert_eq!(telemetry_gap(&snapshot), Some("Telemetry stale"));
    snapshot["observability"]["enabled"] = false.into();
    assert_eq!(telemetry_gap(&snapshot), Some("Telemetry disabled"));
    assert_eq!(telemetry_gap(&Value::Null), Some("Telemetry unavailable"));
}

fn render_metric_comparison(
    ui: &mut egui::Ui,
    view: &str,
    snapshot: &Value,
    locale: crate::settings::Locale,
) {
    let (path, label_key, value_key, heading) = match view {
        "Model statistics" => (
            "/observability/by_model",
            "model",
            "calls",
            "Model activity",
        ),
        "Agent statistics" => (
            "/observability/by_agent",
            "agent",
            "requests",
            "Requests by agent",
        ),
        "Cache layers" => (
            "/observability/cache_layers",
            "layer",
            "calls",
            "Cache activity",
        ),
        "Execution routes" => (
            "/observability/execution_routes",
            "route",
            "calls",
            "Execution route activity",
        ),
        _ => return,
    };
    let gap = telemetry_gap(snapshot);
    let records = snapshot.pointer(path).and_then(Value::as_array);
    section_card(
        ui,
        locale,
        heading,
        match view {
            _ if gap.is_some() || records.is_none_or(|rows| rows.is_empty()) => "",
            "Model statistics" => "Recorded events may include cached or shared results. Counts do not establish model launches.",
            "Execution routes" => "Top route calls · full records below",
            _ => "Largest reported counts · exact records remain below",
        },
        |ui| {
            if gap == Some("Telemetry stale") {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "Aggregate is stale"),
                    translations::text(
                        locale,
                        "Refresh for a current chart. Retained records below contain the last reported values.",
                    ),
                );
                return;
            }
            if gap.is_some() && (gap == Some("Telemetry disabled") || records.is_some_and(|rows| !rows.is_empty())) {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "No aggregate available"),
                    translations::text(
                        locale,
                        "Aggregate freshness or availability is not established. Retained rows are not current runtime evidence.",
                    ),
                );
                return;
            }
            let Some(rows) = records.filter(|_| gap.is_none()) else {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "No aggregate available"),
                    translations::text(locale, "Refresh after this activity has been recorded."),
                );
                return;
            };
            let mut attempts_selected = false;
            let mut unknown_attempts = 0;
            let (measured, unit) = if view == "Model statistics" {
                let id = egui::Id::unique("summary_model_statistics_metric_events");
                let mut show_events = ui
                    .ctx()
                    .data(|data| data.get_temp::<bool>(id).unwrap_or(false));
                ui.horizontal_wrapped(|ui| {
                    ui.selectable_value(
                        &mut show_events,
                        false,
                        translations::text(locale, "Inference attempts"),
                    );
                    ui.selectable_value(
                        &mut show_events,
                        true,
                        translations::text(locale, "Events"),
                    );
                });
                ui.ctx().data_mut(|data| data.insert_temp(id, show_events));
                if show_events {
                    let events = rows
                        .iter()
                        .filter_map(|row| {
                            Some((
                                metric_group_label(view, row, label_key)?,
                                numeric(&row[value_key]).filter(|value| *value >= 0.0)?,
                            ))
                        })
                        .collect();
                    (events, translations::text(locale, "events"))
                } else {
                    attempts_selected = true;
                    let (attempts, unknown) =
                        model_inference_attempt_series(view, label_key, rows);
                    unknown_attempts = unknown;
                    (attempts, translations::text(locale, "attempts"))
                }
            } else {
                let reported = rows
                    .iter()
                    .filter_map(|row| {
                        Some((
                            metric_group_label(view, row, label_key)?,
                            numeric(&row[value_key]).filter(|value| *value >= 0.0)?,
                        ))
                    })
                    .collect();
                (reported, translations::text(locale, value_key))
            };
            let (measured, total) = top_comparison_series(measured);
            if measured.is_empty() {
                if attempts_selected {
                    crate::theme::empty_state(
                        ui,
                        translations::text(locale, "Inference attempts unknown"),
                        translations::text(
                            locale,
                            "No observed inference attempts are available. Switch to Events to view recorded events, including cached or shared results.",
                        ),
                    );
                } else {
                    ui.weak(translations::text(
                        locale,
                        if view == "Model statistics" {
                            "No measured event counts"
                        } else {
                            "No measured counts in the returned records"
                        },
                    ));
                }
            } else {
                comparison_bars(ui, &measured, unit);
            }
            if attempts_selected && unknown_attempts > 0 && !measured.is_empty() {
                ui.small(format!(
                    "{}: {} · {}",
                    translations::text(locale, "Unknown for models"),
                    unknown_attempts,
                    translations::text(locale, "Only observed attempts are charted"),
                ));
            }
            if total > 8 {
                ui.small(format!(
                    "{} {} {} {}",
                    translations::text(locale, "Showing"),
                    measured.len(),
                    translations::text(locale, "of"),
                    total,
                ));
            }
        },
    );
}

fn project_display_name(root: &str) -> &str {
    root.rsplit(['/', '\\'])
        .find(|part| !part.is_empty())
        .unwrap_or(root)
}

const PROJECT_PROGRESS_PAGE_SIZE: usize = 100;

fn project_progress_page(total: usize, requested: usize) -> (usize, usize, std::ops::Range<usize>) {
    let pages = total.saturating_sub(1) / PROJECT_PROGRESS_PAGE_SIZE + 1;
    let page = requested.min(pages - 1);
    let start = page * PROJECT_PROGRESS_PAGE_SIZE;
    (page, pages, start..start.saturating_add(PROJECT_PROGRESS_PAGE_SIZE).min(total))
}

fn render_projects(ui: &mut egui::Ui, snapshot: &Value, locale: crate::settings::Locale) {
    if snapshot["desktop_read_source"] == "local_registry_hub_unavailable" {
        ui.weak(match locale {
            crate::settings::Locale::Czech => "Místní registr. Hub není dostupný, průběh není živý.",
            _ => "Local registry. Hub is unavailable; progress is not live.",
        });
        let unavailable = snapshot["unavailable_count"].as_u64().unwrap_or(0);
        if unavailable > 0 {
            let label = match locale {
                crate::settings::Locale::Czech => "Neověřené kořeny projektů",
                _ => "Unverified project roots",
            };
            ui.weak(format!("{label}: {unavailable}"));
        }
    }
    if let Some(projects) = snapshot.get("projects").and_then(Value::as_array) {
        section_card(
            ui,
            locale,
            "Preprocessing progress",
            "Server estimates for the returned projects",
            |ui| {
                if projects.is_empty() {
                    ui.weak(translations::text(locale, "No projects returned"));
                }
                let page_id = ui.scope_id().with("project_progress_page");
                let stored = ui.ctx().data(|data| data.get_temp::<usize>(page_id)).unwrap_or(0);
                let (mut page, pages, _) = project_progress_page(projects.len(), stored);
                if pages > 1 {
                    ui.horizontal(|ui| {
                        let (previous, next) = match locale {
                            crate::settings::Locale::Czech => ("Předchozí", "Další"),
                            _ => ("Previous", "Next"),
                        };
                        if ui.add_enabled(page > 0, egui::Button::new(previous)).clicked() {
                            page = page.saturating_sub(1);
                        }
                        ui.label(format!("{} / {}", page + 1, pages));
                        if ui.add_enabled(page + 1 < pages, egui::Button::new(next)).clicked() {
                            page += 1;
                        }
                    });
                    ui.ctx().data_mut(|data| data.insert_temp(page_id, page));
                }
                let (_, _, range) = project_progress_page(projects.len(), page);
                for project in &projects[range] {
                    let root = project["root"]
                        .as_str()
                        .unwrap_or(translations::text(locale, "Unknown project"));
                    ui.add(
                        egui::Label::new(egui::RichText::new(project_display_name(root)).strong())
                            .truncate(),
                    )
                    .on_hover_text(root);
                    if snapshot["desktop_read_source"] == "local_registry_hub_unavailable" {
                        let label = match locale {
                            crate::settings::Locale::Czech => "Uložený stav",
                            _ => "Recorded state",
                        };
                        let status = project["recorded_status"].as_str().unwrap_or("unknown");
                        let phase = project["recorded_phase"].as_str().unwrap_or("unknown");
                        ui.weak(format!("{label}: {status} · {phase}"));
                        if let Some(error) = project["last_error_short"].as_str() {
                            ui.weak(error);
                        }
                    }
                    if let Some(progress) = project_progress(project) {
                        crate::theme::meter(ui, progress, Some(&format!("{:.0}%", progress * 100.0)), 280.0, crate::theme::accent(ui));
                    } else {
                        ui.weak(translations::text(locale, "Overall estimate unavailable"));
                    }
                    let total = if project["phase"].as_str() == Some("inventory") {
                        None
                    } else {
                        count(project.get("files"))
                    };
                    ui.horizontal_wrapped(|ui| {
                        for (label, key) in [
                            (translations::text(locale, "Hashed"), "hashed_files"),
                            (translations::text(locale, "Code index"), "code_index_files"),
                            ("RAG", "rag_files"),
                        ] {
                            let text = match (count(project.get(key)), total) {
                                (Some(done), Some(total)) => format!(
                                    "{done} / {total} {}",
                                    translations::text(locale, "files")
                                ),
                                (Some(done), None) => format!(
                                    "{done} {} · {}",
                                    translations::text(locale, "files"),
                                    translations::text(locale, "total pending")
                                ),
                                _ => translations::text(locale, "Unavailable").into(),
                            };
                            ui.small(format!("{label}: {text}"));
                        }
                    });
                    ui.add_space(10.0);
                }
            },
        );
    }
}

fn render_laya(ui: &mut egui::Ui, snapshot: &Value, locale: crate::settings::Locale) {
    let runtime = &snapshot["laya_runtime"];
    let decisions = &snapshot["observability"]["laya_decisions"];
    let advisory = &decisions["by_mode"]["advisory"];
    section_card(
        ui,
        locale,
        "Laya advisory runtime",
        "Coverage · latency · decisions",
        |ui| {
            let state =
                if snapshot["features"]["laya"] == false || snapshot["laya"]["enabled"] == false {
                    "Disabled"
                } else if runtime["available"] == true {
                    "Resident"
                } else if runtime["loading"] == true {
                    "Loading"
                } else if runtime["available"] == false {
                    "Unavailable / unloaded"
                } else {
                    "Unknown"
                };
            let color = match state {
                "Resident" if snapshot["snapshot_stale"] != true => crate::theme::status_color(ui, Some(true)),
                "Loading" => crate::theme::series_color(ui, 2),
                _ => crate::theme::muted(ui),
            };
            let verification = laya_runtime_value(locale, "runtime_verification", &runtime["runtime_verification"]);
            let configuration = laya_runtime_value(locale, "model_configuration", &runtime["model_configuration"]);
            ui.horizontal_wrapped(|ui| {
                crate::theme::badge(ui, translations::text(locale, state), color);
                let label = format!("{}: {verification}", translations::text(locale, "Verification"));
                let verified = runtime["runtime_verification"] == "verified";
                let check_color = if verified && snapshot["snapshot_stale"] != true {
                    crate::theme::accent(ui)
                } else {
                    crate::theme::muted(ui)
                };
                crate::theme::badge(ui, &label, check_color);
            });
            ui.add(egui::Label::new(format!(
                "{}: {configuration}",
                translations::text(locale, "Model configuration"),
            )).wrap());
            ui.add_space(6.0);
            if telemetry_gap(snapshot) == Some("Telemetry stale") {
                crate::theme::empty_state(
                    ui,
                    translations::text(locale, "Decision aggregates are stale"),
                    translations::text(
                        locale,
                        "Refresh for current coverage and latency. Cached decision metrics are not charted as current observations.",
                    ),
                );
                return;
            }
            ui.add_space(10.0);
            if telemetry_gap(snapshot).is_some() || decisions.as_object().is_none_or(|rows| rows.is_empty()) {
                ui.horizontal_wrapped(|ui| {
                    for (label, key) in [("Inflight", "inflight"), ("Idle unload", "idle_unload_seconds")] {
                        let value = metric_display_value(&crate::records::display(&runtime[key]), locale);
                        let unit = if key == "idle_unload_seconds" && runtime[key].is_number() { " s" } else { "" };
                        ui.label(format!("{} · {value}{unit}", translations::text(locale, label)));
                    }
                });
                ui.separator();
                ui.horizontal_wrapped(|ui| {
                    ui.strong(translations::text(locale, "Recorded decisions"));
                    crate::theme::badge(ui, translations::text(locale, "Unavailable"), crate::theme::muted(ui));
                });
                return;
            }
            metric_grid(
                ui,
                &[
                    (
                        "Recorded decisions",
                        crate::records::display(&decisions["records"]),
                        "Reported records",
                    ),
                    (
                        "Advisory records",
                        crate::records::display(&advisory["records"]),
                        "Advisory mode",
                    ),
                    (
                        "Invalid records",
                        crate::records::display(&decisions["invalid_records"]),
                        "Reported invalid records",
                    ),
                    (
                        "Inflight",
                        crate::records::display(&runtime["inflight"]),
                        "Current runtime",
                    ),
                ],
                locale,
            );
            ui.horizontal_wrapped(|ui| {
                ui.small(format!(
                    "{} (s) · {}",
                    translations::text(locale, "Idle unload"),
                    metric_display_value(&crate::records::display(&runtime["idle_unload_seconds"]), locale)
                ));
                ui.small(format!(
                    "{} · {}",
                    translations::text(locale, "Uncalibrated estimates"),
                    metric_display_value(&crate::records::display(&advisory["uncalibrated_estimates"]), locale)
                ));
            });
            let coverage = &advisory["coverage"];
            if coverage["available"] == true {
                if let Some(rate) = numeric(&coverage["rate"]).filter(|n| (0.0..=1.0).contains(n)) {
                    let label = format!(
                        "{}: {:.1}% ({} / {} {})",
                        translations::text(locale, "Coverage"),
                        rate * 100.0,
                        crate::records::display(&coverage["recorded_decisions"]),
                        crate::records::display(&coverage["eligible_decisions"]),
                        translations::text(locale, "eligible decisions")
                    );
                    ui.label(&label);
                    crate::theme::meter(ui, rate as f32, None, 280.0, crate::theme::accent(ui));
                } else {
                    ui.weak(translations::text(locale, "Coverage rate unavailable"));
                }
            } else {
                let label = translations::text(locale, "Coverage unavailable");
                let reason = crate::records::display(&coverage["reason"]);
                if reason == "Unavailable" || reason.trim().is_empty() {
                    ui.weak(label);
                } else {
                    ui.weak(format!("{label} · {}", metric_display_value(&reason, locale)));
                }
            }
            let latency = &advisory["latency_ms"];
            if latency["available"] == true {
                let mut rows = Vec::new();
                for (label, key) in [
                    (translations::text(locale, "Mean latency"), "mean"),
                    (translations::text(locale, "Inference mean"), "inference_mean"),
                    (translations::text(locale, "Queue wait"), "queue_wait_mean"),
                ] {
                    if let Some(value) = numeric(&latency[key]).filter(|n| *n >= 0.0) {
                        rows.push((label.to_owned(), value));
                    } else {
                        ui.label(format!(
                            "{label}: {}",
                            metric_display_value(&crate::records::display(&latency[key]), locale)
                        ));
                    }
                }
                comparison_bars(ui, &rows, "ms");
                ui.small(format!(
                    "{}: {}",
                    translations::text(locale, "Samples"),
                    metric_display_value(&crate::records::display(&latency["samples"]), locale)
                ));
            } else {
                ui.weak(translations::text(locale, "Latency unavailable"));
            }
        },
    );
    if telemetry_gap(snapshot).is_some() || decisions.as_object().is_none_or(|rows| rows.is_empty()) {
        return;
    }
    section_card(
        ui,
        locale,
        "Typed decision categories",
        "Counts · baseline outcomes",
        |ui| {
            let Some(categories) = decisions["counts_by_category"].as_object() else {
                ui.weak(translations::text(locale, "Unavailable"));
                return;
            };
            if categories.is_empty() {
                ui.weak(translations::text(
                    locale,
                    "No category observations reported",
                ));
            }
            for (category, total) in categories.iter().take(100) {
                ui.horizontal_wrapped(|ui| {
                    ui.strong(category);
                    let color = crate::theme::accent(ui);
                    crate::theme::badge(ui, &crate::records::display(total), color);
                });
                let statuses = &advisory["counts_by_category_status"][category];
                let baseline = &advisory["baseline_by_category"][category];
                ui.horizontal_wrapped(|ui| {
                    for (label, value) in [
                        (
                            translations::text(locale, "Eligible"),
                            &advisory["eligible_by_category"][category],
                        ),
                        (
                            translations::text(locale, "Abstentions"),
                            &statuses["abstain"],
                        ),
                        (translations::text(locale, "Errors"), &statuses["error"]),
                        (translations::text(locale, "Skipped"), &statuses["skipped"]),
                        (
                            translations::text(locale, "Baseline matched"),
                            &baseline["matched"],
                        ),
                        (
                            translations::text(locale, "Baseline diverged"),
                            &baseline["diverged"],
                        ),
                    ] {
                        ui.small(format!(
                            "{}: {}",
                            translations::text(locale, label),
                            crate::records::display(value)
                        ));
                    }
                });
                ui.separator();
            }
            if categories.len() > 100 {
                ui.small(translations::text(
                    locale,
                    "Category preview limited to 100 categories",
                ));
            }
        },
    );
}

fn briefing_label(locale: crate::settings::Locale, key: &str) -> &str {
    let label = match key {
        "blocked" => "Blocked",
        "planned" => "Planned",
        "in_progress" => "In progress",
        "ready" => "Ready",
        "source_ready" => "Source ready",
        "done" | "completed" => "Completed",
        "cancelled" => "Cancelled",
        "total" => "Total",
        "active" => "Active",
        "paused" => "Paused",
        "draft" => "Draft",
        "archived" => "Archived",
        _ => return key,
    };
    translations::text(locale, label)
}

#[test]
fn briefing_labels_localize_known_states_without_rewriting_unrecognized_fields() {
    let cs = crate::settings::Locale::Czech;
    assert_eq!(briefing_label(cs, "source_ready"), "Připraveno ke kontrole");
    assert_eq!(briefing_label(cs, "active"), "Aktivní");
    assert_eq!(briefing_label(cs, "blocked"), "Blokováno");
    assert_eq!(briefing_label(cs, "future_state"), "future_state");
}

fn board_counts(summary: &serde_json::Map<String, Value>) -> Option<Vec<(&str, u64)>> {
    let total = summary.get("total")?.as_u64()?;
    let mut counts = Vec::new();
    let mut sum = 0u64;
    for (state, value) in summary {
        if state == "total" {
            continue;
        }
        let count = value.as_u64()?;
        if count > 0 {
            sum = sum.checked_add(count)?;
            counts.push((state.as_str(), count));
        }
    }
    (sum == total && total > 0 && counts.len() <= 40).then_some(counts)
}

#[test]
fn board_chart_requires_a_complete_breakdown() {
    let data = serde_json::json!({"total": 3, "done": 3, "blocked": 0});
    assert_eq!(board_counts(data.as_object().unwrap()), Some(vec![("done", 3)]));
    for data in [
        serde_json::json!({"total": 3, "done": 2}),
        serde_json::json!({"total": 3, "done": 3, "blocked": null}),
        serde_json::json!({"total": 3, "done": 3, "blocked": 1}),
    ] {
        assert!(board_counts(data.as_object().unwrap()).is_none());
    }
}

fn render_briefing(ui: &mut egui::Ui, snapshot: &Value, locale: crate::settings::Locale) {
    section_card(
        ui,
        locale,
        "Repository session briefing",
        "Active tasks are a bounded server preview, not the complete task inventory.",
        |ui| {
            if snapshot["partial"] == true {
                let warning = ui.visuals().warn_fg_color;
                crate::theme::badge(
                    ui,
                    translations::text(locale, "Server returned a partial briefing"),
                    warning,
                );
            }
            if let Some(warnings) = snapshot["warnings"].as_array() {
                for warning in warnings.iter().take(20) {
                    ui.label(crate::records::display(warning));
                }
            }
            crate::theme::section(ui, translations::text(locale, "Board summary"));
            if let Some(summary) = snapshot["board_summary"].as_object().filter(|s| !s.is_empty()) {
                if let Some(total) = summary.get("total") {
                    ui.strong(format!("{} · {}", briefing_label(locale, "total"), crate::records::display(total)));
                }
                if let Some(counts) = board_counts(summary) {
                    let parts: Vec<_> = counts.iter().enumerate().map(|(index, &(key, n))| {
                        let color = match key {
                            "done" | "completed" => crate::theme::accent(ui),
                            "blocked" => ui.visuals().warn_fg_color,
                            "in_progress" => crate::theme::series_color(ui, 2),
                            _ => crate::theme::series_color(ui, index + 3),
                        };
                        (briefing_label(locale, key), n, color)
                    }).collect();
                    let _ = crate::theme::distribution(ui, &parts, false);
                } else {
                    ui.horizontal_wrapped(|ui| {
                        for (key, value) in summary.iter()
                            .filter(|(k, v)| k.as_str() != "total" && v.as_u64() != Some(0)).take(40)
                        {
                            ui.label(format!("{} · {}", briefing_label(locale, key), crate::records::display(value)));
                        }
                    });
                }
                let empty: Vec<_> = summary.iter()
                    .filter(|(key, value)| key.as_str() != "total" && value.as_u64() == Some(0))
                    .map(|(key, _)| briefing_label(locale, key)).collect();
                if !empty.is_empty() {
                    ui.collapsing(translations::text(locale, "States with no tasks"), |ui| {
                        ui.label(empty.join(" · "));
                    });
                }
            } else {
                ui.weak(translations::text(locale, "Unavailable"));
            }
            ui.add_space(10.0);
            crate::theme::section(ui, translations::text(locale, "Plan preview"));
            if let Some(plans) = snapshot["plans"].as_array() {
                for plan in plans.iter().take(100) {
                    let state = crate::records::display(&plan["lifecycle"]);
                    let color = match state.as_str() {
                        "active" => crate::theme::accent(ui),
                        "paused" | "blocked" => ui.visuals().warn_fg_color,
                        _ => crate::theme::muted(ui),
                    };
                    let details = |ui: &mut egui::Ui| {
                        ui.add(egui::Label::new(egui::RichText::new(crate::records::display(&plan["title"])).strong()).wrap());
                        ui.small(crate::records::display(&plan["id"]));
                    };
                    if ui.available_width() >= 420.0 {
                        ui.horizontal_top(|ui| {
                            ui.vertical(|ui| {
                                ui.set_width(120.0);
                                crate::theme::badge(ui, briefing_label(locale, &state), color);
                            });
                            ui.vertical(details);
                        });
                    } else {
                        crate::theme::badge(ui, briefing_label(locale, &state), color);
                        details(ui);
                    }
                    ui.add_space(6.0);
                }
                if plans.len() > 100 {
                    ui.small(translations::text(locale, "Display limited to 100 plans"));
                }
                if plans.is_empty() {
                    ui.weak(translations::text(locale, "No plans returned"));
                }
            } else {
                ui.weak(translations::text(locale, "Unavailable"));
            }
        },
    );
}

fn render_training_pipeline(ui: &mut egui::Ui, snapshot: &Value, locale: crate::settings::Locale) {
    let czech = locale == crate::settings::Locale::Czech;
    let pipeline = &snapshot["model_training_pipeline"];
    let title = if czech { "Trénovací pipeline" } else { "Training pipeline" };
    let caption = if czech {
        "Příklady · fronta učitele · trénovací úlohy"
    } else {
        "Examples · teacher queue · training jobs"
    };
    section_card(ui, locale, title, caption, |ui| {
        let artifacts = &snapshot["decision_artifacts"];
        ui.small(if czech { "Připnuté Decision artefakty" } else { "Pinned Decision artifacts" });
        if artifacts["status"] == "available" {
            if let Some(revision) = artifacts["revision"].as_u64() {
                ui.label(format!("{}: {revision}", if czech { "Revize" } else { "Revision" }));
            }
            if let Some(roles) = artifacts["roles"].as_object() {
                if roles.is_empty() {
                    ui.label(if czech { "Žádné aktivované artefakty." } else { "No activated artifacts." });
                }
                for (role, record) in roles {
                    let integrity = match record["status"].as_str() {
                        Some("files_verified") => if czech { "Soubory ověřeny" } else { "Files verified" },
                        _ => if czech { "Neověřeno" } else { "Not verified" },
                    };
                    let digest = record["artifact_sha256"].as_str().unwrap_or("?");
                    let contract = record["contract_version"].as_str().unwrap_or("?");
                    ui.add(egui::Label::new(format!("{role} · {integrity} · {contract} · SHA-256 {digest}")).wrap());
                }
            }
            ui.small(if czech { "Integrita souborů neprokazuje běh inference." } else { "File integrity does not establish runtime execution." });
        } else {
            ui.label(if czech { "Stav artefaktů není ověřený." } else { "Artifact status not verified." });
        }
        if pipeline["storage_status"] != "available" {
            ui.label(if czech {
                "Stav pipeline není dostupný; počty nejsou ověřené."
            } else {
                "Pipeline status unavailable; counts are not verified."
            });
            return;
        }
        let count = |object: &Value, key: &str| {
            object[key]
                .as_u64()
                .map(|value| value.to_string())
                .unwrap_or_else(|| if czech { "Neověřeno" } else { "Not verified" }.to_owned())
        };
        ui.horizontal_wrapped(|ui| {
            for (label, value) in [
                (if czech { "Příklady" } else { "Examples" }, count(pipeline, "example_count")),
                (if czech { "Schválené" } else { "Approved" }, count(&pipeline["by_stage"], "approved")),
                (if czech { "Fronta učitele" } else { "Teacher queue" }, count(pipeline, "teacher_queue_count")),
                (if czech { "Trénovací úlohy" } else { "Training jobs" }, count(pipeline, "training_job_count")),
            ] {
                ui.label(format!("{label}: {value}"));
            }
        });
        let review = &pipeline["role_review"];
        ui.small(if czech { "Kontrola dat podle role" } else { "Data review by role" });
        if review["status"] == "available" {
            ui.horizontal_wrapped(|ui| {
                for (key, label) in [
                    ("decision", if czech { "Rozhodování" } else { "Decision" }),
                    ("embedding", if czech { "Embeddingy" } else { "Embeddings" }),
                    ("preprocessing", if czech { "Předzpracování" } else { "Preprocessing" }),
                ] {
                    let role = &review["roles"][key];
                    ui.label(format!("{label} · {}: {} · {}: {}",
                        if czech { "Schválené skupiny" } else { "Approved groups" },
                        count(role, "approved_groups"),
                        if czech { "Nesvázané příklady" } else { "Unbound examples" },
                        count(role, "unbound_approved_examples"),
                    ));
                }
            });
            ui.small(if czech { "Počty metadat neprokazují kvalifikaci modelu." } else { "Metadata counts do not establish model qualification." });
        } else {
            ui.label(if czech { "Kontrola rolí není ověřená." } else { "Role review not verified." });
        }
        let statuses = [
            ("queued", if czech { "Ve frontě" } else { "Queued" }),
            ("running", if czech { "Běží" } else { "Running" }),
            ("paused", if czech { "Pozastaveno" } else { "Paused" }),
            ("verified", if czech { "Ověřeno" } else { "Verified" }),
            ("abstained", if czech { "Zdrželo se" } else { "Abstained" }),
            ("failed", if czech { "Selhalo" } else { "Failed" }),
            ("complete", if czech { "Dokončeno" } else { "Complete" }),
            ("cancelled", if czech { "Zrušeno" } else { "Cancelled" }),
        ];
        ui.small(if czech { "Fronta učitele podle stavu" } else { "Teacher queue by status" });
        ui.horizontal_wrapped(|ui| {
            for (key, label) in statuses.iter().take(5) {
                ui.label(format!("{label}: {}", count(&pipeline["teacher_queue_by_status"], key)));
            }
        });
        ui.small(if czech { "Trénovací úlohy podle stavu" } else { "Training jobs by status" });
        ui.horizontal_wrapped(|ui| {
            for (key, label) in statuses.iter().filter(|(key, _)| !matches!(*key, "verified" | "abstained")) {
                ui.label(format!("{label}: {}", count(&pipeline["training_jobs_by_status"], key)));
            }
        });
        let route_status = match pipeline["teacher_route"]["status"].as_str() {
            Some("configured") => if czech { "nastavena" } else { "configured" },
            Some("disabled") => if czech { "vypnuta" } else { "disabled" },
            Some("missing") => if czech { "chybí" } else { "missing" },
            _ => if czech { "neznámý stav" } else { "unknown" },
        };
        let route_count = pipeline["teacher_route"]["tasks"].as_array().map_or(0, Vec::len);
        ui.label(if czech {
            format!("Routa učitele: {route_status} · úlohy: {route_count}")
        } else {
            format!("Teacher route: {route_status} · tasks: {route_count}")
        });
        let capture = &pipeline["capture_configuration"];
        let capture_enabled = capture["enabled"].as_bool().unwrap_or(false);
        let mode = capture["mode"].as_str().unwrap_or("unknown");
        ui.label(if czech {
            format!("Sběr: {} · režim: {mode} · osobní kořeny: {}",
                if capture_enabled { "zapnut" } else { "vypnut" },
                count(capture, "personal_root_count"))
        } else {
            format!("Capture: {} · mode: {mode} · personal roots: {}",
                if capture_enabled { "enabled" } else { "disabled" },
                count(capture, "personal_root_count"))
        });
    });
}

pub fn render(
    ui: &mut egui::Ui,
    view: &str,
    snapshot: &Value,
    selected_pricing_profile: &mut String,
    request_period: &mut String,
    locale: crate::settings::Locale,
) -> bool {
    let mut open_filtered_requests = false;
    if view == "Changes & commits" {
        if let Some(text) = change_draft_text(snapshot, locale) {
            section_card(
                ui,
                locale,
                if snapshot["summary_kind"] == "pr_draft" {
                    translations::text(locale, "Pull request draft")
                } else {
                    translations::text(locale, "Release notes draft")
                },
                translations::text(locale, "Advisory draft; review it before use"),
                |ui| {
                    ui.add(egui::Label::new(&text).wrap());
                    if ui
                        .button(translations::text(locale, "Copy displayed draft page"))
                        .clicked()
                    {
                        ui.ctx().copy_text(text.clone());
                    }
                },
            );
        }
    }
    if matches!(view, "Overview" | "Runtime health") {
        render_health_workload(ui, snapshot, view == "Overview", locale);
        open_filtered_requests = render_request_durations(ui, snapshot, request_period, locale);
        render_hardware(ui, snapshot, locale);
    }
    if view == "Overview" {
        render_training_pipeline(ui, snapshot, locale);
    }
    // The reservation endpoint can return only ownership, without host telemetry.
    if view == "Hardware" || (view == "GPU" && (
        snapshot["gpu"].is_object()
        || snapshot.get("hardware").unwrap_or(snapshot)["gpus"].is_array()
        || snapshot.get("hardware").unwrap_or(snapshot)["npus"].is_array()
    )) {
        render_hardware(ui, snapshot, locale);
    }
    if view == "GPU" {
        section_card(
            ui,
            locale,
            "External GPU reservation",
            "Reported ownership and release state",
            |ui| {
                for (index, line) in gpu_reservation_lines(&snapshot["gpu_reservation"], locale).into_iter().enumerate() {
                    if index == 0 {
                        crate::theme::badge(ui, &line, crate::theme::section_color(ui, 4));
                    } else {
                        ui.separator();
                        ui.add(egui::Label::new(line).wrap());
                    }
                }
            },
        );
    }
    if view == "Overview" {
        render_recent_patterns(ui, snapshot, locale, false);
        render_telemetry_breakdowns(ui, snapshot, locale);
        section_card(
            ui,
            locale,
            "Request telemetry",
            "Aggregate request performance",
            |ui| {
                ui.label(telemetry_line(snapshot, locale));
            },
        );
    }
    if matches!(
        view,
        "Overview" | "Runtime health" | "Models & search" | "Telemetry report"
    ) {
        let compact = ui.available_width() >= 840.0
            && (aggregate_stale(snapshot) || snapshot["observability"]["data_available"] != true)
            && snapshot["circuit_breakers"].as_object().is_none_or(|rows| rows.is_empty());
        if compact {
            ui.columns(2, |cells| {
                render_token_efficiency(&mut cells[0], snapshot, selected_pricing_profile, locale);
                render_circuit_breakers(&mut cells[1], snapshot, locale);
            });
        } else {
            render_token_efficiency(ui, snapshot, selected_pricing_profile, locale);
            render_circuit_breakers(ui, snapshot, locale);
        }
    }
    if view == "Scheduler queue" {
        let (pending_total, pending_detail) = workload_count_with_alias(
            snapshot,
            "pending_jobs_total",
            Some("queued"),
            "pending_jobs",
        )
        .map(|(count, total)| {
                    (
                        count.to_string(),
                        if total {
                            "Server total"
                        } else {
                            "Rows returned"
                        },
                    )
                })
                .unwrap_or_else(|| {
                    (
                        translations::text(locale, "Unavailable").into(),
                        "No current count",
                    )
                });
        metric_grid(
            ui,
            &[(
                "Pending total",
                pending_total,
                pending_detail,
            )],
            locale,
        );
        match snapshot["scheduler"]["pending_jobs_truncated"].as_bool() {
            Some(true) => {
                ui.small(translations::text(locale, "Pending rows truncated"));
            }
            Some(false) => {}
            None => {
                ui.small(translations::text(locale, "Pending row truncation unknown"));
            }
        }
    }
    if view == "Commands" {
        section_card(
            ui,
            locale,
            "Command runtime",
            "Execution, reuse and blocked commands",
            |ui| {
                if let Some(command) = snapshot
                    .pointer("/runtime_stats/commands")
                    .filter(|command| command.is_object())
                {
                    let values: Vec<_> = [
                        ("Active", "active_count"),
                        ("Executed", "executed"),
                        ("Cache hits", "hits"),
                        ("Cache misses", "misses"),
                        ("Coalesced waiters", "coalesced_waiters"),
                        ("Blocked", "blocked"),
                    ]
                    .into_iter()
                    .map(|(label, key)| {
                        (
                            label,
                            crate::records::display(&command[key]),
                            "Reported count",
                        )
                    })
                    .collect();
                    metric_grid(ui, &values, locale);
                    if let (Some(hits), Some(misses)) = (command["hits"].as_u64(), command["misses"].as_u64()) {
                        crate::theme::distribution_track(ui, &[
                            (translations::text(locale, "Cache hits"), hits, crate::theme::accent(ui)),
                            (translations::text(locale, "Cache misses"), misses, crate::theme::series_color(ui, 1)),
                        ]);
                    }
                    if let Some(reasons) = command["blocked_by_reason"].as_object() {
                        if !reasons.is_empty() {
                            crate::theme::section(
                                ui,
                                translations::text(locale, "Blocked by reason"),
                            );
                            let measured: Vec<_> = reasons
                                .iter()
                                .filter_map(|(reason, count)| {
                                    numeric(count)
                                        .filter(|value| *value >= 0.0)
                                        .map(|count| (reason.clone(), count))
                                })
                                .collect();
                            comparison_bars(ui, &measured, translations::text(locale, "commands"));
                            for (reason, count) in reasons
                                .iter()
                                .filter(|(_, count)| numeric(count).is_none_or(|value| value < 0.0))
                            {
                                ui.label(format!("{reason}: {count}"));
                            }
                        }
                    }
                } else {
                    for line in command_lines(snapshot, locale) {
                        ui.add(egui::Label::new(line).wrap());
                    }
                }
            },
        );
    }
    if view == "Process sessions" {
        ui.small(translations::text(
            locale,
            "An unclean exit means no clean shutdown was recorded; the cause is unknown.",
        ));
    }
    if view == "Resident inventory" {
        section_card(
            ui,
            locale,
            "Resident model inventory",
            "Models currently reported in memory",
            |ui| {
                let label = resident_inventory(snapshot);
                let color = if label == "Loaded" {
                    crate::theme::status_color(ui, Some(true))
                } else {
                    crate::theme::muted(ui)
                };
                crate::theme::badge(ui, translations::text(locale, label), color);
            },
        );
    }
    if view == "Projects" {
        render_projects(ui, snapshot, locale);
    }
    if matches!(
        view,
        "Model statistics"
            | "Agent statistics"
            | "Cache layers"
            | "Execution routes"
            | "Laya"
            | "Laya capture"
    ) {
        let obs = &snapshot["observability"];
        ui.horizontal_wrapped(|ui| {
            if let Some(reason) = telemetry_gap(snapshot) {
                crate::theme::badge(ui, translations::text(locale, reason), ui.visuals().warn_fg_color)
                    .on_hover_text(translations::text(
                        locale,
                        "Aggregate freshness or availability is not established. Retained rows are not current runtime evidence.",
                    ));
            }
            if view != "Model statistics" {
                ui.small(format!(
                    "{}: {}",
                    translations::text(locale, "Server metric scope"),
                    metric_display_value(&crate::records::display(&obs["scope"]), locale)
                ));
            }
        });
        ui.add_space(8.0);
        render_metric_comparison(ui, view, snapshot, locale);
    }
    if view == "Laya" {
        render_laya(ui, snapshot, locale);
    }
    if view == "Session briefing" {
        render_briefing(ui, snapshot, locale);
    }
    if view == "Agent event stream" {
        if let Some(controls) = snapshot["controls"].as_array() {
            for control in controls.iter().filter(|c| {
                matches!(
                    c["kind"].as_str(),
                    Some(
                        "retention_gap"
                            | "stream.gap"
                            | "cursor_reset"
                            | "replay_cursor_reset"
                            | "replay_limit"
                    )
                )
            }) {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    format!(
                        "{}: {}",
                        translations::text(locale, "Stream continuity"),
                        control
                    ),
                );
            }
        }
    }
    open_filtered_requests
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn comparison_count_rows_keep_values_and_bars_at_natural_height() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let mut chart_rect = egui::Rect::NOTHING;
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 300.0),
                )),
                ..Default::default()
            },
            |ui| {
                comparison_bars(ui, &[("generic".into(), 45.0)], "requests");
                chart_rect = ui.min_rect();
            },
        );
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let bounds = |text| {
            nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label() == Some(text) || node.value() == Some(text))
                        .then(|| node.bounds())
                        .flatten()
                })
                .unwrap_or_else(|| panic!("Missing count chart label {text:?}"))
        };
        let label_bounds = bounds("generic");
        let value_bounds = bounds("45 requests");
        assert!(
            (label_bounds.y0 - value_bounds.y0).abs() <= 2.0,
            "count should share the row top with its label: {label_bounds:?} {value_bounds:?}"
        );
        assert!(
            chart_rect.height() <= 70.0,
            "count bar should follow its label row at natural height, got {chart_rect:?}"
        );
    }

    #[test]
    fn project_progress_next_button_renders_later_projects() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO, egui::vec2(1200.0, 900.0),
        ));
        let snapshot = json!({
            "projects": (0..101).map(|i| json!({"root": format!("/projects/p{i:03}")}))
                .collect::<Vec<_>>()
        });
        let mut frame = |input| crate::run_ui_frame(&ctx, input, |root_ui| {
            egui::CentralPanel::default().show(root_ui, |ui| {
                render_projects(ui, &snapshot, crate::settings::Locale::English);
            });
        });
        let initial = frame(egui::RawInput { screen_rect, ..Default::default() });
        let nodes = initial.platform_output.accesskit_update.unwrap().nodes;
        let has_name = |nodes: &[(egui::accesskit::NodeId, egui::accesskit::Node)], name: &str| {
            nodes.iter().any(|(_, node)| node.label() == Some(name) || node.value() == Some(name))
        };
        assert!(has_name(&nodes, "p000"));
        assert!(!has_name(&nodes, "p100"));
        let bounds = nodes.iter().find_map(|(_, node)| {
            (node.role() == egui::accesskit::Role::Button && node.label() == Some("Next"))
                .then(|| node.bounds()).flatten()
        }).expect("next page button");
        let pos = egui::pos2(((bounds.x0 + bounds.x1) / 2.0) as f32,
                             ((bounds.y0 + bounds.y1) / 2.0) as f32);
        let pointer = |pressed| egui::Event::PointerButton {
            pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
        };
        let _ = frame(egui::RawInput {
            screen_rect, events: vec![egui::Event::PointerMoved(pos), pointer(true)], ..Default::default()
        });
        let next = frame(egui::RawInput {
            screen_rect, events: vec![egui::Event::PointerMoved(pos), pointer(false)], ..Default::default()
        });
        assert!(has_name(&next.platform_output.accesskit_update.unwrap().nodes, "p100"));
    }

    #[test]
    fn project_progress_pages_cover_every_project_and_clamp_after_refresh() {
        assert_eq!(project_progress_page(0, 9), (0, 1, 0..0));
        assert_eq!(project_progress_page(100, 1), (0, 1, 0..100));
        assert_eq!(project_progress_page(201, 1), (1, 3, 100..200));
        assert_eq!(project_progress_page(201, 99), (2, 3, 200..201));
        assert_eq!(project_progress_page(42, 2), (0, 1, 0..42));
    }

    #[test]
    fn project_display_name_uses_last_path_component() {
        assert_eq!(project_display_name(r"C:\work\repo\"), "repo");
        assert_eq!(project_display_name("/work/repo/"), "repo");
        assert_eq!(project_display_name("relative"), "relative");
    }

    #[test]
    fn realtime_watch_counts_registered_projects_not_index_only_workspaces() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let mut projects: Vec<Value> = (0..24)
            .map(|index| {
                json!({
                    "root": format!("/projects/{index}"),
                    "project": format!("project-{index}"),
                    "status":"ready"
                })
            })
            .collect();
        projects.push(json!({
            "registration_status":"unregistered",
            "files":869,
            "blocks":3236
        }));
        let snapshot = json!({
            "success":true,
            "hub_online":true,
            "preprocessing":{"projects":projects}
        });
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_realtime_watch_status(ui, &snapshot, crate::settings::Locale::English);
        });
        let labels: std::collections::HashSet<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();

        assert!(labels.contains("Registered projects (24)"));
        assert!(!labels.contains("Registered projects (25)"));
    }

    #[test]
    fn metric_translation_preserves_dynamic_values() {
        assert_eq!(
            metric_display_value("Live", crate::settings::Locale::Czech),
            "Aktivní"
        );
        assert_eq!(
            metric_display_value("qwen3-coder-30b", crate::settings::Locale::Czech),
            "qwen3-coder-30b"
        );
        assert_eq!(
            metric_display_value("queued", crate::settings::Locale::Czech),
            "queued"
        );
    }

    #[test]
    fn hardware_leads_with_detected_capacity_and_retains_missing_and_zero_measurements() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let mut width = 0.0;
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            ui.set_width(640.0);
            render_hardware(
                ui,
                &json!({"hardware": {
                "cpu":{"name":"Fixture CPU", "logical_cores":8},
                "ram":{"total_gb":16.0, "available_gb":16.0, "used_gb":0.0, "used_pct":0.0},
                "gpus":[], "npus":[]
                }}),
                crate::settings::Locale::English,
            );
            width = ui.min_rect().width();
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for expected in [
            "8 cores",
            "16.0 GB",
            "None detected",
            "Fixture CPU",
            "0.0%",
            "Unavailable",
            "Reported hardware details",
        ] {
            assert!(
                labels.contains(&expected),
                "Missing hardware evidence: {expected}"
            );
        }
        assert!(width <= 641.0, "Hardware overflowed to {width}");
    }

    #[test]
    fn notebook_hardware_keeps_engine_evidence_separate_from_npu_inventory() {
        let fixture = json!({
            "cpu": {"name": "Intel CPU", "logical_cores": 16},
            "ram": {"total_gb": 32.0, "available_gb": 16.0},
            "gpus": [{"name": "Intel Arc Graphics", "integrated": true, "shared_memory": true}],
            "gpu": {"available": true, "integrated": true, "live_metrics": false},
            "igpu_available": true, "igpu_utilization_pct": 0.0,
            "npus": [], "npu_available": true, "npu_utilization_pct": 37.5
        });
        for (locale, evidence, npu, igpu, stale_npu) in [
            (crate::settings::Locale::English,
             "NPU engine sample reported; device inventory unavailable",
             "NPU utilization: 37.5%", "Integrated GPU utilization: 0.0%",
             "NPU utilization: Stale"),
            (crate::settings::Locale::Czech,
             "Vzorek využití NPU nahlášen; inventář zařízení není dostupný",
             "Využití NPU: 37.5%", "Využití integrované GPU: 0.0%",
             "Využití NPU: Zastaralé"),
        ] {
            let lines = hardware_lines(&fixture, locale);
            assert!(lines.iter().any(|line| line == evidence));
            assert!(lines.iter().any(|line| line == npu));
            assert!(lines.iter().any(|line| line == igpu));
            assert!(!lines.iter().any(|line| line == translations::text(locale, "NPU inventory: None detected")));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                ui.set_width(640.0);
                render_hardware(ui, &fixture, locale);
            });
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update.nodes.iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value())).collect();
            for expected in [evidence, npu, igpu] {
                assert!(labels.contains(&expected), "Missing visible accelerator evidence: {expected}");
            }
            assert!(!labels.contains(&translations::text(locale, "No NPU detected.")));

            let mut stale = fixture.clone();
            stale["snapshot_stale"] = json!(true);
            let lines = hardware_lines(&stale, locale);
            assert!(lines.iter().any(|line| line == stale_npu));
            assert!(!lines.iter().any(|line| line == npu));
            assert!(!lines.iter().any(|line| line == igpu));
        }

        let locale = crate::settings::Locale::English;
        let mut no_counter = fixture.clone();
        no_counter["npu_utilization_pct"] = Value::Null;
        assert_eq!(empty_npu_inventory_label(&no_counter, locale), "NPU inventory: Unknown");
        no_counter["npu_available"] = json!(false);
        assert_eq!(empty_npu_inventory_label(&no_counter, locale), "NPU inventory: None detected");

        let mut listed = fixture.clone();
        listed["npus"] = json!([{"name":"Intel AI Boost", "runtime_available":false}]);
        let lines = hardware_lines(&listed, locale);
        assert!(lines.iter().any(|line| line == "NPU: Intel AI Boost · runtime unavailable"));
        assert!(!lines.iter().any(|line| line.contains("device inventory unavailable")));
        let legacy = json!({"hardware":{"npus":[]}});
        assert_eq!(empty_npu_inventory_label(&legacy, locale), "NPU inventory: None detected");
        assert!(accelerator_engine_line(&legacy, "npu_utilization_pct", "NPU utilization", locale).is_none());
    }

    #[test]
    fn live_chart_does_not_present_a_previous_value_as_the_latest_missing_sample() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_live_series(
                ui,
                "Queue wait",
                &[Some(12.0), None],
                crate::theme::accent(ui),
                crate::settings::Locale::English,
            );
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Unavailable"));
        assert!(labels
            .iter()
            .any(|label| label.contains("Latest sample missing · last reported 12.0")));
        assert!(!labels.contains(&"12"));
    }

    #[test]
    fn latency_summary_uses_only_loaded_valid_samples_for_its_median() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_request_durations(
                ui,
                &json!({"observability":{"recent_http":[
                    {"duration_ms":30.0}, {"duration_ms":0.0}, {"duration_ms":20.0},
                    {"duration_ms":10.0}, {"duration_ms":-100.0}, {}
                ]}}),
                &mut String::new(),
                crate::settings::Locale::English,
            );
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"15.0 ms"));
        assert!(labels.contains(&"30.0 ms"));
        assert!(labels
            .iter()
            .any(|label| label.contains("4 loaded samples")
                && label.contains("bounded server response")));
    }

    #[test]
    fn route_chart_labels_preserve_backend_group_dimensions() {
        let first =
            json!({"route":"local", "task_type":"review", "complexity":"simple", "calls":4});
        let second =
            json!({"route":"local", "task_type":"review", "complexity":"involved", "calls":9});
        assert_eq!(
            metric_group_label("Execution routes", &first, "route"),
            Some("local · review · simple".into())
        );
        assert_eq!(
            metric_group_label("Execution routes", &second, "route"),
            Some("local · review · involved".into())
        );
        assert_eq!(
            metric_group_label("Execution routes", &json!({"route":"local"}), "route"),
            Some("local · Unavailable · Unavailable".into())
        );
        assert_eq!(
            metric_group_label("Model statistics", &json!({"model":"qwen"}), "model"),
            Some("qwen".into())
        );
    }

    #[test]
    fn current_token_efficiency_exposes_estimation_method() {
        let snapshot = json!({"observability": {
            "data_available": true,
            "active_pricing_profile":"test",
            "pricing_profiles":{"test":{"name":"Test profile","input":2.0,"output":8.0,"cache_read":0.8}},
            "cloud_usage_scenario": {
                "kind": "discovery_heuristic_v1",
                "interpretation": "modeled_not_measured",
                "status": "available",
                "estimated_tokens": {"repository_slice": 600,"agent_output":250,"cache_read":120},
                "recorded_accounting":{"status":"available","interpretation":"recorded_accounting_estimate","estimated_tokens":{"input":-100,"output":-20}},
                "delta_convention": "positive_is_modeled_savings",
                "assumptions": {"repository_slice_tokens_per_event": 600},
                "pricing": {"profile": "Test profile"}
            }
        }});
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_token_efficiency(
                ui,
                &snapshot,
                &mut "test".to_owned(),
                crate::settings::Locale::English,
            );
        });
        let painted: Vec<_> = output
            .shapes
            .iter()
            .filter_map(|clipped| match &clipped.shape {
                egui::Shape::Text(text) => Some(text.galley.text().to_owned()),
                _ => None,
            })
            .collect();
        assert!(painted.iter().any(|text| text.contains("Cost estimate (USD)")));
        assert!(painted.iter().any(|text| text.contains("-0.0004 .. +0.0029 USD")));
        assert!(painted.iter().any(|text| text == "Conservative"));
        assert!(painted.iter().any(|text| text == "Modeled"));
        assert!(painted.iter().any(|text| text == "Total change"));
        assert!(painted.iter().any(|text| text == "Input"));
        assert!(painted.iter().any(|text| text == "Output"));
        assert!(painted.iter().any(|text| text == "Cache reads"));
        assert!(painted.iter().any(|text| text == "-100"));
        assert!(painted.iter().any(|text| text == "Unknown"));
        assert!(painted
            .iter()
            .any(|text| text.contains("Repository input per event: 600")));
        assert!(!painted
            .iter()
            .any(|text| text.contains("repository_slice_tokens_per_event")));
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"How the modeled scenario is built"));
        assert!(labels
            .iter()
            .any(|label| label.contains("Net estimates subtract")));
        assert!(labels.contains(&"Cost estimate (USD)"));
        assert!(labels.contains(&"Strict input/output subtotal excludes cache; realistic adds modeled cache."));
        assert!(labels.iter().any(|label| label.contains("-0.0004 .. +0.0029 USD")));
        assert!(labels.contains(&"Conservative"));
        assert!(labels.contains(&"Modeled"));
        assert!(labels.contains(&"Total change"));
        assert!(labels.contains(&"Input"));
        assert!(labels.contains(&"Output"));
        assert!(labels.contains(&"Cache reads"));
        assert!(labels.contains(&"-100"));
        assert!(labels.contains(&"-20"));
        assert!(labels.contains(&"+500"));
        assert!(labels.contains(&"+230"));
        assert!(labels.contains(&"+120"));
        assert!(labels.contains(&"Unknown"));
        assert!(labels.contains(&"Conservative cache is unknown; modeled cache reads are estimates."));
        assert!(labels.iter().any(|label| label.contains("not billed savings")));
        assert!(labels.contains(&"Scenario assumptions"));
        assert!(labels
            .iter()
            .any(|label| label.contains("Repository input per event: 600")));
    }

    #[test]
    fn incomplete_selected_profile_does_not_use_backend_rates() {
        let obs = json!({
            "pricing_profiles": {"incomplete": {"input": 1.0, "output": 2.0}},
            "cloud_usage_scenario": {
                "pricing": {"input_usd_per_million": 3.0, "output_usd_per_million": 4.0, "cache_read_usd_per_million": 0.5},
                "estimated_tokens": {"repository_slice": 100, "agent_output": 50, "cache_read": 10},
                "recorded_accounting": {"status": "available", "estimated_tokens": {"input": 100, "output": 20}}
            }
        });
        let selected = selected_token_efficiency(&obs, "incomplete").unwrap();
        assert_eq!(selected.strict_cost_usd, None);
        assert_eq!(selected.realistic_cost_usd, None);
        let missing = selected_token_efficiency(&obs, "removed-profile").unwrap();
        assert_eq!(missing.strict_cost_usd, None);
        assert_eq!(missing.realistic_cost_usd, None);
        assert!(selected_token_efficiency(&obs, "").unwrap().strict_cost_usd.is_some());
    }

    #[test]
    fn token_efficiency_uses_selected_rates_and_keeps_partial_data_unknown() {
        let obs = json!({
            "pricing_profiles":{
                "first":{"input":2.0,"output":8.0,"cache_read":0.8},
                "second":{"input":4.0,"output":16.0,"cache_read":1.6}
            },
            "cloud_usage_scenario": {
                "estimated_tokens":{"repository_slice":600,"agent_output":250,"cache_read":120},
                "recorded_accounting":{"status":"available","interpretation":"recorded_accounting_estimate","estimated_tokens":{"input":-100,"output":-20}}
            }
        });
        let first = selected_token_efficiency(&obs, "first").unwrap();
        let second = selected_token_efficiency(&obs, "second").unwrap();
        assert_eq!(first.strict_cost_usd, Some(-0.00036));
        assert_eq!(second.strict_cost_usd, Some(-0.00072));
        assert!((first.realistic_cost_usd.unwrap() - 0.002936).abs() < 1e-12);
        assert!((second.realistic_cost_usd.unwrap() - 0.005872).abs() < 1e-12);
        assert_eq!(first.strict_total, Some(-120.0));
        assert_eq!(first.realistic_total, Some(850.0));

        let partial = token_efficiency_breakdown(
            &json!({"recorded_accounting":{"status":"unavailable","interpretation":"recorded_accounting_estimate","estimated_tokens":{"input":0,"output":0}},"estimated_tokens":{"cache_read":0}}),
            Some([2.0, 8.0, 0.8]),
        );
        assert_eq!(partial.strict_input, None);
        assert_eq!(partial.strict_output, None);
        assert_eq!(partial.strict_cost_usd, None);
        assert_eq!(partial.realistic_input, None);
        assert_eq!(partial.realistic_output, None);
        assert_eq!(partial.realistic_cache_read, Some(0.0));
        assert_eq!(partial.realistic_total, None);

        let missing_cache = token_efficiency_breakdown(
            &json!({"recorded_accounting":{"status":"available","interpretation":"recorded_accounting_estimate","estimated_tokens":{"input":-100,"output":-20}},"estimated_tokens":{"repository_slice":600,"agent_output":250}}),
            Some([2.0, 8.0, 0.8]),
        );
        assert_eq!(missing_cache.realistic_cache_read, None);
        assert_eq!(missing_cache.realistic_total, None);
        assert_eq!(missing_cache.realistic_cost_usd, None);
    }

    #[test]
    fn token_efficiency_render_recomputes_cost_when_selected_profile_changes() {
        let snapshot = json!({"observability":{
            "data_available":true,
            "active_pricing_profile":"first",
            "pricing_profiles":{
                "first":{"name":"First","input":1.0,"output":2.0,"cache_read":0.5},
                "second":{"name":"Second","input":2.0,"output":4.0,"cache_read":1.0}
            },
            "cloud_usage_scenario":{
                "interpretation":"modeled_not_measured",
                "status":"available",
                "estimated_tokens":{"repository_slice":600,"agent_output":250,"cache_read":120},
                "recorded_accounting":{"status":"available","interpretation":"recorded_accounting_estimate","estimated_tokens":{"input":-100,"output":-20}},
                "assumptions":{},
                "pricing":{"profile":"Server rate","input_usd_per_million":5.0,"output_usd_per_million":10.0,"cache_read_usd_per_million":2.0}
            }
        }});
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let mut selected = "first".to_owned();
        let render_outputs = |selected: &mut String| {
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                render_token_efficiency(ui, &snapshot, selected, crate::settings::Locale::English);
            });
            let labels = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .map(str::to_owned)
                .collect::<Vec<_>>();
            let painted = output
                .shapes
                .iter()
                .filter_map(|clipped| match &clipped.shape {
                    egui::Shape::Text(text) => Some(text.galley.text().to_owned()),
                    _ => None,
                })
                .collect::<Vec<_>>();
            (labels, painted)
        };
        let (first_labels, first_painted) = render_outputs(&mut selected);
        assert!(first_labels.iter().any(|label| label.contains("Pricing profile")));
        assert!(first_painted.iter().any(|text| text.contains("-0.0001 .. +0.0010 USD")));
        selected = "second".to_owned();
        let (second_labels, second_painted) = render_outputs(&mut selected);
        assert!(second_labels.iter().any(|label| label.contains("Pricing profile")));
        assert!(second_painted.iter().any(|text| text.contains("-0.0003 .. +0.0020 USD")));
        assert!(!first_painted.iter().any(|text| text.contains("-0.0003 .. +0.0020 USD")));
        selected.clear();
        let (_, backend_painted) = render_outputs(&mut selected);
        assert!(selected.is_empty(), "Rendering must not overwrite the backend preference");
        assert!(backend_painted.iter().any(|text| text.contains("Server rate")));
        assert!(backend_painted.iter().any(|text| text.contains("-0.0007 .. +0.0050 USD")));
    }

    #[test]
    fn token_efficiency_labels_have_czech_translations() {
        for (key, expected) in [
            ("Pricing profile", "Cenový profil"),
            ("Conservative", "Konzervativní"),
            ("Modeled", "Modelovaný"),
            ("Total change", "Celková změna"),
            ("Input", "Vstup"),
            ("Output", "Výstup"),
            ("Cache reads", "Čtení z cache"),
            ("Conservative cache is unknown; modeled cache reads are estimates.", "Konzervativní hodnota cache není známa; modelované čtení z cache je odhad."),
            ("Cost estimate (USD)", "Odhad nákladů (USD)"),
            ("Strict input/output subtotal excludes cache; realistic adds modeled cache.", "Přísný mezisoučet vstupu a výstupu vynechává cache; realistický odhad přidává modelovanou cache."),
            ("Token delta estimate (strict → realistic)", "Odhad změny tokenů (přísný → realistický)"),
            ("Strict cache is unknown", "Přísný údaj o mezipaměti není znám"),
            ("Repository input per event", "Vstup z repozitáře na událost"),
            ("Additional output per event", "Dodatečný výstup na událost"),
            ("Cache read per event", "Čtení z cache na událost"),
            ("Estimated calls per session", "Odhad volání za relaci"),
            ("No scenario assumptions reported", "Předpoklady scénáře nebyly uvedeny"),
            ("Strict input token change", "Konzervativní změna vstupních tokenů"),
            ("Strict output token change", "Konzervativní změna výstupních tokenů"),
            ("Strict cache read token change", "Konzervativní změna tokenů čtených z cache"),
            ("Realistic input token change", "Realistická změna vstupních tokenů"),
            ("Realistic output token change", "Realistická změna výstupních tokenů"),
            ("Realistic cache read token change", "Realistická změna tokenů čtených z cache"),
            ("Positive token and cost deltas mean modeled savings; negative values mean modeled overhead. Scenario deltas are heuristic, not billed savings.", "Kladné změny tokenů a nákladů znamenají modelovanou úsporu; záporné značí modelovanou režii. Jde o heuristiku, nikoli fakturované úspory."),
        ] {
            assert_eq!(translations::text(crate::settings::Locale::Czech, key), expected);
        }
        assert_eq!(signed_metric(None, crate::settings::Locale::Czech), "Neznámé");
        assert_eq!(
            scenario_assumption_summary(
                &json!({"repository_slice_tokens_per_event":600,"agent_output_tokens_per_event":250}),
                crate::settings::Locale::Czech,
            ),
            "Vstup z repozitáře na událost: 600 · Dodatečný výstup na událost: 250"
        );
    }

    #[test]
    fn stale_cached_aggregates_are_labelled_and_excluded_from_live_charts() {
        let current = json!({"observability": {
            "data_available":true, "scope":"process",
            "cohorts":{"agent_http":{"events":5,"p95_duration_ms":4}},
            "avg_queue_wait_ms":0, "wait_count":0, "gross_cloud_tokens_avoided_est":999999,
            "by_model":[{"model":"stale-model-must-not-be-charted","calls":2}]
        }});
        for pointer in [
            "/summary_cache_stale",
            "/snapshot_stale",
            "/observability/summary_cache_stale",
            "/observability/stale",
        ] {
            let mut stale = current.clone();
            if let Some(key) = pointer.strip_prefix("/observability/") {
                stale["observability"][key] = json!(true);
            } else {
                stale[pointer.trim_start_matches('/')] = json!(true);
            }
            let mut samples = Vec::new();
            observe_live_telemetry(&mut samples, &current);
            assert_eq!(samples.len(), 1);
            assert_eq!(
                samples[0].queue_ms, None,
                "Missing queue samples must not become a zero-wait trend"
            );
            observe_live_telemetry(&mut samples, &stale);
            assert!(
                samples.is_empty(),
                "Stale marker {pointer} must clear live samples"
            );
            assert_eq!(
                telemetry_line(&stale, crate::settings::Locale::English),
                "Telemetry stale"
            );
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                render_token_efficiency(
                    ui,
                    &stale,
                    &mut String::new(),
                    crate::settings::Locale::English,
                );
                render_metric_comparison(
                    ui,
                    "Model statistics",
                    &stale,
                    crate::settings::Locale::English,
                );
            });
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&"Token estimates are stale"));
            assert!(labels.contains(&"Aggregate is stale"));
            assert!(!labels
                .iter()
                .any(|label| label.contains("stale-model-must-not-be-charted")));
        }
    }

    #[test]
    fn visual_series_retains_gaps_and_measured_zero() {
        assert_eq!(
            measured_series(&[
                Some(0.0),
                None,
                Some(f64::NAN),
                Some(f64::INFINITY),
                Some(-1.0),
                Some(12.0),
            ]),
            vec![Some(0.0), None, None, None, None, Some(12.0)]
        );
        assert_eq!(percentage(&json!(0)), Some(0.0));
        assert_eq!(percentage(&json!(100)), Some(1.0));
        assert_eq!(percentage(&Value::Null), None);
        assert_eq!(percentage(&json!(101)), None);
        assert_eq!(percentage(&json!(-1)), None);
    }

    #[test]
    fn model_attempt_chart_requires_observed_positive_integer_attempts() {
        let rows = vec![
            json!({
                "model":"observed", "inference_attempts":3,
                "inference_attempts_status":"observed", "calls":8
            }),
            json!({
                "model":"cache-only", "inference_attempts":0,
                "inference_attempts_status":"unknown", "calls":5
            }),
            json!({"model":"missing","calls":2}),
            json!({
                "model":"zero", "inference_attempts":0,
                "inference_attempts_status":"observed", "calls":1
            }),
            json!({
                "model":"fractional", "inference_attempts":1.5,
                "inference_attempts_status":"observed", "calls":1
            }),
        ];
        let (attempts, unknown) =
            model_inference_attempt_series("Model statistics", "model", &rows);
        assert_eq!(attempts, vec![("observed".to_owned(), 3.0)]);
        assert_eq!(unknown, 4);
        let (cache_only_attempts, cache_only_unknown) =
            model_inference_attempt_series("Model statistics", "model", &[rows[1].clone()]);
        assert!(cache_only_attempts.is_empty());
        assert_eq!(cache_only_unknown, 1);
    }

    #[test]
    fn model_attempt_chart_limits_ten_observed_models_and_retains_unknown_count() {
        let mut rows: Vec<_> = (0..10)
            .map(|index| {
                json!({
                    "model":format!("model-{index}"),
                    "inference_attempts":index + 1,
                    "inference_attempts_status":"observed"
                })
            })
            .collect();
        rows.push(json!({
            "model":"unmeasured",
            "inference_attempts":0,
            "inference_attempts_status":"unknown"
        }));
        let (attempts, unknown) =
            model_inference_attempt_series("Model statistics", "model", &rows);
        let (shown, total) = top_comparison_series(attempts);
        assert_eq!(shown.len(), 8);
        assert_eq!(total, 10);
        assert_eq!(shown.first().map(|(_, value)| *value), Some(10.0));
        assert_eq!(unknown, 1);
    }

    #[test]
    fn runtime_summary_primary_metrics_are_visible_without_expanding_sections() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let snapshot = json!({
            "hub_online": true,
            "scheduler": {"queued":9, "pending_jobs":[{}], "pending_jobs_truncated":true,
                "inflight":7, "inflight_jobs":[{}]},
            "observability": {"active_requests": [{}, {}], "data_available": true,
                "recent_http": [{"duration_ms": 12}], "scope": "process"},
            "async_jobs": {"counts": {"running": 1}},
            "work_orchestrator": {"states": {"queued": 2}}
        });
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 2000.0),
                )),
                ..Default::default()
            },
            |ui| {
                render(
                    ui,
                    "Runtime health",
                    &snapshot,
                    &mut String::new(),
                    &mut String::new(),
                    crate::settings::Locale::English,
                );
            },
        );
        let update = output.platform_output.accesskit_update.unwrap();
        for expected in [
            "Hub health",
            "Queued jobs",
            "Running jobs",
            "9",
            "7",
            "Server total",
            "Active async jobs",
            "Recent request durations",
            "Open filtered Requests",
        ] {
            assert!(
                update
                    .nodes
                    .iter()
                    .any(|(_, node)| node.label() == Some(expected)
                        || node.value() == Some(expected)),
                "Missing primary content {expected}"
            );
        }
        assert!(
            !update
                .nodes
                .iter()
                .any(|(_, node)| node.label().or_else(|| node.value()) == Some("Rows returned")),
            "Both scheduler counts must use the numeric producer totals, not row-count fallbacks"
        );
    }

    #[test]
    fn scheduler_queue_shows_server_total_or_explicit_row_fallback() {
        for (scheduler, expected_count, expected_detail, expected_truncation) in [
            (
                json!({"queued":9,"pending_jobs":[{}],"pending_jobs_truncated":true}),
                "9",
                "Server total",
                Some("Pending rows truncated"),
            ),
            (
                json!({"queued":9,"pending_jobs":[{}],"pending_jobs_truncated":false}),
                "9",
                "Server total",
                None,
            ),
            (
                json!({"pending_jobs":[{}]}),
                "1",
                "Rows returned",
                Some("Pending row truncation unknown"),
            ),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            crate::theme::install(&ctx);
            let snapshot = json!({"hub_online":true,"scheduler":scheduler});
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    render(
                        ui,
                        "Scheduler queue",
                        &snapshot,
                        &mut String::new(),
                        &mut String::new(),
                        crate::settings::Locale::English,
                    );
                },
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for expected in ["Pending total", expected_count, expected_detail] {
                assert!(
                    nodes.iter().any(|(_, node)| {
                        node.label() == Some(expected) || node.value() == Some(expected)
                    }),
                    "Missing scheduler queue metric {expected}"
                );
            }
            for note in [
                Some("Pending rows truncated"),
                Some("Pending row truncation unknown"),
            ] {
                let present = nodes.iter().any(|(_, node)| {
                    node.label() == note || node.value() == note
                });
                if note == expected_truncation {
                    assert!(present, "Missing truncation state {note:?}");
                } else {
                    assert!(!present, "Unexpected truncation state {note:?}");
                }
            }
        }
    }

    #[test]
    fn stale_and_missing_health_are_not_healthy() {
        assert_eq!(
            health(&json!({}), crate::settings::Locale::English).0,
            "Unverified"
        );
        assert_eq!(
            health(
                &json!({"hub_online":true,"snapshot_stale":true}),
                crate::settings::Locale::English
            )
            .0,
            "Unverified"
        );
        assert_eq!(
            health(
                &json!({"hub_online":true,"dependency_status":{"scheduler":{"degraded":true}}}),
                crate::settings::Locale::English
            )
            .0,
            "Attention"
        );
    }
    #[test]
    fn measured_zero_is_distinct_from_missing() {
        assert_eq!(project_progress(&json!({})), None);
        assert_eq!(
            project_progress(&json!({"overall_progress_pct":0})),
            Some(0.0)
        );
        assert_eq!(count(Some(&json!(0))), Some(0));
        assert_eq!(count(None), None);
    }
    #[test]
    fn workload_totals_preserve_unknown_and_prefer_server_totals() {
        assert_eq!(
            workload_count(&json!({}), "inflight", "inflight_jobs"),
            None
        );
        assert_eq!(
            workload_count(
                &json!({"scheduler":{"inflight":0,"inflight_jobs":[]}}),
                "inflight",
                "inflight_jobs"
            ),
            Some((0, true))
        );
        assert_eq!(
            workload_count(
                &json!({"scheduler":{"inflight_jobs":[{},{}]}}),
                "inflight",
                "inflight_jobs"
            ),
            Some((2, false)),
            "A row-only fallback stays explicitly distinct from a server total"
        );
        assert_eq!(
            workload_count(&json!({}), "pending_jobs_total", "pending_jobs"),
            None
        );
        assert_eq!(
            workload_count(
                &json!({"scheduler":{"pending_jobs_total":12,"pending_jobs":[{},{}]}}),
                "pending_jobs_total",
                "pending_jobs"
            ),
            Some((12, true))
        );
        assert_eq!(
            workload_count(
                &json!({"scheduler":{"inflight":7,"inflight_jobs":[{}]}}),
                "inflight",
                "inflight_jobs"
            ),
            Some((7, true)),
            "The authoritative scheduler scalar wins over truncated job rows"
        );
        assert_eq!(
            workload_count_with_alias(
                &json!({"scheduler":{"queued":9,"pending_jobs":[{}]}}),
                "pending_jobs_total",
                Some("queued"),
                "pending_jobs"
            ),
            Some((9, true)),
            "The scheduler queued scalar stays authoritative if total alias is absent"
        );
    }
    #[test]
    fn active_workload_counts_distinguish_missing_zero_and_active_states() {
        assert_eq!(
            active_count(&json!({}), "/async_jobs/counts", &["queued", "running"]),
            MetricCount::Unavailable
        );
        assert_eq!(
            active_count(
                &json!({"async_jobs":{"counts":{"done":4,"failed":2}}}),
                "/async_jobs/counts",
                &["queued", "running"]
            ),
            MetricCount::Value(0)
        );
        assert_eq!(
            active_count(
                &json!({"work_orchestrator":{"states":{"queued":2,"executing":3,"complete":9,"failed":4}}}),
                "/work_orchestrator/states",
                &[
                    "queued",
                    "planning",
                    "executing",
                    "integrating",
                    "verifying"
                ]
            ),
            MetricCount::Value(5)
        );
        assert_eq!(
            active_count(
                &json!({"async_jobs":{"counts":{"running":"unknown"}}}),
                "/async_jobs/counts",
                &["queued", "running"]
            ),
            MetricCount::Unknown
        );
        assert_eq!(
            active_count(
                &json!({"async_jobs":{"counts":{"done":12},"counts_truncated":true}}),
                "/async_jobs/counts",
                &["queued", "running"]
            ),
            MetricCount::Unknown
        );
        assert!(metric_stale(
            &json!({"dependency_status":{"async_jobs":{"stale":true}}}),
            "async_jobs"
        ));
    }
    #[test]
    fn request_telemetry_preserves_disabled_unavailable_stale_and_measured_values() {
        assert_eq!(
            telemetry_line(&json!({}), crate::settings::Locale::English),
            "Telemetry unavailable"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":false}}),
                crate::settings::Locale::English
            ),
            "Telemetry disabled"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"mode":"full","data_available":false}}),
                crate::settings::Locale::English
            ),
            "Telemetry unavailable"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"stale":true,"data_available":true}}),
                crate::settings::Locale::English
            ),
            "Telemetry stale"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"mode":"minimal","requests_total":9,"errors_total":2}}),
                crate::settings::Locale::English
            ),
            "Process totals: 9 requests · 2 errors"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"mode":"full","data_available":true,"failures":3,"failure_rate":0.15,"p95_duration_ms":42.0,"avg_queue_wait_ms":7.0,"scope":"process"}}),
                crate::settings::Locale::English
            ),
            "Failures: 3 · failure rate: 15.0% · p95: 42.0 ms · avg queue wait: 7.0 ms · process scope"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"mode":"full","data_available":true,"failures":3,"failure_rate":1.5,"p95_duration_ms":-2.0,"avg_queue_wait_ms":7.0,"scope":"process"}}),
                crate::settings::Locale::English
            ),
            "Failures: 3 · failure rate: Unknown · p95: Unknown · avg queue wait: 7.0 ms · process scope"
        );
    }
    #[test]
    fn hardware_summary_preserves_capacity_and_unknown_or_stale_utilization() {
        let lines = hardware_lines(
            &json!({
                "hardware": {"cpu": {"name": "CPU", "logical_cores": 16},
                             "ram": {"total_gb": 32.0, "available_gb": 12.5},
                             "gpus": [{"name": "GPU", "vram_mb": 8192}]},
                "vram_balancer": {"available": true, "telemetry_stale": true}
            }),
            crate::settings::Locale::English,
        );
        assert_eq!(
            lines[0],
            "CPU: CPU · 16 logical cores · utilization Unavailable"
        );
        assert_eq!(
            lines[1],
            "RAM: 32.0 GB total · 12.5 GB available at detection · estimated use Unavailable"
        );
        assert_eq!(
            lines[2],
            "GPU: GPU · 8192 MB dedicated VRAM · utilization Unavailable"
        );
        assert_eq!(lines[3], "NPU inventory: Unknown");
        assert_eq!(lines[4], "Accelerator memory telemetry: Stale");
        assert_eq!(
            hardware_lines(&json!({}), crate::settings::Locale::English)[2],
            "GPU inventory: Unknown"
        );
        assert_eq!(
            hardware_lines(
                &json!({"hardware":{"gpus":[{"name":"iGPU","integrated":true,"unified_memory_mb":16384}]}}),
                crate::settings::Locale::English
            )[2],
            "GPU: iGPU · 16384 MB shared/unified memory · utilization Unavailable"
        );
        assert_eq!(
            hardware_lines(
                &json!({"hardware":{"npus":[{"name":"NPU","runtime_available":true}]}}),
                crate::settings::Locale::English
            )[3],
            "NPU: NPU · runtime available"
        );
        let zeros = hardware_lines(
            &json!({
                "hardware": {"ram": {"total_gb": 0.0, "available_gb": 0.0},
                             "gpus": [{"name": "GPU", "vram_mb": 0}]}
            }),
            crate::settings::Locale::English,
        );
        assert!(zeros[1].starts_with("RAM: Unknown GB total · Unknown GB available"));
        assert_eq!(
            zeros[2],
            "GPU: GPU · Unknown MB dedicated VRAM · utilization Unavailable"
        );
        let system = hardware_lines(
            &json!({
                "cpu": {"name": "System CPU", "logical_cores": 8},
                "cpu_utilization_pct": 45.2,
                "ram": {"total_gb": 16.0, "available_gb": 8.0, "used_gb": 8.0, "used_pct": 50.0},
                "gpus": [{"name": "Detected GPU", "vram_mb": 8192}],
                "gpu": {"available": true, "live_metrics": true, "gpu_name": "Measured GPU",
                        "gpu_utilization_pct": 75.0, "vram_used_mb": 4096,
                        "vram_total_mb": 8192, "vram_used_pct": 50.0,
                        "integrated": false, "telemetry_stale": false},
                "npus": [{"name": "NPU"}], "npu_utilization_pct": 12.0
            }),
            crate::settings::Locale::English,
        );
        assert_eq!(
            system[0],
            "CPU: System CPU · 8 logical cores · utilization 45.2%"
        );
        assert_eq!(
            system[1],
            "RAM: 16.0 GB total · 8.0 GB available at detection · estimated use 8.0 GB (50.0%)"
        );
        assert!(system[2].starts_with("GPU: Detected GPU · 8192 MB dedicated VRAM"));
        assert_eq!(
            system[3],
            "Current GPU sample: Measured GPU · utilization 75.0%"
        );
        assert!(system[4].starts_with("NPU: NPU"));
        assert_eq!(system[5], "NPU utilization: 12.0%");
        assert_eq!(
            system[6],
            "Dedicated VRAM: 4096 / 8192 MB used · utilization 50.0%"
        );
        assert_eq!(
            gpu_utilization(
                &json!({"gpu_utilization_pct": 75.0, "live_metrics": false}),
                crate::settings::Locale::English
            ),
            "Unavailable"
        );
        assert_eq!(
            gpu_utilization(
                &json!({"gpu_utilization_pct": 75.0, "telemetry_stale": true}),
                crate::settings::Locale::English
            ),
            "Stale"
        );
        assert_eq!(
            accelerator_memory_line(
                &json!({"gpu":{"available":false,"live_metrics":false}}),
                crate::settings::Locale::English
            ),
            "Accelerator memory telemetry: Unavailable"
        );
        assert_eq!(
            accelerator_memory_line(
                &json!({"vram_balancer": {
                    "available": true, "telemetry_stale": false,
                    "vram_used_mb": null, "vram_total_mb": 16384,
                    "policy_measurement_basis": "shared_unified_observed",
                    "policy_pressure_pct": 25.0, "policy_pressure_is_derived": true
                }}),
                crate::settings::Locale::English
            ),
            "Shared or unified memory: Unavailable / 16384 MB used · utilization Unknown · policy pressure 25.0% (derived)"
        );
        assert_eq!(
            accelerator_memory_line(
                &json!({"vram_balancer": {
                    "available": true, "telemetry_stale": false,
                    "vram_used_mb": 2048, "vram_total_mb": 8192, "vram_used_pct": 25.0,
                    "policy_measurement_basis": "dedicated_observed",
                    "policy_pressure_pct": 30.0, "policy_pressure_is_derived": false
                }}),
                crate::settings::Locale::English
            ),
            "Dedicated VRAM: 2048 / 8192 MB used · utilization 25.0% · policy pressure 30.0% (measured)"
        );
    }
    #[test]
    fn raw_gpu_memory_distinguishes_adapter_inventory_from_measured_pools() {
        let locale = crate::settings::Locale::English;
        let wmi = json!({"gpu":{"available":true,"live_metrics":true,"integrated":false,
            "reported_adapter_memory_mb":0.0,"vram_used_mb":0.0,"vram_total_mb":4096.0,
            "gpu_utilization_pct":12.0}});
        assert_eq!(accelerator_memory_line(&wmi, locale),
            "GPU telemetry: inventory only; live memory use unavailable");
        assert_eq!(gpu_utilization(&wmi["gpu"], locale), "12.0%");
        let nv = json!({"gpu":{"available":true,"vram_used_mb":0.0,"vram_total_mb":4096.0,
            "vram_used_pct":0.0}});
        assert!(accelerator_memory_line(&nv, locale).starts_with("Dedicated VRAM: 0"));
        let shared = json!({"gpu":{"available":true,"live_metrics":false,"shared_memory":true,
            "reported_adapter_memory_mb":1024.0,"vram_total_mb":0.0,"vram_used_mb":0.0,
            "unified_memory_mb":16384.0,"unified_memory_used_mb":2048.0,"unified_memory_used_pct":12.5}});
        let line = accelerator_memory_line(&shared, locale);
        assert!(line.starts_with("Shared or unified memory: 2048"));
        assert!(line.contains("16384") && line.contains("12.5%"));
    }

    #[test]
    fn inventory_does_not_invent_empty_or_loaded() {
        assert_eq!(resident_inventory(&json!({})), "Unknown");
        assert_eq!(
            resident_inventory(&json!({"loaded_models":[]})),
            "None loaded"
        );
        assert_eq!(
            resident_inventory(&json!({"loaded_models":["model"],"snapshot_stale":true})),
            "Stale"
        );
    }
    #[test]
    fn chart_excludes_missing_and_invalid_samples() {
        assert_eq!(
            recent_durations(
                &json!({"observability":{"recent_http":[{"duration_ms":0.25},{},{"duration_ms":-1},{"duration_ms":"unknown"}]}}),
                "",
                0.0
            ),
            vec![0.25]
        );
    }

    #[test]
    fn duration_chart_filters_loaded_samples_by_selected_time_window() {
        let now = 1_800_000_000.0;
        let snapshot = json!({"observability":{"recent_http":[
            {"duration_ms":20.0,"created_at":now-30.0},
            {"duration_ms":40.0,"created_at":now-3_601.0},
            {"duration_ms":100.0,"created_at":now-432_000.0},
            {"duration_ms":200.0,"created_at":now-2_678_400.0},
            {"duration_ms":999.0}
        ]}});
        assert_eq!(recent_durations(&snapshot, "3600", now), vec![20.0]);
        assert_eq!(
            recent_durations(&snapshot, "604800", now),
            vec![20.0, 40.0, 100.0]
        );
        assert_eq!(
            recent_durations(&snapshot, "", now),
            vec![20.0, 40.0, 100.0, 200.0, 999.0]
        );
    }

    #[test]
    fn live_telemetry_distinguishes_unmeasured_p95_from_a_measured_zero() {
        let mut samples = Vec::new();
        for (events, expected) in [(0, None), (1, Some(0.0))] {
            observe_live_telemetry(
                &mut samples,
                &json!({"observability":{
                    "data_available":true,
                    "scope":"process",
                    "cohorts":{"agent_http":{"events":events,"p95_duration_ms":0.0}}
                }}),
            );
            let sample = samples.last().expect("HTTP event count is available");
            assert_eq!(sample.requests, Some(events));
            assert_eq!(sample.p95_ms, expected);
        }
    }

    #[test]
    fn live_telemetry_uses_only_measured_queue_wait() {
        let mut samples = Vec::new();
        for (wire, expected) in [
            (Value::Null, None),
            (json!(0.0), Some(0.0)),
            (json!(50.0), Some(50.0)),
        ] {
            observe_live_telemetry(
                &mut samples,
                &json!({"observability":{
                    "data_available":true,"scope":"process","cohorts":{"agent_http":{"events":1}},
                    "avg_measured_queue_wait_ms":wire,"avg_queue_wait_ms":400.0,"wait_count":7,
                    "queue":{"events":25,"avg_age_ms":63.0}
                }}),
            );
            assert_eq!(samples.last().unwrap().queue_ms, expected);
        }
    }

    #[test]
    fn live_telemetry_samples_are_bounded_scoped_and_cleared_when_stale() {
        let mut samples = Vec::new();
        for events in 0..31 {
            observe_live_telemetry(
                &mut samples,
                &json!({"observability":{
                    "data_available":true,"scope":"process","stale":false,
                    "cohorts":{"agent_http":{"events":events,"p95_duration_ms":15.0}},
                    "avg_queue_wait_ms":4.0,"wait_count":1
                }}),
            );
        }
        assert_eq!(samples.len(), 30);
        assert_eq!(samples[0].requests, Some(1));
        assert_eq!(samples[29].p95_ms, Some(15.0));

        observe_live_telemetry(
            &mut samples,
            &json!({"observability":{
                "data_available":true,"scope":"window","stale":false,
                "cohorts":{"agent_http":{"events":3,"p95_duration_ms":20.0}},
                "avg_queue_wait_ms":5.0,"wait_count":2
            }}),
        );
        assert_eq!(samples.len(), 1);
        assert_eq!(samples[0].scope, "window");

        observe_live_telemetry(
            &mut samples,
            &json!({"observability":{
                "data_available":true,"scope":"window","stale":true,
                "cohorts":{"agent_http":{"events":4,"p95_duration_ms":22.0}},
                "avg_queue_wait_ms":6.0,"wait_count":3
            }}),
        );
        assert!(samples.is_empty());
    }

    #[test]
    fn live_telemetry_clears_previous_scope_without_a_new_sample() {
        let mut samples = Vec::new();
        observe_live_telemetry(&mut samples, &json!({"observability":{
            "scope":"process","data_available":true,"cohorts":{"agent_http":{"events":2}}
        }}));
        assert_eq!(samples.len(), 1);
        observe_live_telemetry(&mut samples, &json!({"observability":{
            "scope":"retained","data_available":true
        }}));
        assert!(samples.is_empty());
    }

    #[test]
    fn live_telemetry_chart_labels_session_scope_and_unknown_metrics() {
        let samples = [LiveTelemetrySample {
            scope: "process".into(),
            observed_at_s: 1,
            requests: Some(42),
            p95_ms: None,
            queue_ms: Some(5.0),
        }];
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_live_telemetry(ui, &samples, true, crate::settings::Locale::English);
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashSet<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels
            .iter()
            .any(|label| label.contains("current app session only")));
        assert!(labels
            .iter()
            .any(|label| label.contains("HTTP p95 latency (ms): unavailable")));
        assert!(labels
            .iter()
            .any(|label| label.contains("last reported 42.0")));
    }

    #[test]
    fn realtime_watch_status_renders_health_and_keeps_missing_metrics_unavailable() {
        let snapshot = json!({
            "success": true, "hub_online": true, "ollama_online": true,
            "scheduler": {"active_model": "qwen-local", "queued": 2, "inflight": 1},
            "observability": {"active_request_count": 4},
            "preprocessing": {"paused": true, "steps": 9, "errors": 0, "yields": 1}
        });
        for (locale, expected_paused, expected_ollama, expected_missing, expected_errors, expected_hub) in [
            (
                crate::settings::Locale::English,
                "Preprocessing paused: Yes",
                "Ollama: Yes",
                "Background queue: —",
                "Preprocessing errors: 0",
                "Hub: Live",
            ),
            (
                crate::settings::Locale::Czech,
                "Předzpracování pozastaveno: Ano",
                "Ollama: Ano",
                "Fronta na pozadí: —",
                "Chyby předzpracování: 0",
                "Hub: Aktivní",
            ),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 800.0));
            let frame = |events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(screen),
                        events,
                        ..Default::default()
                    },
                    |ui| render_realtime_watch_status(ui, &snapshot, locale),
                )
            };
            let _ = frame(vec![]);
            let collapsed = frame(vec![]);
            let tree = collapsed.platform_output.accesskit_update.unwrap();
            let labels: std::collections::HashSet<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect();
            let primary = labels
                .iter()
                .find(|label| {
                    label.contains("Active requests") || label.contains("Aktivní požadavky")
                })
                .expect("Primary execution, queue and model summary");
            for expected in ["qwen-local", "4", "2", "1"] {
                assert!(primary.contains(expected), "missing {expected:?} in {primary:?}");
            }
            assert!(labels.contains(expected_hub));
            assert!(labels.contains(translations::text(locale, "Additional statistics")));
            assert!(!labels.iter().any(|label| label.starts_with("Ollama:")));
            assert!(!labels.iter().any(|label| label.contains("Background queue")));

            let disclosure_bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label().or_else(|| node.value()).is_some_and(|label| {
                        label == translations::text(locale, "Additional statistics")
                    })
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Additional statistics disclosure");
            let position = egui::pos2(
                ((disclosure_bounds.x0 + disclosure_bounds.x1) / 2.0) as f32,
                ((disclosure_bounds.y0 + disclosure_bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(vec![
                    egui::Event::PointerMoved(position),
                    egui::Event::PointerButton {
                        pos: position,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ]);
            }
            let expanded = frame(vec![]);
            let expanded_labels: std::collections::HashSet<_> = expanded
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect();
            let mut expected_statistics = vec![
                expected_ollama.to_owned(),
                expected_paused.to_owned(),
                expected_missing.to_owned(),
                expected_errors.to_owned(),
            ];
            for (label, value) in [
                ("Active model", "qwen-local"),
                ("Queue", "2"),
                ("Inflight", "1"),
                ("Supervisor", "—"),
                ("Supervisor restarts", "—"),
                ("Cache hits", "—"),
                ("Fallbacks", "—"),
                ("Net cloud token delta", "—"),
                ("Agent protocol tokens", "—"),
                ("Preprocessing steps", "9"),
                ("Preprocessing yields", "1"),
            ] {
                expected_statistics.push(format!(
                    "{}: {value}",
                    translations::text(locale, label)
                ));
            }
            for expected in expected_statistics {
                assert!(
                    expanded_labels.contains(expected.as_str()),
                    "missing {expected:?} in {expanded_labels:?}"
                );
            }
        }
        let stale = json!({
            "success": true,
            "observability": {"enabled": true, "data_available": true, "stale": true}
        });
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_realtime_watch_status(ui, &stale, crate::settings::Locale::English);
        });
        let labels: std::collections::HashSet<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.contains("Observability: Stale; displayed values are last reported"));
    }

    #[test]
    fn realtime_watch_unavailable_state_uses_selected_locale() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let snapshot = json!({"success": false});
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_realtime_watch_status(ui, &snapshot, crate::settings::Locale::Czech);
        });
        let labels: std::collections::HashSet<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.contains("Živý stav služby není dostupný."));
        assert!(labels.contains("Obnovte data pro načtení nejnovějšího stavu služby."));
        assert!(!labels.contains("Live service status unavailable."));
    }

    #[test]
    fn gpu_reservation_status_keeps_unknown_and_owner_evidence_visible() {
        assert_eq!(
            gpu_reservation_lines(&json!({"success": false}), crate::settings::Locale::English),
            ["GPU reservation status unavailable"]
        );
        let lines = gpu_reservation_lines(
            &json!({
                "success": true, "state": "unknown", "reservation_present": true,
                "manual_intervention_required": true, "reason_code": "reservation_fence_unreadable"
            }),
            crate::settings::Locale::English,
        );
        assert!(lines.iter().any(|line| line == "State: unknown"));
        assert!(lines
            .iter()
            .any(|line| line == "Manual intervention required"));
        assert!(lines
            .iter()
            .any(|line| line == "Reason: reservation_fence_unreadable"));
        let active = gpu_reservation_lines(
            &json!({
                "success": true, "state": "reserved", "owner": "benchmark:123",
                "generation": "gen_1", "expires_at": 1234.0
            }),
            crate::settings::Locale::English,
        );
        assert!(active.iter().any(|line| line == "Owner: benchmark:123"));
        assert!(active.iter().any(|line| line == "Generation: gen_1"));
        assert!(active.iter().any(|line| line.starts_with("Expires at: ")));

        let pending = gpu_reservation_lines(&json!({
            "success": true, "state": "active", "recovery_pending": true,
            "manual_intervention_required": false,
            "reason_code": "expired_internal_fence_waiting_capacity_lease"
        }), crate::settings::Locale::English);
        assert!(pending.iter().any(|line| line == "Reason: Waiting for the local runtime to release its GPU memory"));
        assert!(!pending.iter().any(|line| line == "Manual intervention required"));
    }

    #[test]
    fn gpu_view_renders_the_canonical_reservation_status() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let snapshot = json!({
            "hardware": {"gpus": []},
            "gpu_reservation": {
                "success": true, "state": "reserved", "owner": "benchmark:123",
                "generation": "gen_1", "expires_at": 1234.0
            }
        });
        let mut profile = String::new();
        let mut period = String::new();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            let _ = render(
                ui,
                "GPU",
                &snapshot,
                &mut profile,
                &mut period,
                crate::settings::Locale::English,
            );
        });
        let labels: std::collections::HashSet<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.contains("External GPU reservation"));
        assert!(labels.contains("State: reserved"));
        assert!(labels.contains("Owner: benchmark:123"));
        assert!(labels.contains("Generation: gen_1"));
        assert!(labels.iter().any(|label| label.starts_with("Expires at: ")));
    }

    #[test]
    fn telemetry_breakdowns_expose_metrics_and_unavailable_states() {
        let snapshot = json!({"observability": {"data_available": true,
            "http_tail_latency": {"by_action": [{"action":"/api/test","events":2,"p50_duration_ms":1,"p95_duration_ms":5,"p99_duration_ms":7,"failures":0}]},
            "agent_slo": [{"agent":"codex","events":3,"p50_duration_ms":2,"p95_duration_ms":6,"p99_duration_ms":8}],
            "provider_token_usage": [
                {"action":"<path>","task_type":"review","model":"m","caller_route":"/api/reason","caller_route_status":"linked","input_tokens":11,"cache_read_tokens":0,"output_tokens":4},
                {"action":"<path>","task_type":"reasoning","model":"m","caller_route":"","caller_route_status":"redacted","input_tokens":3,"cache_read_tokens":0,"output_tokens":1}
            ]
        }});
        let labels = |snapshot: &Value, locale| {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                render_telemetry_breakdowns(ui, snapshot, locale);
            });
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>()
        };
        let actual = labels(&snapshot, crate::settings::Locale::English);
        assert!(
            actual
                .iter()
                .any(|line| line.contains("/api/test") && line.contains("p95: 5")),
            "{actual:?}"
        );
        assert!(
            actual.iter().any(|line| {
                line.contains("Action: Action redacted")
                    && line.contains("Caller route: /api/reason")
            }),
            "{actual:?}"
        );
        assert!(
            actual
                .iter()
                .any(|line| line.contains("Caller route: Caller route redacted")),
            "{actual:?}"
        );
        assert!(
            actual
                .iter()
                .any(|line| line.contains("codex") && line.contains("p99: 8")),
            "{actual:?}"
        );
        assert!(
            actual.iter().any(|line| line.contains("review")
                && line.contains("Input: 11")
                && line.contains("Cache read: 0")),
            "{actual:?}"
        );
        let localized = labels(&snapshot, crate::settings::Locale::Czech);
        assert!(
            localized.iter().any(|line| {
                line.contains("Akce: Akce je skrytá") && line.contains("Trasa volání: /api/reason")
            }),
            "{localized:?}"
        );
        assert!(
            localized
                .iter()
                .any(|line| line.contains("Trasa volání: Trasa volání je skrytá")),
            "{localized:?}"
        );
        let unavailable = labels(
            &json!({"observability":{"data_available":false}}),
            crate::settings::Locale::English,
        );
        assert!(
            unavailable
                .iter()
                .filter(|line| *line == "Telemetry unavailable")
                .count()
                >= 3
        );
        let stale = labels(
            &json!({"observability":{"data_available":true,"stale":true,"agent_slo":[]}}),
            crate::settings::Locale::English,
        );
        assert!(stale.iter().any(|line| line == "Stale · last reported"));
    }

    #[test]
    fn recent_pattern_projection_preserves_known_units_and_unknown_values() {
        assert_eq!(recent_pattern_value("inference_failure_rate", Some(0.125), None, None).as_deref(), Some("12.5%"));
        assert_eq!(recent_pattern_value("low_cache_hit_rate", Some(0.0), None, None).as_deref(), Some("0.0%"));
        assert_eq!(recent_pattern_value("queue_wait", None, Some(750.0), None).as_deref(), Some("750 ms"));
        assert_eq!(recent_pattern_value("frequent_ollama_retries", None, None, Some(12)).as_deref(), Some("12"));
        assert_eq!(recent_pattern_label("frequent_ollama_retries"), "Inference retry count");
        assert_eq!(recent_pattern_value("inference_failure_rate", Some(4.0), None, None), None);
        assert_eq!(recent_pattern_value("inference_failure_rate", Some(f64::NAN), None, None), None);
        assert_eq!(recent_pattern_value("queue_wait", None, Some(-1.0), None), None);
        assert_eq!(recent_pattern_value("frequent_ollama_retries", Some(0.0), None, None), None);
        assert_eq!(recent_pattern_value("future_signal", Some(0.0), Some(750.0), Some(5)), None);
    }

    #[test]
    fn overview_exposes_recent_patterns_and_distinguishes_unavailable() {
        let cases = [
            (json!({"observability":{"data_available":true,"hotspots":[{"type":"reliability","signal":"inference_failure_rate","value":1.0}]}}), "Inference failure rate", Some("100.0%")),
            (json!({"observability":{"data_available":true,"hotspots":[]}}), "No patterns reported in available telemetry", None),
            (json!({"observability":{"data_available":false,"hotspots":[]}}), "Patterns unavailable", None),
            (json!({"observability":{"enabled":false,"data_available":true,"hotspots":[{"signal":"queue_wait","value_ms":750}]}}), "Telemetry disabled", None),
            (json!({"observability":{"data_available":true}}), "Patterns unavailable", None),
            (json!({"observability":{"data_available":true,"stale":true,"hotspots":[{"type":"efficiency","signal":"low_cache_hit_rate","value":0}]}}), "Patterns are stale; refresh before acting", Some("0.0%")),
            (json!({"snapshot_cached":true,"hub_online":true,"observability":{"data_available":true,"hotspots":[{"signal":"inference_failure_rate","value":1.0}]}}), "Patterns are stale; refresh before acting", Some("100.0%")),
            (json!({"dependency_status":{"telemetry.summary":{"degraded":true}},"observability":{"data_available":true,"hotspots":[{"signal":"inference_failure_rate","value":1.0}]}}), "Patterns unavailable", None),
            (json!({"snapshot_warming":true,"observability":{"data_available":true,"hotspots":[]}}), "Patterns unavailable", None),
            (json!({"dependency_status":{"telemetry.summary":{"stale":true}},"observability":{"data_available":true,"hotspots":[]}}), "No patterns in last report", None),
            (json!({"observability":{"data_available":true,"hotspots":[{"signal":"inference_failure_rate","value":4.0}]}}), "Inference failure rate", Some("Unknown")),
            (json!({"observability":{"data_available":true,"hotspots":[{"signal":"future_signal","value":0}]}}), "Other reported pattern", Some("Unknown")),
        ];
        for (snapshot, expected, value) in cases {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                render_recent_patterns(ui, &snapshot, crate::settings::Locale::English, false);
            });
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect();
            assert!(labels.iter().any(|label| label == expected), "{labels:?}");
            if let Some(value) = value {
                assert!(labels.iter().any(|label| label == value), "{labels:?}");
            } else {
                assert!(!labels.iter().any(|label| label == "0.0%" || label == "100.0%"), "{labels:?}");
            }
            assert!(!labels.iter().any(|label| label.contains("inference_failure_rate") || label.contains("future_signal")), "Raw internal identifiers must not leak into display labels: {labels:?}");
        }
    }

    #[test]
    fn overview_duration_controls_expose_period_and_filtered_request_drilldown() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(1400.0, 1600.0),
        ));
        let snapshot = json!({"observability":{"recent_http":[{"duration_ms":12.0}]}});
        let mut profile = String::new();
        let mut period = "604800".to_owned();
        let mut initial = egui::RawInput {
            screen_rect,
            ..Default::default()
        };
        initial.focused = true;
        let output = crate::run_ui_frame(&ctx, initial, |root_ui| {
            egui::CentralPanel::default().show(root_ui, |ui| {
                let _ = render(
                    ui,
                    "Overview",
                    &snapshot,
                    &mut profile,
                    &mut period,
                    crate::settings::Locale::English,
                );
            });
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashSet<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value().map(str::to_owned))
            .collect();
        assert!(labels.contains("Request period"));
        let button = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Open filtered Requests"))
                .then(|| node.bounds().unwrap())
            })
            .expect("filtered Requests drilldown should be accessible");
        let pos = egui::pos2(
            ((button.x0 + button.x1) / 2.0) as f32,
            ((button.y0 + button.y1) / 2.0) as f32,
        );
        let pointer = |pressed| egui::Event::PointerButton {
            pos,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: egui::Modifiers::NONE,
        };
        let down = egui::RawInput {
            screen_rect,
            events: vec![egui::Event::PointerMoved(pos), pointer(true)],
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, down, |root_ui| {
            egui::CentralPanel::default().show(root_ui, |ui| {
                let _ = render(
                    ui,
                    "Overview",
                    &snapshot,
                    &mut profile,
                    &mut period,
                    crate::settings::Locale::English,
                );
            });
        });
        let up = egui::RawInput {
            screen_rect,
            events: vec![egui::Event::PointerMoved(pos), pointer(false)],
            ..Default::default()
        };
        let mut open_requests = false;
        let _ = crate::run_ui_frame(&ctx, up, |root_ui| {
            egui::CentralPanel::default().show(root_ui, |ui| {
                open_requests = render(
                    ui,
                    "Overview",
                    &snapshot,
                    &mut profile,
                    &mut period,
                    crate::settings::Locale::English,
                );
            });
        });
        assert!(
            open_requests,
            "button click requests filtered Requests view"
        );
    }

    #[test]
    fn change_draft_text_labels_scope_and_omitted_groups() {
        let snapshot = json!({
            "summary_kind": "pr_draft",
            "draft_summary": {
                "title": "Changes in committed revision range",
                "items": [{
                    "group": "Billing",
                    "description": "Updates invoice handling",
                    "suggested_heading": "feat: update invoices"
                }],
                "remaining_groups": 2,
                "verification": "Not assessed for the compared commit range.",
                "advisory_only": true
            }
        });

        let text = change_draft_text(&snapshot, crate::settings::Locale::English).unwrap();

        assert!(text.contains("Pull request draft"));
        assert!(text.contains("Billing: Updates invoice handling"));
        assert!(text.contains("2 more groups are not shown on this page"));
        assert!(text.contains("Not assessed for the compared commit range."));
        assert!(text.contains("Advisory PR draft; review before use."));
    }

    #[test]
    fn change_draft_text_localizes_pr_and_release_advisories() {
        for (kind, expected) in [
            (
                "pr_draft",
                "Orientační návrh PR; před použitím jej zkontrolujte.",
            ),
            (
                "release_draft",
                "Orientační návrh vydání; před použitím jej zkontrolujte.",
            ),
        ] {
            let snapshot = json!({
                "summary_kind": kind,
                "draft_summary": {"title":"Draft", "items":[], "advisory_only":true}
            });
            let text = change_draft_text(&snapshot, crate::settings::Locale::Czech).unwrap();
            assert!(text.contains(expected));
            assert!(!text.contains("Advisory"));
        }
    }

    #[test]
    fn laya_summary_renders_reported_runtime_and_explicit_missing_metrics() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let snapshot = json!({
            "features":{"laya":true},
            "laya":{"enabled":true},
            "laya_runtime":{
                "available":true,
                "runtime_verification":"verified",
                "model_configuration":"laya-local",
                "inflight":1,
                "idle_unload_seconds":600
            },
            "observability":{
                "data_available":true,
                "scope":"process",
                "laya_decisions":{
                    "records":2,
                    "invalid_records":0,
                    "by_mode":{"advisory":{
                        "records":2,
                        "uncalibrated_estimates":1,
                        "coverage":{
                            "available":true,
                            "rate":0.5,
                            "recorded_decisions":1,
                            "eligible_decisions":2
                        },
                        "latency_ms":{"available":false}
                    }}
                }
            }
        });
        let mut profile = String::new();
        let mut period = "Since restart".to_owned();
        let output = crate::run_ui_frame(&ctx, Default::default(), |root_ui| {
            egui::CentralPanel::default().show(root_ui, |ui| {
                let _ = render(
                    ui,
                    "Laya",
                    &snapshot,
                    &mut profile,
                    &mut period,
                    crate::settings::Locale::English,
                );
            });
        });
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for expected in [
            "Laya advisory runtime",
            "Resident",
            "Verification: Verified",
            "Model configuration: laya-local",
            "Recorded decisions",
            "Invalid records",
            "Coverage: 50.0% (1 / 2 eligible decisions)",
            "Latency unavailable",
            "Server metric scope: process",
        ] {
            assert!(
                labels.contains(&expected),
                "Missing {expected} in {labels:?}"
            );
        }
        assert!(
            !labels.iter().any(|label| label.starts_with("Runtime:")),
            "runtime state should not be repeated beside its badge: {labels:?}"
        );
        assert!(
            labels.contains(&"0"),
            "Reported zero invalid records must remain visible"
        );
    }

    #[test]
    fn laya_unverified_configuration_is_localized_without_repeating_disabled_state() {
        for (locale, disabled, verification, configuration, scope) in [
            (
                crate::settings::Locale::English,
                "Disabled",
                "Verification: Not verified",
                "Model configuration: Configured, not verified",
                "Server metric scope: process",
            ),
            (
                crate::settings::Locale::Czech,
                "Vypnuto",
                "Ověření: Neověřeno",
                "Konfigurace modelu: Nastaveno, neověřeno",
                "Rozsah metrik serveru: process",
            ),
        ] {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            crate::theme::install(&ctx);
            let snapshot = json!({
                "features":{"laya":false},
                "laya":{"enabled":false},
                "laya_runtime":{
                    "available":false,
                    "runtime_verification":"NOT_VERIFIED",
                    "model_configuration":"configured_unverified"
                },
                "observability":{
                    "data_available":true,
                    "scope":"process",
                    "laya_decisions":{"by_mode":{"advisory":{
                        "coverage":{"available":false,"reason":"not_recorded"},
                        "latency_ms":{"available":false}
                    }}}
                }
            });
            let output = crate::run_ui_frame(&ctx, Default::default(), |root_ui| {
                egui::CentralPanel::default().show(root_ui, |ui| {
                    render(
                        ui,
                        "Laya",
                        &snapshot,
                        &mut String::new(),
                        &mut String::new(),
                        locale,
                    );
                });
            });
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            for expected in [disabled, verification, configuration, scope] {
                assert!(
                    labels.contains(&expected),
                    "Missing {expected} for {locale:?}: {labels:?}"
                );
            }
            assert_eq!(
                tree.nodes
                    .iter()
                    .filter(|(_, node)| node.role() != egui::accesskit::Role::TextRun)
                    .filter(|(_, node)| {
                        node.label() == Some(disabled) || node.value() == Some(disabled)
                    })
                    .count(),
                1,
                "disabled state should appear once: {labels:?}"
            );
            for raw in ["NOT_VERIFIED", "configured_unverified", "Runtime: Disabled"] {
                assert!(
                    !labels.iter().any(|label| label.contains(raw)),
                    "raw or duplicate state {raw:?}: {labels:?}"
                );
            }
        }
        assert_eq!(
            laya_runtime_value(
                crate::settings::Locale::English,
                "runtime_verification",
                &Value::Null,
            ),
            "Unavailable"
        );
        assert_eq!(
            laya_runtime_value(
                crate::settings::Locale::English,
                "model_configuration",
                &json!("future_configuration"),
            ),
            "future_configuration"
        );
    }

    #[test]
    fn command_summary_shows_bounded_metadata_and_hides_raw_command() {
        let lines = command_lines(
            &json!({"commands":{
                "enabled":true,"executed":4,"blocked":2,
                "active":[{"execution_id":"e1","class":"test","age_ms":12,"command":"secret --token abc"}],
                "blocked_by_reason":{"policy":2}
            }}),
            crate::settings::Locale::English,
        );
        assert_eq!(lines.len(), 4);
        assert!(lines[0].contains("executed: 4"));
        assert!(lines[1].contains("Active executions: 1"));
        assert!(lines[2].contains("e1 · test · 12 ms"));
        assert!(lines[3].contains("policy: 2"));
        assert!(!lines
            .iter()
            .any(|line| line.contains("secret") || line.contains("abc")));
        assert_eq!(
            command_lines(&json!({}), crate::settings::Locale::English),
            vec!["Command broker details unavailable"]
        );
    }
}
