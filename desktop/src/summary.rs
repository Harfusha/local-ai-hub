//! Native operator summary. Do not convert unknown or stale observations to zero.
use eframe::egui;
use serde_json::Value;

/// Summary metrics share the same geometry across operational views. Values stay
/// explicit about missing evidence; a missing counter never produces a zero bar.
fn metric_grid(ui: &mut egui::Ui, values: &[(&str, String, &str)]) {
    let columns = if ui.available_width() >= 780.0 {
        4
    } else if ui.available_width() >= 450.0 {
        2
    } else {
        1
    };
    for row in values.chunks(columns) {
        ui.columns(columns.min(row.len()), |columns| {
            for (ui, (label, value, detail)) in columns.iter_mut().zip(row) {
                ui.scope(|ui| {
                    ui.spacing_mut().item_spacing.y = 5.0;
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(*label)
                                .size(12.0)
                                .color(crate::theme::muted(ui)),
                        )
                        .wrap(),
                    );
                    let unavailable = matches!(value.as_str(), "Unavailable" | "Unknown" | "Stale");
                    ui.add(
                        egui::Label::new(
                            crate::theme::title(value, if unavailable { 20.0 } else { 28.0 })
                                .color(if unavailable {
                                    crate::theme::muted(ui)
                                } else {
                                    ui.visuals().text_color()
                                }),
                        )
                        .truncate(),
                    )
                    .on_hover_text(value);
                    if !detail.is_empty() {
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(*detail)
                                    .size(11.0)
                                    .color(crate::theme::muted(ui)),
                            )
                            .wrap(),
                        );
                    }
                });
            }
        });
        ui.add_space(14.0);
    }
}

fn section_card(
    ui: &mut egui::Ui,
    title: &str,
    subtitle: &str,
    content: impl FnOnce(&mut egui::Ui),
) {
    crate::theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        crate::theme::section_heading(ui, title, subtitle);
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
    let signed = rows.iter().any(|(_, value)| *value < 0.0);
    for (label, value) in rows.iter().filter(|(_, value)| value.is_finite()) {
        ui.horizontal_top(|ui| {
            let value_width = (ui.available_width() * 0.25).clamp(72.0, 124.0);
            let label_width =
                (ui.available_width() - value_width - ui.spacing().item_spacing.x).max(1.0);
            ui.allocate_ui_with_layout(
                egui::vec2(label_width, 0.0),
                egui::Layout::top_down(egui::Align::Min),
                |ui| {
                    ui.set_width(label_width);
                    ui.add(egui::Label::new(crate::theme::title(label, 13.0)).wrap());
                },
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                ui.add(
                    egui::Label::new(crate::theme::title(
                        format!("{} {unit}", number_label(*value)),
                        13.0,
                    ))
                    .truncate(),
                )
                .on_hover_text(format!("{value} {unit}"));
            });
        });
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

pub fn health(snapshot: &Value) -> (&'static str, Vec<String>) {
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
        return ("Offline", vec!["Server reports unavailable".into()]);
    }
    if snapshot["snapshot_stale"].as_bool() == Some(true)
        || current["heartbeat_stale"].as_bool() == Some(true)
        || snapshot["snapshot_warming"].as_bool() == Some(true)
    {
        return (
            "Unverified",
            vec!["Status is stale or warming; current health is unknown".into()],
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
        notes.push("Model runtime offline".into());
    }
    if !notes.is_empty() || matches!(state.as_str(), "degraded" | "error" | "attention") {
        return ("Attention", notes);
    }
    if online == Some(true) || matches!(state.as_str(), "running" | "healthy" | "ok" | "online") {
        return (
            "Live",
            vec!["Process liveness reported; this does not prove all subsystems healthy".into()],
        );
    }
    ("Unverified", vec!["No current liveness evidence".into()])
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

pub fn change_draft_text(snapshot: &Value) -> Option<String> {
    let (label, kind) = match snapshot["summary_kind"].as_str()? {
        "pr_draft" => ("Pull request", "PR"),
        "release_draft" => ("Release notes", "release"),
        _ => return None,
    };
    let draft = snapshot.get("draft_summary")?;
    if draft["advisory_only"].as_bool() != Some(true) {
        return None;
    }
    let title = one_line(&draft["title"], 200)?;
    let items = draft["items"].as_array()?;
    let mut text = format!("# {label} draft\n\n{title}\n");
    for item in items.iter().take(8) {
        let group = one_line(&item["group"], 120)?;
        let description = one_line(&item["description"], 500)?;
        text.push_str(&format!("\n- {group}: {description}"));
        if let Some(heading) = one_line(&item["suggested_heading"], 120) {
            text.push_str(&format!("\n  Suggested commit: {heading}"));
        }
    }
    if let Some(remaining) = draft["remaining_groups"].as_u64().filter(|n| *n > 0) {
        text.push_str(&format!(
            "\n\n{remaining} more groups are not shown on this page."
        ));
    }
    if let Some(verification) = one_line(&draft["verification"], 240) {
        text.push_str(&format!("\n\nVerification: {verification}"));
    }
    text.push_str(&format!("\n\nAdvisory {kind} draft; review before use."));
    Some(text)
}

fn command_lines(snapshot: &Value) -> Vec<String> {
    let Some(commands) = snapshot.get("commands").and_then(Value::as_object) else {
        return vec!["Command broker details unavailable".into()];
    };
    let mut lines = vec![format!(
        "Broker: {} · executed: {} · blocked: {}",
        commands
            .get("enabled")
            .and_then(Value::as_bool)
            .map(|enabled| if enabled { "enabled" } else { "disabled" })
            .unwrap_or("unknown"),
        commands
            .get("executed")
            .map(crate::records::display)
            .unwrap_or_else(|| "Unavailable".into()),
        commands
            .get("blocked")
            .map(crate::records::display)
            .unwrap_or_else(|| "Unavailable".into()),
    )];
    if let Some(active) = commands.get("active").and_then(Value::as_array) {
        lines.push(format!("Active executions: {}", active.len()));
        for item in active.iter().take(24) {
            let id = item
                .get("execution_id")
                .and_then(Value::as_str)
                .unwrap_or("Unknown ID");
            let class = item
                .get("class")
                .and_then(Value::as_str)
                .unwrap_or("Unknown class");
            let age = item
                .get("age_ms")
                .map(crate::records::display)
                .unwrap_or_else(|| "Unknown age".into());
            lines.push(format!("{id} · {class} · {age} ms"));
        }
    } else {
        lines.push("Active executions: Unavailable".into());
    }
    if let Some(blocked) = commands.get("blocked_by_reason").and_then(Value::as_object) {
        lines.extend(
            blocked
                .iter()
                .take(12)
                .map(|(reason, count)| format!("Blocked · {reason}: {count}")),
        );
    }
    lines
}

fn workload_count(snapshot: &Value, total_key: &str, rows_key: &str) -> Option<(u64, bool)> {
    let scheduler = snapshot.get("scheduler")?;
    if let Some(total) = count(scheduler.get(total_key)) {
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

fn render_telemetry_breakdowns(ui: &mut egui::Ui, snapshot: &Value) {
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
        section_card(ui, heading, detail, |ui| {
            let Some(rows) = snapshot
                .pointer(path)
                .and_then(Value::as_array)
                .filter(|_| {
                    snapshot["observability"]["data_available"] == true
                        && snapshot["observability"]["enabled"] != false
                })
            else {
                ui.weak("Telemetry unavailable");
                return;
            };
            if aggregate_stale(snapshot) {
                ui.colored_label(ui.visuals().warn_fg_color, "Stale · last reported");
            }
            if rows.is_empty() {
                ui.weak("No records in this period");
            }
            for row in rows {
                let line = fields
                    .iter()
                    .map(|(label, field)| {
                        format!("{label}: {}", crate::records::display(&row[*field]))
                    })
                    .collect::<Vec<_>>()
                    .join(" · ");
                ui.add(egui::Label::new(line).wrap());
            }
        });
    }
}

fn render_recent_patterns(ui: &mut egui::Ui, snapshot: &Value) {
    section_card(
        ui,
        "Recent patterns",
        "Selected metrics period · retained samples",
        |ui| {
            let observability = &snapshot["observability"];
            let Some(patterns) = observability["hotspots"].as_array().filter(|_| {
                observability["data_available"] == true && observability["enabled"] != false
            }) else {
                ui.weak("Patterns unavailable");
                return;
            };
            if aggregate_stale(snapshot) {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    "Patterns are stale; refresh before acting",
                );
            }
            if patterns.is_empty() {
                ui.weak("No patterns reported in available telemetry");
            }
            for pattern in patterns {
                let value = pattern
                    .get("value")
                    .or_else(|| pattern.get("value_ms"))
                    .or_else(|| pattern.get("count"))
                    .unwrap_or(&Value::Null);
                ui.label(format!(
                    "{} · {}: {}",
                    crate::records::display(&pattern["type"]),
                    crate::records::display(&pattern["signal"]),
                    crate::records::display(value)
                ));
            }
        },
    );
}

fn telemetry_line(snapshot: &Value) -> String {
    let Some(obs) = snapshot.get("observability") else {
        return "Telemetry unavailable".into();
    };
    if obs["enabled"].as_bool() == Some(false) {
        return "Telemetry disabled".into();
    }
    if aggregate_stale(snapshot) {
        return "Telemetry stale".into();
    }
    if obs["mode"].as_str() == Some("minimal") {
        let requests = obs["requests_total"]
            .as_u64()
            .map(|value| value.to_string())
            .unwrap_or_else(|| "Unknown".into());
        let errors = obs["errors_total"]
            .as_u64()
            .map(|value| value.to_string())
            .unwrap_or_else(|| "Unknown".into());
        return format!("Process totals: {requests} requests · {errors} errors");
    }
    if obs["data_available"].as_bool() != Some(true) {
        return "Telemetry unavailable".into();
    }
    let failures = obs["failures"]
        .as_u64()
        .map(|value| value.to_string())
        .unwrap_or_else(|| "Unknown".into());
    let failure_rate = obs["failure_rate"]
        .as_f64()
        .filter(|value| value.is_finite() && (0.0..=1.0).contains(value))
        .map(|value| format!("{:.1}%", value * 100.0))
        .unwrap_or_else(|| "Unknown".into());
    let p95 = obs["p95_duration_ms"]
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
        .map(|value| format!("{value:.1} ms"))
        .unwrap_or_else(|| "Unknown".into());
    let queue = obs["avg_queue_wait_ms"]
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
        .map(|value| format!("{value:.1} ms"))
        .unwrap_or_else(|| "Unknown".into());
    let scope = obs["scope"].as_str().unwrap_or("unknown");
    format!(
        "Failures: {failures} · failure rate: {failure_rate} · p95: {p95} · avg queue wait: {queue} · {scope} scope"
    )
}

fn detected_capacity(value: &Value) -> String {
    if value
        .as_f64()
        .is_some_and(|capacity| capacity.is_finite() && capacity > 0.0)
    {
        crate::records::display(value)
    } else {
        "Unknown".into()
    }
}

fn reported_percent(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "Unavailable".into(),
        Some(value) => value
            .as_f64()
            .filter(|percent| percent.is_finite() && (0.0..=100.0).contains(percent))
            .map(|percent| format!("{percent:.1}%"))
            .unwrap_or_else(|| "Unknown".into()),
    }
}

fn gpu_utilization(gpu: &Value) -> String {
    if gpu["telemetry_stale"].as_bool() == Some(true) {
        "Stale".into()
    } else if gpu["live_metrics"].as_bool() == Some(false) {
        "Unavailable".into()
    } else {
        reported_percent(gpu.get("gpu_utilization_pct"))
    }
}

fn gpu_inventory_line(gpu: &Value) -> String {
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
        "shared/unified memory"
    } else {
        "dedicated VRAM"
    };
    format!(
        "GPU: {} · {} MB {memory_label} · utilization {}",
        crate::records::display(name),
        memory
            .map(detected_capacity)
            .unwrap_or_else(|| "Unknown".into()),
        gpu_utilization(gpu),
    )
}

