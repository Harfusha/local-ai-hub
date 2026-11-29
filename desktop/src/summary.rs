//! Native operator summary. Do not convert unknown or stale observations to zero.
use eframe::egui;
use serde_json::Value;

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

fn telemetry_line(snapshot: &Value) -> String {
    let Some(obs) = snapshot.get("observability") else {
        return "Telemetry unavailable".into();
    };
    if obs["enabled"].as_bool() == Some(false) {
        return "Telemetry disabled".into();
    }
    if obs["stale"].as_bool() == Some(true) || obs["summary_cache_stale"].as_bool() == Some(true) {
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
    ui.heading("Host capacity and accelerator telemetry");
    for line in hardware_lines(snapshot) {
        ui.label(line);
    }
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

fn recent_durations(snapshot: &Value) -> Vec<f64> {
    snapshot
        .pointer("/observability/recent_http")
        .and_then(Value::as_array)
        .map(|rows| {
            rows.iter()
                .take(200)
                .filter_map(|row| row["duration_ms"].as_f64())
                .filter(|ms| ms.is_finite() && *ms >= 0.0)
                .collect()
        })
        .unwrap_or_default()
}

pub fn completion(ui: &mut egui::Ui, completion: &Value) {
    ui.heading("Server completion gate");
    if !completion.is_object() {
        ui.label("No completion receipt returned");
        return;
    }
    for (title, key) in [
        ("Satisfied", "satisfied_criteria"),
        ("Unsatisfied", "unsatisfied_criteria"),
        ("Stale", "stale_criteria"),
    ] {
        match completion[key].as_array() {
            Some(items) => {
                ui.collapsing(format!("{title} ({})", items.len()), |ui| {
                    for item in items.iter().take(1000) {
                        ui.label(crate::records::display(item));
                    }
                });
            }
            None => {
                ui.label(format!("{title}: unavailable"));
            }
        }
    }
    ui.collapsing("Server receipt details", |ui| {
        egui::ScrollArea::vertical()
            .max_height(380.0)
            .show(ui, |ui| {
                ui.label(serde_json::to_string_pretty(completion).unwrap_or_default());
            });
    });
}

pub fn render(
    ui: &mut egui::Ui,
    view: &str,
    snapshot: &Value,
    selected_pricing_profile: &mut String,
) {
    if matches!(view, "Overview" | "Runtime health") {
        let (label, notes) = health(snapshot);
        ui.group(|ui| {
            ui.heading(format!("Hub health: {label}"));
            for note in notes {
                ui.label(note);
            }
            let active = snapshot
                .pointer("/observability/active_requests")
                .and_then(Value::as_array)
                .map(Vec::len);
            ui.label(format!(
                "Active API requests: {}",
                active
                    .map(|n| n.to_string())
                    .unwrap_or("Unavailable".into())
            ));
            for (label, total_key, rows_key) in [
                ("Queued jobs", "pending_jobs_total", "pending_jobs"),
                ("Running jobs", "inflight_jobs_total", "inflight_jobs"),
            ] {
                let value = workload_count(snapshot, total_key, rows_key)
                    .map(|(count, total)| {
                        format!(
                            "{}: {count}",
                            if total {
                                format!("{label} (server total)")
                            } else {
                                format!("{label} rows returned")
                            }
                        )
                    })
                    .unwrap_or_else(|| format!("{label}: Unavailable"));
                ui.label(value);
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
                ui.label(format!(
                    "{label}: {value}{}",
                    if metric_stale(snapshot, dependency) {
                        " (stale)"
                    } else {
                        ""
                    }
                ));
            }
        });
        ui.collapsing("Host capacity and accelerator telemetry", |ui| {
            render_hardware(ui, snapshot);
        });
        ui.collapsing("Recent request durations (ms)", |ui| {
            let samples = recent_durations(snapshot);
            if samples.is_empty() {
                ui.label("No recorded duration samples in this response");
                return;
            }
            let max = samples.iter().copied().fold(0.0, f64::max).max(1.0);
            ui.label(format!(
                "{} recorded samples · max {:.2} ms · server response window",
                samples.len(),
                max
            ));
            let (rect, _) = ui.allocate_exact_size(
                egui::vec2(ui.available_width().max(100.0), 85.0),
                egui::Sense::hover(),
            );
            let width = rect.width() / samples.len() as f32;
            let color = ui.visuals().selection.bg_fill;
            for (index, duration) in samples.iter().enumerate() {
                let height = (duration / max) as f32 * rect.height();
                let x = rect.left() + index as f32 * width;
                ui.painter().rect_filled(
                    egui::Rect::from_min_max(
                        egui::pos2(x, rect.bottom() - height),
                        egui::pos2(x + width * 0.8, rect.bottom()),
                    ),
                    0.0,
                    color,
                );
            }
        });
    }
    if matches!(view, "Hardware" | "GPU") {
        ui.group(|ui| render_hardware(ui, snapshot));
    }
    if view == "Overview" {
        ui.collapsing("Request telemetry", |ui| {
            ui.label(telemetry_line(snapshot));
        });
    }
    if matches!(
        view,
        "Overview" | "Runtime health" | "Models & search" | "Telemetry report"
    ) {
        ui.collapsing("Recorded token efficiency", |ui| {
            let obs = &snapshot["observability"];
            if obs["stale"] == true || obs["data_available"] != true {
                ui.label(
                    "Current aggregate unavailable or stale. No zero-value estimate inferred.",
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
                        estimate[key]
                            .as_f64()
                            .filter(|value| value.is_finite())
                            .map(|value| format!("${value:.4}"))
                            .unwrap_or_else(|| "Unknown".into())
                    };
                    ui.label(format!(
                        "Strict minimum estimate: {}",
                        amount("strict_min_usd")
                    ));
                    ui.label(format!("Realistic estimate: {}", amount("realistic_usd")));
                } else {
                    ui.label("Estimated savings unavailable for the selected profile");
                }
                ui.small(
                    "Profile changes affect this estimate only; Hub configuration stays unchanged.",
                );
            }
            for (label, key) in [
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
            ] {
                ui.label(format!("{label}: {}", crate::records::display(&obs[key])));
            }
        });
        ui.collapsing("Circuit breakers", |ui| {
            if let Some(rows) = snapshot["circuit_breakers"].as_object() {
                if rows.is_empty() {
                    ui.label("No circuit breaker records returned");
                }
                for (target, state) in rows.iter().take(100) {
                    ui.label(format!(
                        "{target}: open={} · failures={} · cooldown seconds={}",
                        crate::records::display(&state["open"]),
                        crate::records::display(&state["failures"]),
                        crate::records::display(&state["cooldown_remaining_seconds"])
                    ));
                }
            } else {
                ui.label("Unavailable");
            }
        });
    }
    if view == "Scheduler queue" {
        ui.label(format!(
            "Pending total: {} · truncated: {}",
            crate::records::display(&snapshot["scheduler"]["pending_jobs_total"]),
            crate::records::display(&snapshot["scheduler"]["pending_jobs_truncated"])
        ));
    }
    if view == "Commands" {
        ui.group(|ui| {
            ui.heading("Command runtime");
            let command = snapshot
                .pointer("/runtime_stats/commands")
                .unwrap_or(&Value::Null);
            for (label, key) in [
                ("Active", "active_count"),
                ("Executed", "executed"),
                ("Cache hits", "hits"),
                ("Cache misses", "misses"),
                ("Coalesced waiters", "coalesced_waiters"),
                ("Blocked", "blocked"),
            ] {
                ui.label(format!(
                    "{label}: {}",
                    crate::records::display(&command[key])
                ));
            }
            if let Some(reasons) = command["blocked_by_reason"].as_object() {
                ui.collapsing("Blocked by reason", |ui| {
                    for (reason, count) in reasons {
                        ui.label(format!("{reason}: {count}"));
                    }
                });
            }
        });
    }
    if view == "Process sessions" {
        ui.small("An unclean exit means no clean shutdown was recorded; the cause is unknown.");
    }
    if view == "Resident inventory" {
        ui.heading(format!(
            "Resident model inventory: {}",
            resident_inventory(snapshot)
        ));
    }
    if view == "Projects" {
        if let Some(projects) = snapshot.get("projects").and_then(Value::as_array) {
            ui.collapsing("Preprocessing progress (server estimate)", |ui| {
                for project in projects.iter().take(100) {
                    ui.label(project["root"].as_str().unwrap_or("Unknown project"));
                    if let Some(progress) = project_progress(project) {
                        ui.add(egui::ProgressBar::new(progress).show_percentage());
                    } else {
                        ui.label("Overall estimate unavailable");
                    }
                    let total = if project["phase"].as_str() == Some("inventory") {
                        None
                    } else {
                        count(project.get("files"))
                    };
                    for (label, key) in [
                        ("Hashed", "hashed_files"),
                        ("Code index", "code_index_files"),
                        ("RAG", "rag_files"),
                    ] {
                        let done = count(project.get(key));
                        let text = match (done, total) {
                            (Some(done), Some(total)) => format!("{done} / {total} files"),
                            (Some(done), None) => format!("{done} files · total pending"),
                            _ => "Unavailable".into(),
                        };
                        ui.small(format!("{label}: {text}"));
                    }
                }
                if projects.len() > 100 {
                    ui.label("Progress preview limited to 100 projects");
                }
            });
        }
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
        if obs["stale"] == true || obs["data_available"] != true {
            ui.colored_label(ui.visuals().warn_fg_color, "Aggregate freshness or availability is not established. Retained rows are not current runtime evidence.");
        }
        ui.small(format!(
            "Server metric scope: {}",
            crate::records::display(&obs["scope"])
        ));
    }
    if view == "Laya" {
        let runtime = &snapshot["laya_runtime"];
        let decisions = &snapshot["observability"]["laya_decisions"];
        let advisory = &decisions["by_mode"]["advisory"];
        ui.group(|ui| {
            ui.heading("Laya advisory runtime");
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
            ui.label(format!(
                "Runtime: {state} · verification: {}",
                crate::records::display(&runtime["runtime_verification"])
            ));
            for (label, value) in [
                ("Model configuration", &runtime["model_configuration"]),
                ("Inflight", &runtime["inflight"]),
                ("Idle unload (s)", &runtime["idle_unload_seconds"]),
                ("Recorded decisions", &decisions["records"]),
                ("Invalid records", &decisions["invalid_records"]),
                ("Advisory records", &advisory["records"]),
                (
                    "Uncalibrated estimates",
                    &advisory["uncalibrated_estimates"],
                ),
            ] {
                ui.label(format!("{label}: {}", crate::records::display(value)));
            }
            let coverage = &advisory["coverage"];
            if coverage["available"] == true {
                if let Some(rate) = coverage["rate"]
                    .as_f64()
                    .filter(|n| n.is_finite() && (0.0..=1.0).contains(n))
                {
                    ui.label(format!(
                        "Coverage: {:.1}% ({} / {} eligible decisions)",
                        rate * 100.0,
                        crate::records::display(&coverage["recorded_decisions"]),
                        crate::records::display(&coverage["eligible_decisions"])
                    ));
                } else {
                    ui.label("Coverage rate unavailable");
                }
            } else {
                ui.label(format!(
                    "Coverage unavailable: {}",
                    crate::records::display(&coverage["reason"])
                ));
            }
            let latency = &advisory["latency_ms"];
            if latency["available"] == true {
                for (label, key) in [
                    ("Mean latency (ms)", "mean"),
                    ("Inference mean (ms)", "inference_mean"),
                    ("Queue mean (ms)", "queue_wait_mean"),
                    ("Samples", "samples"),
                ] {
                    ui.label(format!(
                        "{label}: {}",
                        crate::records::display(&latency[key])
                    ));
                }
            } else {
                ui.label("Latency unavailable");
            }
        });
        ui.collapsing("Typed decision categories (reported counts)", |ui| {
            if let Some(categories) = decisions["counts_by_category"].as_object() {
                for (category, total) in categories.iter().take(100) {
                    let eligible = &advisory["eligible_by_category"][category];
                    let statuses = &advisory["counts_by_category_status"][category];
                    let baseline = &advisory["baseline_by_category"][category];
                    ui.collapsing(
                        format!("{category}: {}", crate::records::display(total)),
                        |ui| {
                            for (label, value) in [
                                ("Eligible", eligible),
                                ("Abstentions", &statuses["abstain"]),
                                ("Errors", &statuses["error"]),
                                ("Skipped", &statuses["skipped"]),
                                ("Baseline matched", &baseline["matched"]),
                                ("Baseline diverged", &baseline["diverged"]),
                            ] {
                                ui.label(format!("{label}: {}", crate::records::display(value)));
                            }
                        },
                    );
                }
                if categories.is_empty() {
                    ui.label("No category observations reported");
                }
            } else {
                ui.label("Unavailable");
            }
        });
    }
    if view == "Session briefing" {
        ui.group(|ui| {
            ui.heading("Repository session briefing");
            ui.label("Active tasks are a bounded server preview, not the complete task inventory.");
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
            ui.collapsing("Board summary", |ui| {
                if let Some(summary) = snapshot["board_summary"].as_object() {
                    for (key, value) in summary.iter().take(40) {
                        ui.label(format!("{key}: {}", crate::records::display(value)));
                    }
                } else {
                    ui.label("Unavailable");
                }
            });
            ui.collapsing("Plan preview", |ui| {
                if let Some(plans) = snapshot["plans"].as_array() {
                    for plan in plans.iter().take(100) {
                        ui.label(format!(
                            "{} · {} · {}",
                            crate::records::display(&plan["id"]),
                            crate::records::display(&plan["title"]),
                            crate::records::display(&plan["lifecycle"])
                        ));
                    }
                    if plans.len() > 100 {
                        ui.label("Display limited to 100 plans");
                    }
                    if plans.is_empty() {
                        ui.label("No plans returned");
                    }
                } else {
                    ui.label("Unavailable");
                }
            });
        });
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
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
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
                &json!({"observability":{"recent_http":[{"duration_ms":0.25},{},{"duration_ms":-1},{"duration_ms":"unknown"}]}})
            ),
            vec![0.25]
        );
    }
}