fn accelerator_memory_line(snapshot: &Value) -> String {
    let memory = &snapshot["vram_balancer"];
    if !memory.is_object() {
        let gpu = &snapshot["gpu"];
        if !gpu.is_object() {
            return "Accelerator memory telemetry: Unknown".into();
        }
        if gpu["telemetry_stale"].as_bool() == Some(true) {
            return "Accelerator memory telemetry: Stale".into();
        }
        if gpu["available"].as_bool() == Some(false) {
            return "Accelerator memory telemetry: Unavailable".into();
        }
        if gpu["live_metrics"].as_bool() != Some(true) {
            return "GPU telemetry: inventory only; live memory use unavailable".into();
        }
        if gpu["available"].as_bool() != Some(true) {
            return "Accelerator memory telemetry: Unavailable".into();
        }
        let shared = gpu["integrated"].as_bool() == Some(true)
            || gpu["shared_memory"].as_bool() == Some(true);
        let (label, used, total, utilization) = if shared {
            (
                "Shared or unified memory",
                gpu.get("unified_memory_used_mb")
                    .or_else(|| gpu.get("shared_memory_used_mb")),
                gpu.get("unified_memory_mb"),
                gpu.get("unified_memory_used_pct")
                    .or_else(|| gpu.get("shared_memory_used_pct")),
            )
        } else {
            (
                "Dedicated VRAM",
                gpu.get("vram_used_mb"),
                gpu.get("vram_total_mb"),
                gpu.get("vram_used_pct"),
            )
        };
        return format!(
            "{label}: {} / {} MB used · utilization {}",
            used.map(crate::records::display)
                .unwrap_or_else(|| "Unavailable".into()),
            total
                .map(detected_capacity)
                .unwrap_or_else(|| "Unknown".into()),
            reported_percent(utilization),
        );
    }
    if memory["telemetry_stale"].as_bool() == Some(true) {
        return "Accelerator memory telemetry: Stale".into();
    }
    if memory["available"].as_bool() != Some(true) {
        return if memory["available"].as_bool() == Some(false) {
            "Accelerator memory telemetry: Unavailable".into()
        } else {
            "Accelerator memory telemetry: Unknown".into()
        };
    }
    let (label, used, utilization) = match memory["policy_measurement_basis"].as_str() {
        Some("dedicated_observed") => (
            "Dedicated VRAM",
            &memory["vram_used_mb"],
            &memory["vram_used_pct"],
        ),
        Some("shared_unified_observed") => (
            "Shared or unified memory",
            memory
                .get("unified_memory_used_mb")
                .or_else(|| memory.get("shared_memory_used_mb"))
                .unwrap_or(&Value::Null),
            memory
                .get("unified_memory_used_pct")
                .or_else(|| memory.get("shared_memory_used_pct"))
                .unwrap_or(&Value::Null),
        ),
        _ => return "Accelerator memory telemetry: Unknown measurement basis".into(),
    };
    let utilization = utilization
        .as_f64()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value))
        .map(|value| format!("{value:.1}%"))
        .unwrap_or_else(|| "Unknown".into());
    let pressure = memory["policy_pressure_pct"]
        .as_f64()
        .filter(|value| value.is_finite() && (0.0..=100.0).contains(value))
        .map(|value| {
            format!(
                "{value:.1}% ({})",
                if memory["policy_pressure_is_derived"].as_bool() == Some(true) {
                    "derived"
                } else {
                    "measured"
                }
            )
        })
        .unwrap_or_else(|| "Unknown".into());
    format!(
        "{label}: {} / {} MB used · utilization {utilization} · policy pressure {pressure}",
        crate::records::display(used),
        crate::records::display(&memory["vram_total_mb"]),
    )
}

fn hardware_lines(snapshot: &Value) -> Vec<String> {
    let hardware = snapshot.get("hardware").unwrap_or(snapshot);
    let cpu = &hardware["cpu"];
    let ram = &hardware["ram"];
    let ram_used = detected_capacity(&ram["used_gb"]);
    let ram_percent = reported_percent(ram.get("used_pct"));
    let ram_usage = if detected_capacity(&ram["total_gb"]) == "Unknown" {
        "Unknown".into()
    } else {
        match (ram_used.as_str(), ram_percent.as_str()) {
            (used, percent) if used != "Unknown" && percent != "Unavailable" => {
                format!("{used} GB ({percent})")
            }
            (used, _) if used != "Unknown" => format!("{used} GB; utilization unavailable"),
            (_, percent) if percent != "Unavailable" => format!("utilization {percent}"),
            _ => "Unavailable".into(),
        }
    };
    let mut lines = vec![
        format!(
            "CPU: {} · {} logical cores · utilization {}",
            crate::records::display(&cpu["name"]),
            crate::records::display(&cpu["logical_cores"]),
            reported_percent(snapshot.get("cpu_utilization_pct")),
        ),
        format!(
            "RAM: {} GB total · {} GB available at detection · estimated use {ram_usage}",
            detected_capacity(&ram["total_gb"]),
            detected_capacity(&ram["available_gb"]),
        ),
    ];
    if let Some(gpus) = hardware.get("gpus").and_then(Value::as_array) {
        if gpus.is_empty() {
            lines.push("GPU inventory: None detected".into());
        }
        for gpu in gpus.iter().take(8) {
            lines.push(gpu_inventory_line(gpu));
        }
        if gpus.len() > 8 {
            lines.push(format!("{} more GPUs omitted", gpus.len() - 8));
        }
        if snapshot["gpu"].is_object() {
            lines.push(format!(
                "Current GPU sample: {} · utilization {}",
                crate::records::display(&snapshot["gpu"]["gpu_name"]),
                gpu_utilization(&snapshot["gpu"]),
            ));
        }
    } else if snapshot["gpu"].is_object() {
        lines.push(gpu_inventory_line(&snapshot["gpu"]));
    } else {
        lines.push("GPU inventory: Unknown".into());
    }
    if let Some(npus) = hardware.get("npus").and_then(Value::as_array) {
        if npus.is_empty() {
            lines.push("NPU inventory: None detected".into());
        }
        for npu in npus.iter().take(8) {
            let runtime = match npu["runtime_available"].as_bool() {
                Some(true) => "runtime available",
                Some(false) => "runtime unavailable",
                None => "runtime unknown",
            };
            lines.push(format!(
                "NPU: {} · {runtime}",
                crate::records::display(&npu["name"]),
            ));
        }
        if npus.len() > 8 {
            lines.push(format!("{} more NPUs omitted", npus.len() - 8));
        }
    } else {
        lines.push("NPU inventory: Unknown".into());
    }
    if snapshot.get("npu_utilization_pct").is_some() {
        lines.push(format!(
            "NPU utilization: {}",
            reported_percent(snapshot.get("npu_utilization_pct")),
        ));
    }
    if snapshot.get("igpu_utilization_pct").is_some() {
        lines.push(format!(
            "Integrated GPU utilization: {}",
            reported_percent(snapshot.get("igpu_utilization_pct")),
        ));
    }
    lines.push(accelerator_memory_line(snapshot));
    lines
}

fn render_hardware(ui: &mut egui::Ui, snapshot: &Value) {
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
                    "Hardware has not been reported",
                    "Refresh Hardware to read the host inventory and available measurements.",
                );
                return;
            }
            let cpu_capacity = count(cpu.get("logical_cores"))
                .map(|cores| format!("{cores} cores"))
                .unwrap_or_else(|| "Unknown".into());
            let ram_capacity = detected_capacity(&ram["total_gb"]);
            let ram_capacity = if ram_capacity == "Unknown" {
                ram_capacity
            } else {
                format!("{ram_capacity} GB")
            };
            let gpu_capacity = match gpus {
                Some(devices) if devices.is_empty() => "None detected".into(),
                Some(devices) => format!("{} detected", devices.len()),
                None => "Unknown inventory".into(),
            };
            let readings = [
                (
                    "Processor",
                    cpu_capacity,
                    crate::records::display(&cpu["name"]),
                    "Live utilization",
                    if current {
                        reported_percent(snapshot.get("cpu_utilization_pct"))
                    } else {
                        "Stale".into()
                    },
                    current
                        .then(|| percentage(&snapshot["cpu_utilization_pct"]))
                        .flatten(),
                ),
                (
                    "Memory",
                    ram_capacity,
                    format!(
                        "{} GB available at detection",
                        detected_capacity(&ram["available_gb"])
                    ),
                    "Use at detection",
                    reported_percent(ram.get("used_pct")),
                    percentage(&ram["used_pct"]),
                ),
                (
                    "Graphics",
                    gpu_capacity,
                    "Detected GPU inventory".into(),
                    "Live utilization",
                    if current {
                        gpu_utilization(gpu)
                    } else {
                        "Stale".into()
                    },
                    (current && gpu_current)
                        .then(|| percentage(&gpu["gpu_utilization_pct"]))
                        .flatten(),
                ),
            ];
            let columns_count = if ui.available_width() < 570.0 { 1 } else { 3 };
            ui.columns(columns_count, |columns| {
                for (index, (label, capacity, detail, measurement, value, percent)) in
                    readings.iter().enumerate()
                {
                    let ui = &mut columns[index % columns_count];
                    ui.scope(|ui| {
                        ui.spacing_mut().item_spacing.y = 5.0;
                        crate::theme::section(ui, label);
                        let unknown =
                            capacity.starts_with("Unknown") || capacity == "None detected";
                        ui.add(
                            egui::Label::new(crate::theme::title(
                                capacity,
                                if unknown { 20.0 } else { 28.0 },
                            ))
                            .wrap(),
                        );
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(detail)
                                    .size(12.0)
                                    .color(crate::theme::muted(ui)),
                            )
                            .wrap(),
                        );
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
                            ui.add(
                                egui::ProgressBar::new(*percent)
                                    .fill(crate::theme::accent(ui))
                                    .desired_height(6.0),
                            );
                        }
                        ui.add_space(12.0);
                    });
                }
            });
            if gpus.is_some_and(|devices| !devices.is_empty())
                || npus.is_some_and(|devices| !devices.is_empty())
            {
                ui.add_space(4.0);
                crate::theme::section(ui, "Detected accelerators");
                if let Some(devices) = gpus {
                    for gpu in devices.iter().take(8) {
                        ui.add(egui::Label::new(gpu_inventory_line(gpu)).wrap());
                    }
                    if devices.len() > 8 {
                        ui.small(format!(
                            "{} additional GPUs in technical data",
                            devices.len() - 8
                        ));
                    }
                }
                if let Some(devices) = npus {
                    for npu in devices.iter().take(8) {
                        let runtime = match npu["runtime_available"].as_bool() {
                            Some(true) => "runtime available",
                            Some(false) => "runtime unavailable",
                            None => "runtime unknown",
                        };
                        ui.add(
                            egui::Label::new(format!(
                                "NPU: {} · {runtime}",
                                crate::records::display(&npu["name"])
                            ))
                            .wrap(),
                        );
                    }
                    if devices.len() > 8 {
                        ui.small(format!(
                            "{} additional NPUs in technical data",
                            devices.len() - 8
                        ));
                    }
                }
            } else if npus.is_some_and(Vec::is_empty) {
                ui.small("No NPU detected.");
            }
            ui.add_space(6.0);
            egui::CollapsingHeader::new("Reported hardware details")
                .id_salt("hardware_reported_details")
                .show(ui, |ui| {
                    ui.small("Capacity is detected inventory. Utilization is only live when a current measurement is reported.");
                    for line in hardware_lines(snapshot) {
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

pub fn resident_inventory(snapshot: &Value) -> &'static str {
    if snapshot["snapshot_stale"].as_bool() == Some(true)
        || snapshot["loaded_model_inventory_stale"].as_bool() == Some(true)
    {
        return "Stale";
    }
    if snapshot["loaded_models_available"].as_bool() == Some(false)
        || snapshot["model_inventory_available"].as_bool() == Some(false)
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
    let sample = LiveTelemetrySample {
        scope: scope.to_owned(),
        requests: observability
            .pointer("/cohorts/agent_http/events")
            .and_then(Value::as_u64),
        p95_ms: nonnegative(&observability["cohorts"]["agent_http"]["p95_duration_ms"]),
        queue_ms: nonnegative(&observability["avg_queue_wait_ms"]),
    };
    if sample.requests.is_none() && sample.p95_ms.is_none() && sample.queue_ms.is_none() {
        return;
    }
    if samples
        .last()
        .is_some_and(|last| last.scope != sample.scope)
    {
        samples.clear();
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
    label: &str,
    values: &[Option<f64>],
    color: egui::Color32,
) {
    let values = measured_series(values);
    let measured: Vec<_> = values.iter().flatten().copied().collect();
    ui.add(egui::Label::new(crate::theme::title(label, 13.0)).wrap());
    if measured.is_empty() {
        ui.label(
            egui::RichText::new(format!("{label}: unavailable")).color(crate::theme::muted(ui)),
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
                .unwrap_or_else(|| "Unavailable".into()),
            if latest.is_some() { 28.0 } else { 20.0 },
        )
        .color(if latest.is_some() {
            ui.visuals().text_color()
        } else {
            crate::theme::muted(ui)
        }),
    );
    ui.label(
        egui::RichText::new(format!(
            "{}last reported {last_reported:.1} · {} measured samples",
            if latest.is_none() {
                "Latest sample missing · "
            } else {
                ""
            },
            measured.len(),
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
        (plot.left(), egui::Align2::LEFT_BOTTOM, "Older samples"),
        (plot.right(), egui::Align2::RIGHT_BOTTOM, "Latest"),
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
            response.on_hover_text(format!("Observation {} · {label}: {value:.2}", index + 1));
        } else {
            response.on_hover_text(format!("Observation {} · no measurement", index + 1));
        }
    }
}

pub fn render_live_telemetry(ui: &mut egui::Ui, samples: &[LiveTelemetrySample], sampling: bool) {
    section_card(ui, "Live telemetry samples", "Up to 30 focused Overview observations · current app session only · not complete server history.", |ui| {
        ui.horizontal_wrapped(|ui| {
            let accent = crate::theme::accent(ui);
            let muted = crate::theme::muted(ui);
            crate::theme::badge(ui, if sampling { "Sampling enabled" } else { "Paused" }, if sampling { accent } else { muted });
            if let Some(latest) = samples.last() {
                ui.small(format!("{} samples · {} scope", samples.len(), latest.scope));
            }
        });
        if !sampling {
            ui.weak("Automatic sampling paused; Load / refresh can add a sample.");
        }
        if samples.is_empty() {
            crate::theme::empty_state(ui, "No current telemetry samples.", "Refresh Overview to collect a current observation.");
            return;
        }
        ui.add_space(8.0);
        let columns_count = if ui.available_width() >= 680.0 { 3 } else { 1 };
        let series = [
            ("Reported HTTP event total", samples.iter().map(|sample| sample.requests.map(|value| value as f64)).collect::<Vec<_>>(), crate::theme::status_color(ui, Some(true))),
            ("HTTP p95 latency (ms)", samples.iter().map(|sample| sample.p95_ms).collect(), ui.visuals().warn_fg_color),
            ("Average queue wait (ms)", samples.iter().map(|sample| sample.queue_ms).collect(), crate::theme::accent(ui)),
        ];
        ui.columns(columns_count, |columns| {
            for (index, (label, values, color)) in series.iter().enumerate() {
                let ui = &mut columns[index % columns_count];
                render_live_series(ui, label, values, *color);
                if columns_count == 1 { ui.add_space(12.0); }
            }
        });
    });
}

pub fn render_realtime_watch_status(ui: &mut egui::Ui, snapshot: &Value) {
    section_card(
        ui,
        "Live service status",
        "The latest reported service, scheduler and indexing activity",
        |ui| {
            if snapshot["success"] != true {
                crate::theme::empty_state(
                    ui,
                    "Live service status unavailable.",
                    "Refresh to read the latest service state.",
                );
                return;
            }
            let (health_label, notes) = health(snapshot);
            let color = match health_label {
                "Live" => crate::theme::status_color(ui, Some(true)),
                "Attention" | "Offline" => ui.visuals().warn_fg_color,
                _ => crate::theme::muted(ui),
            };
            crate::theme::badge(ui, &format!("Hub: {health_label}"), color);
            for note in notes {
                ui.small(note);
            }
            let headless = snapshot.get("headless").unwrap_or(&Value::Null);
            let scheduler = &snapshot["scheduler"];
            let observability = &snapshot["observability"];
            let preprocessing = &snapshot["preprocessing"];
            let observability_state = if aggregate_stale(snapshot) {
                "Stale; displayed values are last reported"
            } else if observability["enabled"] == false {
                "Disabled"
            } else if observability["data_available"] == true {
                "Current sample"
            } else {
                "Unavailable"
            };
            ui.small(format!("Observability: {observability_state}"));
            ui.add_space(8.0);
            // Each card preserves a complete accessible label, including unavailable
            // values, instead of requiring interpretation of a decorative icon.
            let groups = [
                (
                    "Execution",
                    vec![
                        ("Active model", &scheduler["active_model"]),
                        ("Queue", &scheduler["queued"]),
                        ("Inflight", &scheduler["inflight"]),
                        ("Background queue", &scheduler["background_queued"]),
                        ("Active requests", &observability["active_request_count"]),
                    ],
                ),
                (
                    "Service & efficiency",
                    vec![
                        ("Ollama", &snapshot["ollama_online"]),
                        ("Supervisor", &headless["state"]),
                        ("Supervisor restarts", &headless["restarts"]),
                        ("Cache hits", &observability["cache_hits"]),
                        ("Fallbacks", &observability["fallback_count"]),
                        (
                            "Net cloud token delta",
                            &observability["net_cloud_token_delta_est"],
                        ),
                        (
                            "Agent protocol tokens",
                            &observability["agent_protocol_tokens_est"],
                        ),
                    ],
                ),
                (
                    "Preprocessing",
                    vec![
                        ("Preprocessing paused", &preprocessing["paused"]),
                        ("Preprocessing steps", &preprocessing["steps"]),
                        ("Preprocessing errors", &preprocessing["errors"]),
                        ("Preprocessing yields", &preprocessing["yields"]),
                    ],
                ),
            ];
            let columns_count = if ui.available_width() >= 850.0 { 3 } else { 1 };
            ui.columns(columns_count, |columns| {
                for (index, (heading, facts)) in groups.iter().enumerate() {
                    let ui = &mut columns[index % columns_count];
                    crate::theme::section(ui, heading);
                    for (label, value) in facts {
                        ui.label(format!("{label}: {}", crate::records::display(value)));
                    }
                    ui.add_space(10.0);
                }
            });
            if let Some(projects) = preprocessing["projects"].as_array() {
                ui.separator();
                ui.strong(format!("Projects ({})", projects.len()));
                for project in projects.iter().take(12) {
                    ui.label(format!(
                        "{} · {} · {} · progress {}",
                        crate::records::display(&project["project"]),
                        crate::records::display(&project["status"]),
                        crate::records::display(&project["phase"]),
                        crate::records::display(&project["overall_progress_pct"])
                    ));
                    if let Some(progress) = project_progress(project) {
                        ui.add(
                            egui::ProgressBar::new(progress)
                                .show_percentage()
                                .desired_height(8.0),
                        );
                    }
                }
                if projects.len() > 12 {
                    ui.small(format!("{} more projects omitted", projects.len() - 12));
                }
            } else {
                ui.small("Projects: Unavailable");
            }
        },
    );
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

fn gpu_reservation_lines(status: &Value) -> Vec<String> {
    if status["success"] != true {
        return vec!["GPU reservation status unavailable".into()];
    }
    let mut lines = vec![format!(
        "State: {}",
        status["state"].as_str().unwrap_or("unknown")
    )];
    if let Some(owner) = status["owner"].as_str() {
        lines.push(format!("Owner: {owner}"));
    }
    if let Some(generation) = status["generation"].as_str() {
        lines.push(format!("Generation: {generation}"));
    }
    if let Some(expires_at) = status["expires_at"].as_f64() {
        lines.push(format!(
            "Expires at: {}",
            crate::records::display(&Value::from(expires_at))
        ));
    }
    if status["manual_intervention_required"] == true {
        lines.push("Manual intervention required".into());
    }
    if status["reaped"] == true {
        lines.push("Expired reservation was cleared".into());
    }
    if let Some(reason) = status["reason_code"].as_str() {
        lines.push(format!("Reason: {reason}"));
    }
    lines
}

fn render_health_workload(ui: &mut egui::Ui, snapshot: &Value, overview: bool) {
    let (label, notes) = health(snapshot);
    let mut metrics = Vec::new();
    if !overview {
        let active = snapshot
            .pointer("/observability/active_requests")
            .and_then(Value::as_array)
            .map(Vec::len);
        metrics.push((
            "Active API requests",
            active
                .map(|n| n.to_string())
                .unwrap_or_else(|| "Unavailable".into()),
            "Rows in the current response",
        ));
        for (label, total_key, rows_key) in [
            ("Queued jobs", "pending_jobs_total", "pending_jobs"),
            ("Running jobs", "inflight_jobs_total", "inflight_jobs"),
        ] {
            let (value, detail) = workload_count(snapshot, total_key, rows_key)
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
                .unwrap_or_else(|| ("Unavailable".into(), "No current count"));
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
            MetricCount::Unavailable => "Unavailable".into(),
            MetricCount::Unknown => "Unknown".into(),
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
    section_card(ui, "Hub health", "Service and workload at a glance", |ui| {
        let color = match label {
            "Live" => crate::theme::status_color(ui, Some(true)),
            "Attention" | "Offline" => ui.visuals().warn_fg_color,
            _ => crate::theme::muted(ui),
        };
        crate::theme::badge(ui, &format!("Hub health: {label}"), color);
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
        metric_grid(ui, &metrics);
    });
}

fn render_request_durations(
    ui: &mut egui::Ui,
    snapshot: &Value,
    request_period: &mut String,
) -> bool {
    let mut open_filtered_requests = false;
    section_card(
        ui,
        "Recent request durations",
        "Measured latency · milliseconds",
        |ui| {
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label("Request period")
                    .selected_text(crate::records::request_period_label(request_period))
                    .show_ui(ui, |ui| {
                        for (period, label) in crate::records::REQUEST_PERIODS {
                            ui.selectable_value(&mut *request_period, period.into(), label);
                        }
                    });
                if crate::theme::quiet_button(ui, "Open filtered Requests").clicked() {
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
                    "No loaded duration samples in the selected period",
                    "Choose a wider period or refresh when requests have completed.",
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
            );
            ui.small(format!(
                "{} loaded samples · {} · bounded server response",
                samples.len(),
                crate::records::request_period_label(request_period)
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
                "Loaded request order",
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
                    "Loaded request {} · {:.2} ms",
                    index + 1,
                    samples[index]
                ));
            }
        },
    );
    open_filtered_requests
}

fn render_token_efficiency(
    ui: &mut egui::Ui,
    snapshot: &Value,
    selected_pricing_profile: &mut String,
) {
    section_card(
        ui,
        "Recorded token efficiency",
        "Estimated cloud usage avoided by local work",
        |ui| {
            let obs = &snapshot["observability"];
            if aggregate_stale(snapshot) {
                crate::theme::empty_state(ui, "Token estimates are stale", "Refresh to load a current aggregate. Cached estimates are not charted as current measurements.");
                return;
            }
            if obs["data_available"] != true {
                crate::theme::empty_state(
                    ui,
                    "Token estimates unavailable",
                    "Refresh to load a measured aggregate. Missing values are not treated as zero.",
                );
                return;
            }
            if let Some(profiles) = obs["pricing_profiles"].as_object() {
                let active = obs["active_pricing_profile"].as_str().unwrap_or_default();
                let selected = if profiles.contains_key(selected_pricing_profile.as_str()) {
                    selected_pricing_profile.as_str()
                } else if profiles.contains_key(active) {
                    active
                } else {
                    ""
                };
                let mut profile_id = selected.to_owned();
                egui::ComboBox::from_label("Pricing profile for estimated cloud savings")
                    .selected_text(
                        profiles
                            .get(selected)
                            .and_then(|profile| profile["name"].as_str())
                            .unwrap_or("Unavailable"),
                    )
                    .show_ui(ui, |ui| {
                        for (id, profile) in profiles {
                            ui.selectable_value(
                                &mut profile_id,
                                id.clone(),
                                profile["name"].as_str().unwrap_or(id),
                            );
                        }
                    });
                if profile_id != selected {
                    *selected_pricing_profile = profile_id.clone();
                }
                if let Some(estimate) = obs["estimated_savings_by_pricing_profile"].get(&profile_id)
                {
                    let amount = |key| {
                        numeric(&estimate[key])
                            .map(|value| format!("${value:.4}"))
                            .unwrap_or_else(|| "Unknown".into())
                    };
                    ui.add_space(8.0);
                    metric_grid(
                        ui,
                        &[
                            (
                                "Strict minimum estimate",
                                amount("strict_min_usd"),
                                "Estimated USD savings",
                            ),
                            (
                                "Realistic estimate",
                                amount("realistic_usd"),
                                "Estimated USD savings",
                            ),
                        ],
                    );
                } else {
                    ui.small("Estimated savings unavailable for the selected profile");
                }
                ui.small(
                    "Profile changes affect this estimate only; Hub configuration stays unchanged.",
                );
                ui.add_space(10.0);
            }
            let metrics = [
                (
                    "Gross estimated avoided cloud tokens",
                    "gross_cloud_tokens_avoided_est",
                ),
                (
                    "Net estimated cloud-token delta",
                    "net_cloud_token_delta_est",
                ),
                (
                    "Realistic estimated net delta",
                    "realistic_net_cloud_token_delta_est",
                ),
            ];
            let mut measured = Vec::new();
            for (label, key) in metrics {
                if let Some(value) = numeric(&obs[key]) {
                    measured.push((label.to_owned(), value));
                } else {
                    ui.label(format!("{label}: {}", crate::records::display(&obs[key])));
                }
            }
            comparison_bars(ui, &measured, "tokens");
            if measured.iter().any(|(_, value)| *value < 0.0) {
                ui.small("Values left of zero represent a negative estimated token delta.");
            }
            ui.collapsing("How token savings are estimated", |ui| {
                ui.label("Gross savings estimate the cloud tokens avoided by recorded local work. Net savings subtract the estimated tool request and response tokens.");
                ui.label("The realistic estimate also includes discovery turns the local work may have avoided. Dollar estimates use the selected pricing profile and are not billing data.");
            });
        },
    );
}

fn render_circuit_breakers(ui: &mut egui::Ui, snapshot: &Value) {
    section_card(
        ui,
        "Circuit breakers",
        "Availability of protected runtime connections",
        |ui| {
            let Some(rows) = snapshot["circuit_breakers"].as_object() else {
                ui.weak("Unavailable");
                return;
            };
            if rows.is_empty() {
                ui.weak("No circuit breaker records returned");
            }
            for (target, state) in rows.iter().take(100) {
                ui.horizontal_wrapped(|ui| {
                    ui.strong(target);
                    let (status, color) = match state["open"].as_bool() {
                        Some(true) => ("Open", ui.visuals().warn_fg_color),
                        Some(false) => ("Closed", crate::theme::status_color(ui, Some(true))),
                        None => ("Unknown", crate::theme::muted(ui)),
                    };
                    crate::theme::badge(ui, status, color);
                    ui.small(format!(
                        "Failures: {} · cooldown: {} s",
                        crate::records::display(&state["failures"]),
                        crate::records::display(&state["cooldown_remaining_seconds"])
                    ));
                });
            }
            if rows.len() > 100 {
                ui.small(format!(
                    "{} additional records are available in technical data",
                    rows.len() - 100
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

fn render_metric_comparison(ui: &mut egui::Ui, view: &str, snapshot: &Value) {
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
    section_card(
        ui,
        heading,
        "Largest reported counts · exact records remain below",
        |ui| {
            if aggregate_stale(snapshot) {
                crate::theme::empty_state(ui, "Aggregate is stale", "Refresh for a current chart. Retained records below contain the last reported values.");
                return;
            }
            if snapshot["observability"]["data_available"] != true {
                crate::theme::empty_state(
                    ui,
                    "No aggregate available",
                    "Refresh after this activity has been recorded.",
                );
                return;
            }
            let Some(rows) = snapshot.pointer(path).and_then(Value::as_array) else {
                crate::theme::empty_state(
                    ui,
                    "No aggregate available",
                    "Refresh after this activity has been recorded.",
                );
                return;
            };
            let mut measured: Vec<_> = rows
                .iter()
                .filter_map(|row| {
                    Some((
                        metric_group_label(view, row, label_key)?,
                        numeric(&row[value_key]).filter(|value| *value >= 0.0)?,
                    ))
                })
                .collect();
            measured.sort_by(|left, right| right.1.total_cmp(&left.1));
            let total = measured.len();
            measured.truncate(8);
            if measured.is_empty() {
                ui.weak("No measured counts in the returned records");
            }
            comparison_bars(ui, &measured, value_key);
            if total > 8 {
                ui.small(format!("Showing 8 of {total} measured records. Use the inventory below for every returned record."));
            }
        },
    );
}

fn project_display_name(root: &str) -> &str {
    root.rsplit(['/', '\\'])
        .find(|part| !part.is_empty())
        .unwrap_or(root)
}

fn render_projects(ui: &mut egui::Ui, snapshot: &Value) {
    if let Some(projects) = snapshot.get("projects").and_then(Value::as_array) {
        section_card(
            ui,
            "Preprocessing progress",
            "Server estimates for the returned projects",
            |ui| {
                if projects.is_empty() {
                    ui.weak("No projects returned");
                }
                for project in projects.iter().take(100) {
                    let root = project["root"].as_str().unwrap_or("Unknown project");
                    ui.add(
                        egui::Label::new(egui::RichText::new(project_display_name(root)).strong())
                            .truncate(),
                    )
                    .on_hover_text(root);
                    if let Some(progress) = project_progress(project) {
                        ui.add(egui::ProgressBar::new(progress).show_percentage());
                    } else {
                        ui.weak("Overall estimate unavailable");
                    }
                    let total = if project["phase"].as_str() == Some("inventory") {
                        None
                    } else {
                        count(project.get("files"))
                    };
                    ui.horizontal_wrapped(|ui| {
                        for (label, key) in [
                            ("Hashed", "hashed_files"),
                            ("Code index", "code_index_files"),
                            ("RAG", "rag_files"),
                        ] {
                            let text = match (count(project.get(key)), total) {
                                (Some(done), Some(total)) => format!("{done} / {total} files"),
                                (Some(done), None) => format!("{done} files · total pending"),
                                _ => "Unavailable".into(),
                            };
                            ui.small(format!("{label}: {text}"));
                        }
                    });
                    ui.add_space(10.0);
                }
                if projects.len() > 100 {
                    ui.small("Progress preview limited to 100 projects");
                }
            },
        );
    }
}

fn render_laya(ui: &mut egui::Ui, snapshot: &Value) {
    let runtime = &snapshot["laya_runtime"];
    let decisions = &snapshot["observability"]["laya_decisions"];
    let advisory = &decisions["by_mode"]["advisory"];
    section_card(
        ui,
        "Laya advisory runtime",
        "Decision coverage, latency and observed categories",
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
            let color = if runtime["available"] == true {
                crate::theme::status_color(ui, Some(true))
            } else {
                crate::theme::muted(ui)
            };
            crate::theme::badge(ui, state, color);
            ui.small(format!(
                "Runtime: {state} · verification: {}",
                crate::records::display(&runtime["runtime_verification"])
            ));
            ui.label(format!(
                "Model configuration: {}",
                crate::records::display(&runtime["model_configuration"])
            ));
            if aggregate_stale(snapshot) {
                crate::theme::empty_state(ui, "Decision aggregates are stale", "Refresh for current coverage and latency. Cached decision metrics are not charted as current observations.");
                return;
            }
            ui.add_space(10.0);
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
            );
            ui.small(format!(
                "Idle unload (s): {} · Uncalibrated estimates: {}",
                crate::records::display(&runtime["idle_unload_seconds"]),
                crate::records::display(&advisory["uncalibrated_estimates"])
            ));
            let coverage = &advisory["coverage"];
            if coverage["available"] == true {
                if let Some(rate) = numeric(&coverage["rate"]).filter(|n| (0.0..=1.0).contains(n)) {
                    let label = format!(
                        "Coverage: {:.1}% ({} / {} eligible decisions)",
                        rate * 100.0,
                        crate::records::display(&coverage["recorded_decisions"]),
                        crate::records::display(&coverage["eligible_decisions"])
                    );
                    ui.label(&label);
                    ui.add(
                        egui::ProgressBar::new(rate as f32)
                            .desired_height(10.0)
                            .text(label),
                    );
                } else {
                    ui.weak("Coverage rate unavailable");
                }
            } else {
                ui.weak(format!(
                    "Coverage unavailable: {}",
                    crate::records::display(&coverage["reason"])
                ));
            }
            let latency = &advisory["latency_ms"];
            if latency["available"] == true {
                let mut rows = Vec::new();
                for (label, key) in [
                    ("Mean latency (ms)", "mean"),
                    ("Inference mean (ms)", "inference_mean"),
                    ("Queue mean (ms)", "queue_wait_mean"),
                ] {
                    if let Some(value) = numeric(&latency[key]).filter(|n| *n >= 0.0) {
                        rows.push((label.to_owned(), value));
                    } else {
                        ui.label(format!(
                            "{label}: {}",
                            crate::records::display(&latency[key])
                        ));
                    }
                }
                comparison_bars(ui, &rows, "ms");
                ui.small(format!(
                    "Samples: {}",
                    crate::records::display(&latency["samples"])
                ));
            } else {
                ui.weak("Latency unavailable");
            }
        },
    );
    section_card(
        ui,
        "Typed decision categories",
        "Reported counts and baseline outcomes",
        |ui| {
            if aggregate_stale(snapshot) {
                ui.weak("Category counts are stale; refresh to load current observations.");
                return;
            }
            let Some(categories) = decisions["counts_by_category"].as_object() else {
                ui.weak("Unavailable");
                return;
            };
            if categories.is_empty() {
                ui.weak("No category observations reported");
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
                        ("Eligible", &advisory["eligible_by_category"][category]),
                        ("Abstentions", &statuses["abstain"]),
                        ("Errors", &statuses["error"]),
                        ("Skipped", &statuses["skipped"]),
                        ("Baseline matched", &baseline["matched"]),
                        ("Baseline diverged", &baseline["diverged"]),
                    ] {
                        ui.small(format!("{label}: {}", crate::records::display(value)));
                    }
                });
                ui.separator();
            }
            if categories.len() > 100 {
                ui.small("Category preview limited to 100 categories");
            }
        },
    );
}

fn render_briefing(ui: &mut egui::Ui, snapshot: &Value) {
    section_card(
        ui,
        "Repository session briefing",
        "Active tasks are a bounded server preview, not the complete task inventory.",
        |ui| {
            if snapshot["partial"] == true {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    "Server returned a partial briefing",
                );
            }
            if let Some(warnings) = snapshot["warnings"].as_array() {
                for warning in warnings.iter().take(20) {
                    ui.label(crate::records::display(warning));
                }
            }
            crate::theme::section(ui, "Board summary");
            if let Some(summary) = snapshot["board_summary"].as_object() {
                ui.horizontal_wrapped(|ui| {
                    for (key, value) in summary.iter().take(40) {
                        let color = crate::theme::accent(ui);
                        crate::theme::badge(
                            ui,
                            &format!("{key}: {}", crate::records::display(value)),
                            color,
                        );
                    }
                });
            } else {
                ui.weak("Unavailable");
            }
            ui.add_space(10.0);
            crate::theme::section(ui, "Plan preview");
            if let Some(plans) = snapshot["plans"].as_array() {
                for plan in plans.iter().take(100) {
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(crate::records::display(&plan["title"]));
                        let color = crate::theme::accent(ui);
                        crate::theme::badge(
                            ui,
                            &crate::records::display(&plan["lifecycle"]),
                            color,
                        );
                    });
                    ui.small(crate::records::display(&plan["id"]));
                    ui.add_space(6.0);
                }
                if plans.len() > 100 {
                    ui.small("Display limited to 100 plans");
                }
                if plans.is_empty() {
                    ui.weak("No plans returned");
                }
            } else {
                ui.weak("Unavailable");
            }
        },
    );
}

pub fn render(
    ui: &mut egui::Ui,
    view: &str,
    snapshot: &Value,
    selected_pricing_profile: &mut String,
    request_period: &mut String,
) -> bool {
    let mut open_filtered_requests = false;
    if view == "Changes & commits" {
        if let Some(text) = change_draft_text(snapshot) {
            section_card(
                ui,
                if snapshot["summary_kind"] == "pr_draft" {
                    "Pull request draft"
                } else {
                    "Release notes draft"
                },
                "Advisory draft; review it before use",
                |ui| {
                    ui.add(egui::Label::new(&text).wrap());
                    if ui.button("Copy displayed draft page").clicked() {
                        ui.ctx().copy_text(text.clone());
                    }
                },
            );
        }
    }
    if matches!(view, "Overview" | "Runtime health") {
        render_health_workload(ui, snapshot, view == "Overview");
        open_filtered_requests = render_request_durations(ui, snapshot, request_period);
        render_hardware(ui, snapshot);
    }
    if matches!(view, "Hardware" | "GPU") {
        render_hardware(ui, snapshot);
    }
    if view == "GPU" {
        section_card(
            ui,
            "External GPU reservation",
            "Reported ownership and release state",
            |ui| {
                for line in gpu_reservation_lines(&snapshot["gpu_reservation"]) {
                    ui.label(line);
                }
            },
        );
    }
    if view == "Overview" {
        render_recent_patterns(ui, snapshot);
        render_telemetry_breakdowns(ui, snapshot);
        section_card(
            ui,
            "Request telemetry",
            "Aggregate request performance",
            |ui| {
                ui.label(telemetry_line(snapshot));
            },
        );
    }
    if matches!(
        view,
        "Overview" | "Runtime health" | "Models & search" | "Telemetry report"
    ) {
        render_token_efficiency(ui, snapshot, selected_pricing_profile);
        render_circuit_breakers(ui, snapshot);
    }
    if view == "Scheduler queue" {
        metric_grid(
            ui,
            &[(
                "Pending total",
                crate::records::display(&snapshot["scheduler"]["pending_jobs_total"]),
                "Reported scheduler total",
            )],
        );
        ui.small(format!(
            "Pending rows truncated: {}",
            crate::records::display(&snapshot["scheduler"]["pending_jobs_truncated"])
        ));
    }
    if view == "Commands" {
        section_card(
            ui,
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
                    metric_grid(ui, &values);
                    if let Some(reasons) = command["blocked_by_reason"].as_object() {
                        if !reasons.is_empty() {
                            crate::theme::section(ui, "Blocked by reason");
                            let measured: Vec<_> = reasons
                                .iter()
                                .filter_map(|(reason, count)| {
                                    numeric(count)
                                        .filter(|value| *value >= 0.0)
                                        .map(|count| (reason.clone(), count))
                                })
                                .collect();
                            comparison_bars(ui, &measured, "commands");
                            for (reason, count) in reasons
                                .iter()
                                .filter(|(_, count)| numeric(count).is_none_or(|value| value < 0.0))
                            {
                                ui.label(format!("{reason}: {count}"));
                            }
                        }
                    }
                } else {
                    for line in command_lines(snapshot) {
                        ui.add(egui::Label::new(line).wrap());
                    }
                }
            },
        );
    }
    if view == "Process sessions" {
        ui.small("An unclean exit means no clean shutdown was recorded; the cause is unknown.");
    }
    if view == "Resident inventory" {
        section_card(
            ui,
            "Resident model inventory",
            "Models currently reported in memory",
            |ui| {
                let label = resident_inventory(snapshot);
                let color = if label == "Loaded" {
                    crate::theme::status_color(ui, Some(true))
                } else {
                    crate::theme::muted(ui)
                };
                crate::theme::badge(ui, label, color);
            },
        );
    }
    if view == "Projects" {
        render_projects(ui, snapshot);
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
        if aggregate_stale(snapshot) || obs["data_available"] != true {
            ui.colored_label(ui.visuals().warn_fg_color, "Aggregate freshness or availability is not established. Retained rows are not current runtime evidence.");
        }
        ui.small(format!(
            "Server metric scope: {}",
            crate::records::display(&obs["scope"])
        ));
        ui.add_space(8.0);
        render_metric_comparison(ui, view, snapshot);
    }
    if view == "Laya" {
        render_laya(ui, snapshot);
    }
    if view == "Session briefing" {
        render_briefing(ui, snapshot);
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
                    format!("Stream continuity: {}", control),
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
    fn project_display_name_uses_last_path_component() {
        assert_eq!(project_display_name(r"C:\Users\Adam\repo\"), "repo");
        assert_eq!(project_display_name("/Users/Adam/repo/"), "repo");
        assert_eq!(project_display_name("relative"), "relative");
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
    fn live_chart_does_not_present_a_previous_value_as_the_latest_missing_sample() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_live_series(
                ui,
                "Queue wait",
                &[Some(12.0), None],
                crate::theme::accent(ui),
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
        let snapshot = json!({"observability": {"data_available": true}});
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_token_efficiency(ui, &snapshot, &mut String::new());
        });
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"How token savings are estimated"));
        assert!(labels
            .iter()
            .any(|label| label.contains("Net savings subtract")));
    }

    #[test]
    fn stale_cached_aggregates_are_labelled_and_excluded_from_live_charts() {
        let current = json!({"observability": {
            "data_available":true, "scope":"process",
            "cohorts":{"agent_http":{"events":5,"p95_duration_ms":4}},
            "avg_queue_wait_ms":0, "gross_cloud_tokens_avoided_est":999999,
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
            observe_live_telemetry(&mut samples, &stale);
            assert!(
                samples.is_empty(),
                "Stale marker {pointer} must clear live samples"
            );
            assert_eq!(telemetry_line(&stale), "Telemetry stale");
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                render_token_efficiency(ui, &stale, &mut String::new());
                render_metric_comparison(ui, "Model statistics", &stale);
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
    fn runtime_summary_primary_metrics_are_visible_without_expanding_sections() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        crate::theme::install(&ctx);
        let snapshot = json!({
            "hub_online": true,
            "scheduler": {"pending_jobs_total": 11, "pending_jobs":[{}], "pending_jobs_truncated":true,
                "inflight_jobs_total":2, "inflight_jobs":[{},{},{},{},{},{},{}]},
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
                );
            },
        );
        let update = output.platform_output.accesskit_update.unwrap();
        for expected in [
            "Hub health",
            "Queued jobs",
            "Running jobs",
            "11",
            "2",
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
    fn stale_and_missing_health_are_not_healthy() {
        assert_eq!(health(&json!({})).0, "Unverified");
        assert_eq!(
            health(&json!({"hub_online":true,"snapshot_stale":true})).0,
            "Unverified"
        );
        assert_eq!(
            health(&json!({"hub_online":true,"dependency_status":{"scheduler":{"degraded":true}}}))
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
            workload_count(&json!({}), "inflight_jobs_total", "inflight_jobs"),
            None
        );
        assert_eq!(
            workload_count(
                &json!({"scheduler":{"inflight_jobs_total":0,"inflight_jobs":[]}}),
                "inflight_jobs_total",
                "inflight_jobs"
            ),
            Some((0, true))
        );
        assert_eq!(
            workload_count(
                &json!({"scheduler":{"inflight_jobs":[{},{}]}}),
                "inflight_jobs_total",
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
                &json!({"scheduler":{"pending_jobs":[{},{}]}}),
                "pending_jobs_total",
                "pending_jobs"
            ),
            Some((2, false))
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
        assert_eq!(telemetry_line(&json!({})), "Telemetry unavailable");
        assert_eq!(
            telemetry_line(&json!({"observability":{"enabled":false}})),
            "Telemetry disabled"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"mode":"full","data_available":false}})
            ),
            "Telemetry unavailable"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"stale":true,"data_available":true}})
            ),
            "Telemetry stale"
        );
        assert_eq!(
            telemetry_line(
                &json!({"observability":{"enabled":true,"mode":"minimal","requests_total":9,"errors_total":2}})
            ),
            "Process totals: 9 requests · 2 errors"
        );
        assert_eq!(
            telemetry_line(&json!({"observability":{"enabled":true,"mode":"full","data_available":true,"failures":3,"failure_rate":0.15,"p95_duration_ms":42.0,"avg_queue_wait_ms":7.0,"scope":"process"}})),
            "Failures: 3 · failure rate: 15.0% · p95: 42.0 ms · avg queue wait: 7.0 ms · process scope"
        );
        assert_eq!(
            telemetry_line(&json!({"observability":{"enabled":true,"mode":"full","data_available":true,"failures":3,"failure_rate":1.5,"p95_duration_ms":-2.0,"avg_queue_wait_ms":7.0,"scope":"process"}})),
            "Failures: 3 · failure rate: Unknown · p95: Unknown · avg queue wait: 7.0 ms · process scope"
        );
    }
    #[test]
    fn hardware_summary_preserves_capacity_and_unknown_or_stale_utilization() {
        let lines = hardware_lines(&json!({
            "hardware": {"cpu": {"name": "CPU", "logical_cores": 16},
                         "ram": {"total_gb": 32.0, "available_gb": 12.5},
                         "gpus": [{"name": "GPU", "vram_mb": 8192}]},
            "vram_balancer": {"available": true, "telemetry_stale": true}
        }));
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
        assert_eq!(hardware_lines(&json!({}))[2], "GPU inventory: Unknown");
        assert_eq!(
            hardware_lines(
                &json!({"hardware":{"gpus":[{"name":"iGPU","integrated":true,"unified_memory_mb":16384}]}})
            )[2],
            "GPU: iGPU · 16384 MB shared/unified memory · utilization Unavailable"
        );
        assert_eq!(
            hardware_lines(&json!({"hardware":{"npus":[{"name":"NPU","runtime_available":true}]}}))
                [3],
            "NPU: NPU · runtime available"
        );
        let zeros = hardware_lines(&json!({
            "hardware": {"ram": {"total_gb": 0.0, "available_gb": 0.0},
                         "gpus": [{"name": "GPU", "vram_mb": 0}]}
        }));
        assert!(zeros[1].starts_with("RAM: Unknown GB total · Unknown GB available"));
        assert_eq!(
            zeros[2],
            "GPU: GPU · Unknown MB dedicated VRAM · utilization Unavailable"
        );
        let system = hardware_lines(&json!({
            "cpu": {"name": "System CPU", "logical_cores": 8},
            "cpu_utilization_pct": 45.2,
            "ram": {"total_gb": 16.0, "available_gb": 8.0, "used_gb": 8.0, "used_pct": 50.0},
            "gpus": [{"name": "Detected GPU", "vram_mb": 8192}],
            "gpu": {"available": true, "live_metrics": true, "gpu_name": "Measured GPU",
                    "gpu_utilization_pct": 75.0, "vram_used_mb": 4096,
                    "vram_total_mb": 8192, "vram_used_pct": 50.0,
                    "integrated": false, "telemetry_stale": false},
            "npus": [{"name": "NPU"}], "npu_utilization_pct": 12.0
        }));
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
            gpu_utilization(&json!({"gpu_utilization_pct": 75.0, "live_metrics": false})),
            "Unavailable"
        );
        assert_eq!(
            gpu_utilization(&json!({"gpu_utilization_pct": 75.0, "telemetry_stale": true})),
            "Stale"
        );
        assert_eq!(
            accelerator_memory_line(&json!({"gpu":{"available":false,"live_metrics":false}})),
            "Accelerator memory telemetry: Unavailable"
        );
        assert_eq!(
            accelerator_memory_line(&json!({"vram_balancer": {
                "available": true, "telemetry_stale": false,
                "vram_used_mb": null, "vram_total_mb": 16384,
                "policy_measurement_basis": "shared_unified_observed",
                "policy_pressure_pct": 25.0, "policy_pressure_is_derived": true
            }})),
            "Shared or unified memory: Unavailable / 16384 MB used · utilization Unknown · policy pressure 25.0% (derived)"
        );
        assert_eq!(
            accelerator_memory_line(&json!({"vram_balancer": {
                "available": true, "telemetry_stale": false,
                "vram_used_mb": 2048, "vram_total_mb": 8192, "vram_used_pct": 25.0,
                "policy_measurement_basis": "dedicated_observed",
                "policy_pressure_pct": 30.0, "policy_pressure_is_derived": false
            }})),
            "Dedicated VRAM: 2048 / 8192 MB used · utilization 25.0% · policy pressure 30.0% (measured)"
        );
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
    fn live_telemetry_samples_are_bounded_scoped_and_cleared_when_stale() {
        let mut samples = Vec::new();
        for events in 0..31 {
            observe_live_telemetry(
                &mut samples,
                &json!({"observability":{
                    "data_available":true,"scope":"process","stale":false,
                    "cohorts":{"agent_http":{"events":events,"p95_duration_ms":15.0}},
                    "avg_queue_wait_ms":4.0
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
                "avg_queue_wait_ms":5.0
            }}),
        );
        assert_eq!(samples.len(), 1);
        assert_eq!(samples[0].scope, "window");

        observe_live_telemetry(
            &mut samples,
            &json!({"observability":{
                "data_available":true,"scope":"window","stale":true,
                "cohorts":{"agent_http":{"events":4,"p95_duration_ms":22.0}},
                "avg_queue_wait_ms":6.0
            }}),
        );
        assert!(samples.is_empty());
    }

    #[test]
    fn live_telemetry_chart_labels_session_scope_and_unknown_metrics() {
        let samples = [LiveTelemetrySample {
            scope: "process".into(),
            requests: Some(42),
            p95_ms: None,
            queue_ms: Some(5.0),
        }];
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_live_telemetry(ui, &samples, true);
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
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let snapshot = json!({
            "success": true, "hub_online": true, "ollama_online": true,
            "scheduler": {"active_model": "qwen-local", "queued": 2, "inflight": 1},
            "observability": {"active_request_count": 4},
            "preprocessing": {"paused": false, "steps": 9, "errors": 0, "yields": 1}
        });
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_realtime_watch_status(ui, &snapshot);
        });
        let labels: std::collections::HashSet<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        for expected in [
            "Hub: Live",
            "Ollama: true",
            "Active model: qwen-local",
            "Queue: 2",
            "Inflight: 1",
            "Active requests: 4",
            "Background queue: Unavailable",
            "Preprocessing errors: 0",
        ] {
            assert!(
                labels.contains(expected),
                "missing {expected:?} in {labels:?}"
            );
        }
        let stale = json!({
            "success": true,
            "observability": {"enabled": true, "data_available": true, "stale": true}
        });
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
            render_realtime_watch_status(ui, &stale);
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
    fn gpu_reservation_status_keeps_unknown_and_owner_evidence_visible() {
        assert_eq!(
            gpu_reservation_lines(&json!({"success": false})),
            ["GPU reservation status unavailable"]
        );
        let lines = gpu_reservation_lines(&json!({
            "success": true, "state": "unknown", "reservation_present": true,
            "manual_intervention_required": true, "reason_code": "reservation_fence_unreadable"
        }));
        assert!(lines.iter().any(|line| line == "State: unknown"));
        assert!(lines
            .iter()
            .any(|line| line == "Manual intervention required"));
        assert!(lines
            .iter()
            .any(|line| line == "Reason: reservation_fence_unreadable"));
        let active = gpu_reservation_lines(&json!({
            "success": true, "state": "reserved", "owner": "benchmark:123",
            "generation": "gen_1", "expires_at": 1234.0
        }));
        assert!(active.iter().any(|line| line == "Owner: benchmark:123"));
        assert!(active.iter().any(|line| line == "Generation: gen_1"));
        assert!(active.iter().any(|line| line.starts_with("Expires at: ")));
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
            let _ = render(ui, "GPU", &snapshot, &mut profile, &mut period);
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
            "provider_token_usage": [{"action":"review","task_type":"review","model":"m","input_tokens":11,"cache_read_tokens":0,"output_tokens":4}]
        }});
        let labels = |snapshot: &Value| {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                render_telemetry_breakdowns(ui, snapshot);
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
        let actual = labels(&snapshot);
        assert!(
            actual
                .iter()
                .any(|line| line.contains("/api/test") && line.contains("p95: 5")),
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
        let unavailable = labels(&json!({"observability":{"data_available":false}}));
        assert!(
            unavailable
                .iter()
                .filter(|line| *line == "Telemetry unavailable")
                .count()
                >= 3
        );
        let stale =
            labels(&json!({"observability":{"data_available":true,"stale":true,"agent_slo":[]}}));
        assert!(stale.iter().any(|line| line == "Stale · last reported"));
    }

    #[test]
    fn overview_exposes_recent_patterns_and_distinguishes_unavailable() {
        let cases = [
            (
                json!({"observability":{"data_available":true,"hotspots":[{"type":"reliability","signal":"inference_failure_rate","value":1.0}]}}),
                "reliability · inference_failure_rate: 1.0",
            ),
            (
                json!({"observability":{"data_available":true,"hotspots":[]}}),
                "No patterns reported in available telemetry",
            ),
            (
                json!({"observability":{"data_available":false,"hotspots":[]}}),
                "Patterns unavailable",
            ),
            (
                json!({"observability":{"data_available":true}}),
                "Patterns unavailable",
            ),
            (
                json!({"observability":{"data_available":true,"stale":true,"hotspots":[{"type":"efficiency","signal":"low_cache_hit_rate","value":0}]}}),
                "Patterns are stale; refresh before acting",
            ),
        ];
        for (snapshot, expected) in cases {
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| {
                render_recent_patterns(ui, &snapshot);
            });
            let labels: Vec<_> = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect();
            assert!(labels.iter().any(|label| label == expected), "{labels:?}");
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
                let _ = render(ui, "Overview", &snapshot, &mut profile, &mut period);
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
                let _ = render(ui, "Overview", &snapshot, &mut profile, &mut period);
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
                open_requests = render(ui, "Overview", &snapshot, &mut profile, &mut period);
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

        let text = change_draft_text(&snapshot).unwrap();

        assert!(text.contains("Pull request draft"));
        assert!(text.contains("Billing: Updates invoice handling"));
        assert!(text.contains("2 more groups are not shown on this page"));
        assert!(text.contains("Not assessed for the compared commit range."));
        assert!(text.contains("Advisory PR draft; review before use."));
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
                let _ = render(ui, "Laya", &snapshot, &mut profile, &mut period);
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
            "Runtime: Resident · verification: verified",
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
            labels.contains(&"0"),
            "Reported zero invalid records must remain visible"
        );
    }

    #[test]
    fn command_summary_shows_bounded_metadata_and_hides_raw_command() {
        let lines = command_lines(&json!({"commands":{
            "enabled":true,"executed":4,"blocked":2,
            "active":[{"execution_id":"e1","class":"test","age_ms":12,"command":"secret --token abc"}],
            "blocked_by_reason":{"policy":2}
        }}));
        assert_eq!(lines.len(), 4);
        assert!(lines[0].contains("executed: 4"));
        assert!(lines[1].contains("Active executions: 1"));
        assert!(lines[2].contains("e1 · test · 12 ms"));
        assert!(lines[3].contains("policy: 2"));
        assert!(!lines
            .iter()
            .any(|line| line.contains("secret") || line.contains("abc")));
        assert_eq!(
            command_lines(&json!({})),
            vec!["Command broker details unavailable"]
        );
    }
}
