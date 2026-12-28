//! Read-only diagnostic destinations. Task and repository identities stay
//! explicit; missing measurements never become reassuring zeroes.
#[path = "i18n/observability_details.rs"]
mod translations;

use super::*;

#[derive(Clone, Default)]
pub(super) struct State {
    task_id: String,
    board_id: String,
    section: String,
    swarm_state: String,
    pub(super) swarm_id: String,
    swarm_offset: u64,
    daemon_id: String,
    daemon_offset: u64,
    repair_offset: u64,
}

fn display_text(locale: crate::settings::Locale, value: &Value) -> String {
    match inspector::sanitized_record(value) {
        Value::Null => translations::text(locale, "Not reported").into(),
        Value::String(value) => value,
        value => value.to_string(),
    }
}

fn process_summary(ui: &mut egui::Ui, locale: crate::settings::Locale, row: &Value) {
    let status = row["status"].as_str().unwrap_or_default();
    let state = match status {
        "running" => translations::text(locale, "Running").to_owned(),
        "stopped" => translations::text(locale, "Stopped").to_owned(),
        "cleanup_unconfirmed" => translations::text(locale, "Cleanup unconfirmed").to_owned(),
        _ => display_text(locale, &row["status"]),
    };
    ui.strong(display_text(locale, &row["name"]));
    ui.label(format!("PID {}", display_text(locale, &row["pid"])));
    let color = if status == "cleanup_unconfirmed" {
        ui.visuals().warn_fg_color
    } else {
        theme::state_color(ui, status)
    };
    theme::badge(ui, &state, color);
    if let Some(code) = row["exit_code"].as_i64() {
        ui.label(format!("{} {code}", title(locale, "exit_code")));
    }
    if row["uptime_seconds"].is_number() {
        ui.small(format!("{} {}", translations::text(locale, "Uptime"), duration(&row["uptime_seconds"], locale)));
    }
    if status == "running" && row["ttl_remaining_seconds"].is_number() {
        ui.small(format!("{} {}", translations::text(locale, "Time left"), duration(&row["ttl_remaining_seconds"], locale)));
    }
}

fn number(value: &Value) -> String {
    value
        .as_u64()
        .map_or_else(|| "Unknown".into(), |n| n.to_string())
}

const MCP_CLIENTS: [(&str, &str, &str); 12] = [
    ("codex", "Codex (reported adapter)", "adapter_identity_unverified"),
    ("http_declared_codex", "Codex (HTTP declaration)", "protocol_declared_unverified"),
    ("claude", "Claude", "adapter_identity_unverified"),
    ("antigravity", "Antigravity", "adapter_identity_unverified"),
    ("cursor", "Cursor", "adapter_identity_unverified"),
    ("windsurf", "Windsurf", "adapter_identity_unverified"),
    ("devin", "Devin", "adapter_identity_unverified"),
    ("gemini_cli", "Gemini CLI", "adapter_identity_unverified"),
    ("opencode", "OpenCode", "adapter_identity_unverified"),
    ("vscode", "VS Code", "adapter_identity_unverified"),
    ("generic_mcp", "Generic MCP (unidentified)", "adapter_identity_unverified"),
    ("unknown", "Unknown client", "unknown"),
];

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct McpClientCounts {
    calls: u64,
    used: u64,
    failed: u64,
    blocked: u64,
    other_outcomes: u64,
}

type McpClientWindow = [Option<McpClientCounts>; MCP_CLIENTS.len()];

fn mcp_client_detail_enabled(data: &Value) -> Option<bool> {
    let measurement = &data["measurement"];
    if measurement["collection_enabled_now"] == false
        || measurement["activity_detail_included"] == false
    {
        return Some(false);
    }
    if measurement["collection_enabled_now"] == true
        && measurement["activity_detail_included"] == true
        && measurement["client_attribution"].as_str()
            == Some("adapter_or_protocol_declared_unverified")
    {
        return Some(true);
    }
    None
}

fn mcp_client_window(report: &Value, requested_days: u64) -> Option<McpClientWindow> {
    let days = report["days"].as_u64()?;
    if days == 0 || days > requested_days {
        return None;
    }
    let rows = report["mcp_clients"].as_array()?;
    if rows.len() > MCP_CLIENTS.len() {
        return None;
    }
    let mut result = [None; MCP_CLIENTS.len()];
    for row in rows {
        let client = row["client"].as_str()?;
        let attribution = row["client_attribution"].as_str()?;
        let index = MCP_CLIENTS.iter().position(|&(id, _, kind)| {
            id == client && kind == attribution
        })?;
        if result[index].is_some() {
            return None;
        }
        let calls = row["calls"].as_u64()?;
        let outcomes = row["outcomes"].as_object()?;
        let accounted = outcomes.values().try_fold(0_u64, |sum, value| {
            sum.checked_add(value.as_u64()?)
        })?;
        if calls != accounted {
            return None;
        }
        let outcome = |key: &str| outcomes.get(key).and_then(Value::as_u64).unwrap_or(0);
        result[index] = Some(McpClientCounts {
            calls,
            used: outcome("used"),
            failed: outcome("failed"),
            blocked: outcome("blocked"),
            other_outcomes: calls - outcome("used") - outcome("failed") - outcome("blocked"),
        });
    }
    Some(result)
}

fn mcp_action_group_coverage(report: &Value) -> Option<(u64, u64, bool)> {
    let status = &report["mcp_activity_status"];
    let returned = status["groups_returned"].as_u64()?;
    let total = status["groups_total"].as_u64()?;
    let truncated = status["truncated"].as_bool()?;
    if returned > total
        || returned > status["row_limit"].as_u64()?
        || returned != report["mcp_activity"].as_array()?.len() as u64
        || truncated != (returned < total)
    {
        return None;
    }
    Some((returned, total, truncated))
}

fn mcp_client_usage(ui: &mut egui::Ui, data: &Value, locale: crate::settings::Locale) {
    let tr = |key: &'static str| translations::text(locale, key);
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.strong(tr("MCP client calls"));
        match mcp_client_detail_enabled(data) {
            Some(false) => {
                ui.small(tr("Client activity detail is disabled."));
                return;
            }
            None => {
                ui.small(tr("Client activity totals are unavailable."));
                return;
            }
            Some(true) => {}
        }
        let reports = [&data["adoption"], &data["adoption_30d"]];
        let window = |report: &Value, requested_days, label: &'static str| {
            let totals = mcp_client_window(report, requested_days);
            let name = match report["days"].as_u64() {
                Some(actual) if totals.is_some() && actual < requested_days => {
                    format!("{} · {actual} {}", tr(label), tr("days in this report"))
                }
                _ => tr(label).to_owned(),
            };
            (name, totals)
        };
        let windows = [
            window(reports[0], 7, "7 days"),
            window(reports[1], 30, "30 days"),
        ];
        ui.small(tr("Recorded Hub calls, not all agent activity. Client identities are unverified."));
        ui.small(tr("Per-client totals include all recorded groups, even if action detail is truncated."));
        for (window_label, window) in &windows {
            if window.is_none() {
                ui.small(format!("{window_label}: {}", tr("Client activity totals are unavailable.")));
            } else if window.as_ref().is_some_and(|rows| rows.iter().all(Option::is_none)) {
                ui.small(format!("{window_label}: {}", tr("No recorded MCP calls")));
            }
        }
        for (index, &(_, label, _)) in MCP_CLIENTS.iter().enumerate() {
            if !windows.iter().any(|(_, window)| {
                window.as_ref().is_some_and(|rows| rows[index].is_some())
            }) {
                continue;
            }
            ui.separator();
            ui.strong(tr(label));
            let columns = if ui.available_width() >= 560.0 { 2 } else { 1 };
            for group in windows.chunks(columns) {
                ui.columns(group.len(), |columns| {
                    for (ui, (window_label, window)) in columns.iter_mut().zip(group) {
                        let Some(rows) = window else { continue };
                        let Some(counts) = rows[index] else {
                            ui.small(format!("{window_label}: {}", tr("No recorded MCP calls")));
                            continue;
                        };
                        ui.horizontal_wrapped(|ui| {
                            ui.small(window_label.as_str());
                            ui.strong(format!("{} {}", counts.calls, tr("Calls")));
                        });
                        let parts = [
                            (tr("Used"), counts.used, outcome_color(ui, "used")),
                            (tr("Failed"), counts.failed, outcome_color(ui, "failed")),
                            (tr("Blocked"), counts.blocked, outcome_color(ui, "blocked")),
                            (tr("Other outcomes"), counts.other_outcomes, theme::muted(ui)),
                        ];
                        theme::distribution_track(ui, &parts);
                        ui.horizontal_wrapped(|ui| {
                            for (label, count, color) in parts {
                                if count > 0 {
                                    ui.label(egui::RichText::new(format!("{label} · {count}")).small().color(color));
                                }
                            }
                        });
                    }
                });
            }
        }
        for ((window_label, window), report) in windows.iter().zip(reports) {
            if window.is_none() {
                continue;
            }
            if let Some((returned, total, truncated)) = mcp_action_group_coverage(report) {
                ui.small(format!(
                    "{window_label}: {} {returned}/{total}{}",
                    tr("MCP action groups returned"),
                    if truncated { tr(" · truncated") } else { "" },
                ));
            } else {
                ui.small(format!("{window_label}: {}", tr("MCP action detail coverage unavailable.")));
            }
        }
    });
}

fn task_capability_status(ui: &egui::Ui, state: Option<&str>) -> (&'static str, egui::Color32) {
    match state {
        Some("green") => ("Eligible", theme::status_color(ui, Some(true))),
        Some("amber") => ("Conditional", ui.visuals().warn_fg_color),
        Some("red") => ("Unavailable", ui.visuals().error_fg_color),
        Some("grey") | None => ("Unknown", theme::muted(ui)),
        Some(_) => ("Unknown", theme::muted(ui)),
    }
}

fn repair_delay(ms: f64, czech: bool) -> String {
    let text = if ms >= 60_000.0 {
        let seconds = (ms / 1000.0).round() as u64;
        format!("{} min {} s", seconds / 60, seconds % 60)
    } else if ms >= 1000.0 {
        format!("{:.1} s", ms / 1000.0)
    } else if ms > 0.0 && ms < 1.0 {
        "<1 ms".into()
    } else {
        format!("{ms:.0} ms")
    };
    if czech { text.replace('.', ",") } else { text }
}

fn repair_group(item: &Value) -> usize {
    match item["kind"].as_str() {
        Some("error" | "endpoint_error_rate") => 1,
        Some("endpoint_latency" | "endpoint_queue") => 2,
        Some("hub" | "component") => 3,
        _ => 4,
    }
}

fn repair_count(data: &Value, key: &str) -> String {
    let sources: &[&str] = match key {
        "observed_routes_7d" | "error_groups_total" => &["telemetry_available"],
        "registered_routes" => &["endpoint_stats_available"],
        "unobserved_route_count" => &["telemetry_available", "endpoint_stats_available"],
        _ => return "Unknown".into(),
    };
    if sources.iter().any(|source| data[*source] == false) {
        return "Unavailable".into();
    }
    if sources.iter().any(|source| data[*source] != true) {
        return "Unknown".into();
    }
    number(&data["coverage"][key])
}

/// Shorten the ISO timestamp emitted by the source without inventing a local
/// timezone. Exact seconds, fractions and offset remain in the caller's hover.
fn concise_iso_timestamp(value: &str, locale: crate::settings::Locale) -> Option<String> {
    if value.get(4..5)? != "-"
        || value.get(7..8)? != "-"
        || !matches!(value.get(10..11)?, "T" | " ")
        || value.get(13..14)? != ":"
        || value.get(16..17)? != ":"
    {
        return None;
    }
    let year = value.get(..4)?.parse::<u32>().ok()?;
    let month = value.get(5..7)?.parse::<usize>().ok()?;
    let day = value.get(8..10)?.parse::<u32>().ok()?;
    let hour = value.get(11..13)?.parse::<u32>().ok()?;
    let minute = value.get(14..16)?.parse::<u32>().ok()?;
    let second = value.get(17..19)?.parse::<u32>().ok()?;
    let leap = year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400));
    let max_day = match month {
        2 if leap => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        1..=12 => 31,
        _ => return None,
    };
    if year == 0 || day == 0 || day > max_day || hour > 23 || minute > 59 || second > 59 {
        return None;
    }
    let suffix = value.get(19..)?;
    let zone = if let Some(fraction) = suffix.strip_prefix('.') {
        let digits = fraction.bytes().take_while(u8::is_ascii_digit).count();
        if digits == 0 {
            return None;
        }
        fraction.get(digits..)?
    } else {
        suffix
    };
    let zone = match zone {
        "Z" | "+00:00" => " UTC".into(),
        "" => String::new(),
        zone if zone.len() == 6
            && matches!(zone.get(..1)?, "+" | "-")
            && zone.get(3..4)? == ":" =>
        {
            if zone.get(1..3)?.parse::<u32>().ok()? > 23
                || zone.get(4..6)?.parse::<u32>().ok()? > 59
            {
                return None;
            }
            format!(" UTC{zone}")
        }
        _ => return None,
    };
    let months = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let czech_months = [
        "led", "úno", "bře", "dub", "kvě", "čvn", "čvc", "srp", "zář", "říj", "lis", "pro",
    ];
    Some(format!(
        "{day} {} {year} · {hour:02}:{minute:02}{zone}",
        if locale == crate::settings::Locale::Czech {
            czech_months[month - 1]
        } else {
            months[month - 1]
        }
    ))
}

fn timestamp(field: &str, value: &Value, locale: crate::settings::Locale) -> String {
    if let Some(timestamp) = value
        .as_str()
        .and_then(|value| concise_iso_timestamp(value, locale))
    {
        return timestamp;
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|time| time.as_secs_f64());
    records::relative_time(
        if field == "generated_at" {
            "timestamp"
        } else {
            field
        },
        value,
        now,
    )
    .map(|relative| localize_relative_time(&relative, locale))
    .unwrap_or_else(|| display_text(locale, value))
}

fn localize_relative_time(value: &str, locale: crate::settings::Locale) -> String {
    if locale != crate::settings::Locale::Czech {
        return value.to_owned();
    }
    if value == "Just now" {
        return "Právě teď".into();
    }
    let (future, body) = if let Some(body) = value.strip_prefix("In ") {
        (true, body)
    } else if let Some(body) = value.strip_suffix(" ago") {
        (false, body)
    } else {
        return value.to_owned();
    };
    let Some((amount, unit)) = body.split_once(' ') else {
        return value.to_owned();
    };
    let unit = match unit {
        "sec" => "s",
        "min" => "min",
        "hr" => "h",
        "day" | "days" => "dní",
        _ => return value.to_owned(),
    };
    if future {
        format!("Za {amount} {unit}")
    } else {
        format!("Před {amount} {unit}")
    }
}

fn duration(value: &Value, locale: crate::settings::Locale) -> String {
    match value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
    {
        Some(seconds) if seconds < 60.0 => {
            format!("{seconds:.0} {}", translations::text(locale, "sec"))
        }
        Some(seconds) if seconds < 3600.0 => format!(
            "{:.1} {}",
            seconds / 60.0,
            translations::text(locale, "min")
        ),
        Some(seconds) => format!(
            "{:.1} {}",
            seconds / 3600.0,
            translations::text(locale, "hr")
        ),
        None => translations::text(locale, "Not reported").into(),
    }
}

const DETAIL_TITLES: &[(&str, &str, &str)] = &[
    ("summary", "Summary", "Shrnutí"),
    ("goal", "Goal", "Cíl"),
    ("next_step", "Next step", "Další krok"),
    ("status", "Status", "Stav"),
    ("repo", "Repository", "Repozitář"),
    ("tasks", "Tasks", "Úlohy"),
    ("rag", "RAG", "RAG"),
    ("commands", "Commands", "Příkazy"),
    ("coord", "Coordination", "Koordinace"),
    ("artifacts", "Artifacts", "Artefakty"),
    (
        "code_intelligence",
        "Code intelligence",
        "Inteligence nad kódem",
    ),
    ("preprocessing", "Preprocessing", "Předzpracování"),
    ("subagents", "Subagents", "Subagenti"),
    ("agent_os", "Agent OS", "Agent OS"),
    (
        "work_orchestrator",
        "Work orchestrator",
        "Orchestrace práce",
    ),
    ("vision", "Vision", "Vizuální analýza"),
    ("receipt_id", "Receipt ID", "ID potvrzení"),
    ("model_digest", "Model digest", "Kontrolní součet modelu"),
    ("author", "Author", "Autor"),
    ("updated_at", "Updated", "Aktualizováno"),
    ("version", "Version", "Verze"),
    ("test_command", "Test command", "Testovací příkaz"),
    ("daemon_id", "Daemon ID", "ID démona"),
    ("owner_id", "Owner ID", "ID vlastníka"),
    ("uptime_seconds", "Uptime", "Doba běhu"),
    (
        "ttl_remaining_seconds",
        "Remaining TTL",
        "Zbývající doba platnosti",
    ),
    ("exit_code", "Exit code", "Návratový kód"),
    (
        "tree_control_capability",
        "Process tree control capability",
        "Schopnost řízení stromu procesů",
    ),
    (
        "process_tree_stopped",
        "Process tree stopped",
        "Strom procesů zastaven",
    ),
    ("generated_at", "Generated", "Vytvořeno"),
    (
        "endpoint_error_rate",
        "Endpoint error rate",
        "Míra chyb endpointu",
    ),
    (
        "error_groups_total",
        "Total error groups",
        "Celkový počet skupin chyb",
    ),
    (
        "max_audio_seconds",
        "Maximum audio duration",
        "Maximální délka zvuku",
    ),
    (
        "max_context_tokens",
        "Maximum context tokens",
        "Maximální počet tokenů kontextu",
    ),
    (
        "max_input_tokens",
        "Maximum input tokens",
        "Maximální počet vstupních tokenů",
    ),
    ("max_items", "Maximum items", "Maximální počet položek"),
    (
        "max_output_tokens",
        "Maximum output tokens",
        "Maximální počet výstupních tokenů",
    ),
    (
        "max_payload_bytes",
        "Maximum payload bytes",
        "Maximální velikost obsahu v bajtech",
    ),
    ("p95_total_ms", "P95 total time", "Celkový čas P95"),
    (
        "unobserved_route_count",
        "Unobserved routes",
        "Počet nepozorovaných tras",
    ),
];

fn title(locale: crate::settings::Locale, key: &str) -> String {
    if let Some((_, english, czech)) = DETAIL_TITLES
        .iter()
        .find(|(field, _, _)| key.eq_ignore_ascii_case(field))
    {
        return match locale {
            crate::settings::Locale::English => (*english).into(),
            crate::settings::Locale::Czech => (*czech).into(),
        };
    }

    let words = key.replace('_', " ");
    let mut chars = words.chars();
    chars.next().map_or_else(String::new, |c| {
        c.to_uppercase().collect::<String>() + chars.as_str()
    })
}

fn swarm_state_label(locale: crate::settings::Locale, state: &str) -> String {
    let label = match state {
        "PENDING" => "Pending",
        "CODING" => "Coding",
        "TESTING" => "Testing",
        "REVIEWING" => "Reviewing",
        "COMPLETED" => "Completed",
        "FAILED" => "Failed",
        _ => return title(locale, state),
    };
    translations::text(locale, label).into()
}

fn metric_row(
    ui: &mut egui::Ui,
    values: &[(&'static str, String, &'static str)],
    locale: crate::settings::Locale,
) {
    let count = if ui.available_width() >= 560.0 { 4 } else { 2 };
    for row in values.chunks(count) {
        ui.columns(row.len(), |columns| {
            for (ui, (label, value, note)) in columns.iter_mut().zip(row) {
                theme::card(ui).inner_margin(12).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 4.0;
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(translations::text(locale, label))
                                .size(11.0)
                                .color(theme::muted(ui)),
                        )
                        .truncate(),
                    )
                    .on_hover_text(translations::text(locale, label));
                    let unavailable =
                        matches!(value.as_str(), "Unknown" | "Not reported" | "Unavailable");
                    let value = match value.as_str() {
                        "Unknown" => translations::text(locale, "Unknown").to_owned(),
                        "Not reported" => translations::text(locale, "Not reported").to_owned(),
                        "Unavailable" => translations::text(locale, "Unavailable").to_owned(),
                        _ => value.clone(),
                    };
                    ui.add(
                        egui::Label::new(
                            theme::title(&value, if unavailable { 17.0 } else { 24.0 }).color(
                                if unavailable {
                                    theme::muted(ui)
                                } else {
                                    match *label {
                                        "Failures" | "Error groups" if value != "0" => ui.visuals().error_fg_color,
                                        "Blocked" | "Unobserved routes" if value != "0" => ui.visuals().warn_fg_color,
                                        "Local use" | "Observed routes" => theme::series_color(ui, 0),
                                        _ => ui.visuals().text_color(),
                                    }
                                },
                            ),
                        )
                        .truncate(),
                    )
                    .on_hover_text(format!("{value} · {}", translations::text(locale, note)));
                });
            }
        });
        ui.add_space(6.0);
    }
}

fn evidence(ui: &mut egui::Ui, locale: crate::settings::Locale, value: &Value) {
    let value = inspector::sanitized_record(value);
    if let Some(fields) = value.as_object() {
        let mut fields: Vec<_> = fields.iter().collect();
        fields.sort_by_key(|(key, _)| match key.to_ascii_lowercase().as_str() {
            "summary" => 0,
            "goal" => 1,
            "next_step" => 2,
            _ => 3,
        });
        for (key, value) in fields {
            if value.is_object() || value.is_array() {
                egui::CollapsingHeader::new(title(locale, key))
                    .id_salt(key)
                    .show(ui, |ui| {
                        inspector::render_record(ui, locale, key, value);
                    });
            } else {
                ui.horizontal_wrapped(|ui| {
                    ui.label(egui::RichText::new(title(locale, key)).color(theme::muted(ui)));
                    ui.add(
                        egui::Label::new(display_text(locale, value))
                            .wrap()
                            .selectable(true),
                    );
                });
            }
        }
    } else {
        ui.add(
            egui::Label::new(display_text(locale, &value))
                .wrap()
                .selectable(true),
        );
    }
}

const OUTCOMES: &[(&str, &str)] = &[
    ("recommended", "Recommended"),
    ("used", "Used"),
    ("bypassed", "Bypassed"),
    ("fallback_used", "Fallback"),
    ("blocked", "Blocked"),
    ("failed", "Failed"),
];

fn outcome_color(ui: &egui::Ui, key: &str) -> egui::Color32 {
    match key {
        "used" => theme::status_color(ui, Some(true)),
        "blocked" => ui.visuals().warn_fg_color,
        "failed" => ui.visuals().error_fg_color,
        "bypassed" => theme::muted(ui),
        "fallback_used" => egui::Color32::from_rgb(175, 135, 223),
        _ => theme::accent(ui),
    }
}

#[derive(Debug)]
struct DailySample<'a> {
    day: &'a str,
    counts: [Option<u64>; 6],
    total: Option<u64>,
}

fn daily_samples(daily: &[Value]) -> Vec<DailySample<'_>> {
    daily
        .iter()
        .filter_map(|row| {
            let day = row["day"].as_str().filter(|day| !day.trim().is_empty())?;
            let counts = std::array::from_fn(|index| row[OUTCOMES[index].0].as_u64());
            // The source supplies all six outcomes, including explicit zeroes.
            // An absent/malformed outcome is an incomplete day, never a zero bar.
            let total = counts
                .iter()
                .try_fold(0_u64, |total, count| total.checked_add((*count)?));
            Some(DailySample { day, counts, total })
        })
        .collect()
}

fn daily_chart(ui: &mut egui::Ui, daily: &[Value], locale: crate::settings::Locale) {
    let rows = daily_samples(daily);
    let measured = rows.iter().filter(|row| row.total.is_some()).count();
    if measured == 0 {
        ui.label(theme::title(
            translations::text(locale, "Daily history unavailable"),
            13.0,
        ));
        ui.small(translations::text(
            locale,
            "No complete daily measurements were returned.",
        ));
        return;
    }
    let maximum = rows.iter().filter_map(|row| row.total).max().unwrap_or(0);
    let first_day = rows.iter().map(|row| row.day).min().unwrap_or_default();
    let last_day = rows.iter().map(|row| row.day).max().unwrap_or_default();
    ui.label(format!(
        "{} – {} UTC · {}",
        first_day,
        last_day,
        translations::text(locale, "Events / day"),
    ));
    ui.horizontal_wrapped(|ui| {
        for (key, label) in OUTCOMES {
            theme::badge(
                ui,
                translations::text(locale, label),
                outcome_color(ui, key),
            );
        }
    });
    let width = ui.available_width();
    let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 164.0), egui::Sense::hover());
    let plot = egui::Rect::from_min_max(
        rect.min + egui::vec2(44.0, 26.0),
        rect.max - egui::vec2(0.0, 24.0),
    );
    for (fraction, value) in [(0.0, maximum), (0.5, maximum / 2), (1.0, 0)] {
        if maximum == 0 && fraction != 1.0 {
            continue;
        }
        let y = plot.top() + plot.height() * fraction;
        ui.painter().line_segment(
            [egui::pos2(plot.left(), y), egui::pos2(plot.right(), y)],
            ui.visuals().widgets.noninteractive.bg_stroke,
        );
        ui.painter().text(
            egui::pos2(plot.left() - 7.0, y),
            egui::Align2::RIGHT_CENTER,
            value.to_string(),
            egui::FontId::proportional(10.0),
            theme::muted(ui),
        );
    }
    ui.painter().text(
        rect.left_top(),
        egui::Align2::LEFT_TOP,
        translations::text(locale, "Events / day"),
        egui::FontId::proportional(11.0),
        theme::muted(ui),
    );
    let step = plot.width() / rows.len() as f32;
    let label_every = (54.0 / step.max(1.0)).ceil().max(1.0) as usize;
    for (index, row) in rows.iter().enumerate() {
        let x = plot.left() + step * index as f32;
        let center = x + step / 2.0;
        let mut y = plot.bottom();
        let mut tooltip = row.day.to_owned();
        for ((key, label), count) in OUTCOMES.iter().zip(row.counts) {
            tooltip.push_str(&format!(
                "\n{}: {}",
                translations::text(locale, label),
                count.map_or_else(
                    || translations::text(locale, "Not reported").into(),
                    |count| count.to_string()
                )
            ));
            if let (Some(_), Some(count)) = (row.total, count) {
                let height = if maximum > 0 {
                    (plot.height() as f64 * count as f64 / maximum as f64) as f32
                } else {
                    0.0
                };
                if height > 0.0 {
                    ui.painter().rect_filled(
                        egui::Rect::from_min_max(
                            egui::pos2(x + step * 0.18, y - height),
                            egui::pos2(x + step * 0.82, y),
                        ),
                        2.0,
                        outcome_color(ui, key),
                    );
                }
                y -= height;
            }
        }
        if row.total.is_none() {
            tooltip.push_str(&format!(
                "\n{}",
                translations::text(locale, "Incomplete day · excluded from the chart")
            ));
            ui.painter().text(
                egui::pos2(center, plot.bottom() - 4.0),
                egui::Align2::CENTER_BOTTOM,
                "?",
                egui::FontId::proportional(14.0),
                theme::muted(ui),
            );
        } else if row.total == Some(0) {
            ui.painter().circle_stroke(
                egui::pos2(center, plot.bottom()),
                2.5,
                egui::Stroke::new(1.0, theme::muted(ui)),
            );
        }
        if index % label_every == 0 {
            let short = row.day.get(5..).unwrap_or(row.day);
            ui.painter().text(
                egui::pos2(center, plot.bottom() + 8.0),
                egui::Align2::CENTER_TOP,
                short,
                egui::FontId::proportional(10.0),
                theme::muted(ui),
            );
        }
        let bar = egui::Rect::from_min_max(
            egui::pos2(x, plot.top()),
            egui::pos2(x + step, plot.bottom()),
        );
        let response = ui.interact(
            bar,
            ui.make_persistent_id(("usage_day", index, row.day)),
            egui::Sense::hover(),
        );
        response.widget_info(|| {
            egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), &tooltip)
        });
        response.on_hover_text(tooltip);
    }
    if maximum == 0 {
        ui.small(translations::text(
            locale,
            "All reported daily outcomes are zero.",
        ));
    }
    if measured != rows.len() {
        ui.small(
            translations::text(
                locale,
                "{} days have incomplete measurements and are excluded.",
            )
            .replace("{}", &(rows.len() - measured).to_string()),
        );
    }
    egui::CollapsingHeader::new(translations::text(locale, "Daily values"))
        .id_salt("workflow_daily_values")
        .show(ui, |ui| {
            egui::Grid::new("workflow_daily_values_table")
                .num_columns(2)
                .striped(true)
                .show(ui, |ui| {
                    ui.strong(translations::text(locale, "Date (UTC)"));
                    ui.strong(translations::text(locale, "Events / day"));
                    ui.end_row();
                    for row in &rows {
                        ui.label(row.day);
                        ui.label(row.total.map_or_else(
                            || translations::text(locale, "Not reported").into(),
                            |total| total.to_string(),
                        ));
                        ui.end_row();
                    }
                });
        });
    ui.small(translations::text(
        locale,
        "Outcome events; one workflow can record several outcomes.",
    ));
}

fn distribution(ui: &mut egui::Ui, heading: &str, rows: &Value, label_key: &str, locale: crate::settings::Locale) {
    let Some(rows) = rows.as_array() else { return };
    if rows.is_empty() {
        return;
    }
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.strong(heading);
        let max = rows
            .iter()
            .filter_map(|row| row["count"].as_u64())
            .max()
            .unwrap_or(0);
        for row in rows {
            let count = row["count"].as_u64();
            ui.horizontal_wrapped(|ui| {
                ui.label(display_text(locale, &row[label_key]));
                ui.strong(count.map_or_else(|| translations::text(locale, "Unknown").to_owned(), |n| n.to_string()));
            });
            if let Some(count) = count {
                theme::meter(ui, if max > 0 {
                        count as f32 / max as f32
                    } else {
                        0.0
                    }, None, ui.available_width(), theme::accent(ui));
            }
        }
    });
}

/// Configuration flags never stand in for the backend's qualified task rows.
fn execution_tasks(data: &Value) -> Option<&serde_json::Map<String, Value>> {
    let manifest = &data["execution_capabilities"];
    if manifest["schema_version"].as_u64() != Some(2)
        || manifest["generation_id"].as_str().is_none_or(str::is_empty)
    {
        return None;
    }
    if let Some(advertised) = data["capability_generation"].as_str() {
        if Some(advertised) != manifest["generation_id"].as_str() {
            return None;
        }
    }
    manifest["tasks"].as_object()
}

fn capability_state(cell: &Value) -> (&'static str, &'static str) {
    match cell["state"].as_str() {
        Some("green")
            if cell["routes"]
                .as_array()
                .is_some_and(|routes| !routes.is_empty()) =>
        {
            ("green", "Eligible")
        }
        Some("amber") => ("amber", "Conditional"),
        Some("red") => ("red", "Unavailable"),
        _ => ("grey", "Unknown"),
    }
}

fn capability_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "green" => theme::status_color(ui, Some(true)),
        "amber" => ui.visuals().warn_fg_color,
        "red" => ui.visuals().error_fg_color,
        _ => theme::muted(ui),
    }
}

/// Operational eligibility is a different API field from historical quality
/// (green/amber/red/grey). Never turn old evaluation evidence into permission.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum OperationalAvailability {
    Available,
    HardwareLimited,
    Disabled,
    RuntimeUnavailable,
    Unknown,
}

impl OperationalAvailability {
    fn label(self) -> &'static str {
        match self {
            Self::Available => "Available to attempt",
            Self::HardwareLimited => "Hardware limited",
            Self::Disabled => "Disabled by settings",
            Self::RuntimeUnavailable => "Runtime unavailable",
            Self::Unknown => "Unknown",
        }
    }

    fn color(self, ui: &egui::Ui) -> egui::Color32 {
        match self {
            Self::Available => theme::status_color(ui, Some(true)),
            Self::HardwareLimited => ui.visuals().warn_fg_color,
            Self::Disabled | Self::Unknown => theme::muted(ui),
            Self::RuntimeUnavailable => ui.visuals().error_fg_color,
        }
    }
}

fn operational_availability(cell: &Value) -> OperationalAvailability {
    use OperationalAvailability::*;
    match (
        cell["available"].as_bool(),
        cell["operational_state"].as_str(),
        cell["reason"].as_str(),
    ) {
        (Some(true), Some("available"), None) => Available,
        (Some(false), Some("profile_blocked"), _)
        | (Some(false), Some("feature_disabled"), Some("hardware_profile_below_minimum")) => {
            HardwareLimited
        }
        (Some(false), Some("feature_disabled"), _) => Disabled,
        (Some(false), Some("runtime_not_ready" | "backend_unavailable" | "model_unavailable"), _) => {
            RuntimeUnavailable
        }
        _ => Unknown,
    }
}

fn hardware_profile_key(value: &Value) -> Option<&str> {
    value.as_str().filter(|value| {
        matches!(*value, "cpu" | "integrated" | "low" | "balanced" | "medium" | "high" | "max")
    })
}

fn operational_profile(data: &Value) -> Option<&str> {
    let nested = hardware_profile_key(&data["hardware"]["profile"]);
    let top = hardware_profile_key(&data["hardware_profile"]);
    match (nested, top) {
        (Some(a), Some(b)) if a != b => None,
        (Some(profile), _) | (_, Some(profile)) => Some(profile),
        _ => None,
    }
}

fn profile_display(locale: crate::settings::Locale, profile: Option<&str>) -> &'static str {
    translations::text(locale, match profile {
        Some("cpu") => "CPU only",
        Some("integrated") => "Integrated",
        Some("low") => "Low",
        Some("balanced") => "Balanced",
        Some("medium") => "Medium",
        Some("high") => "High",
        Some("max") => "Maximum",
        _ => "Not reported",
    })
}

fn operational_reason(cell: &Value, locale: crate::settings::Locale) -> String {
    use OperationalAvailability::*;
    if operational_availability(cell) == Unknown {
        return translations::text(locale, "Availability was not reported consistently. Refresh to check.").into();
    }
    let label = match cell["reason"].as_str() {
        Some("hardware_profile_below_minimum") => "This action needs a higher hardware profile.",
        Some("feature_disabled") => "The feature is switched off in configuration.",
        Some("tasks_disabled" | "model_tasks_disabled") => "Local model tasks are disabled by configuration.",
        Some("no_configured_local_model") => "No local model is configured for this action.",
        Some("rag_disabled") => "Local knowledge retrieval is disabled.",
        Some("local_models_disabled") => "Local models are disabled.",
        Some("reranker_disabled") => "Result reranking is disabled.",
        Some("reranker_backend_unavailable") => "The reranking runtime is unavailable.",
        Some("embedding_model_unconfigured" | "reranker_model_unconfigured") => {
            "The required retrieval model is not configured."
        }
        Some(_) => return format!(
            "{}: {}",
            translations::text(locale, "Reported reason"),
            display_text(locale, &cell["reason"])
        ),
        None => match operational_availability(cell) {
            HardwareLimited => "This action needs a higher hardware profile.",
            Disabled => "The feature is switched off in configuration.",
            RuntimeUnavailable => "The runtime or model is not ready.",
            _ => "The source did not report an eligibility reason.",
        },
    };
    translations::text(locale, label).into()
}

fn operational_action_label(locale: crate::settings::Locale, value: &Value) -> Option<String> {
    let action = value.as_str().filter(|action| !action.trim().is_empty())?;
    let label = match action {
        "delegate" => "Advisory tasks",
        "explore" => "Explore",
        "reason" => "Reasoning",
        "review" => "Review",
        "second_opinion" => "Second opinion",
        "continue" => "Continue",
        "batch" => "Batch",
        "complete_code" => "Complete code",
        "scaffold" => "Scaffold",
        "speculative_draft" => "Draft code changes",
        "submit" => "Submit work order",
        "classify" => "Classification",
        "extract" => "Extraction",
        "summarize" => "Summarization",
        _ => return Some(display_text(locale, value)),
    };
    Some(translations::text(locale, label).into())
}

fn operational_capability_cards(ui: &mut egui::Ui, locale: crate::settings::Locale, data: &Value) {
    use OperationalAvailability::*;
    let Some(capabilities) = data["capabilities"].as_object().filter(|rows| !rows.is_empty()) else {
        ui.small(translations::text(locale, "Current capability availability was not reported. Refresh to check."));
        return;
    };

    ui.add_space(8.0);
    theme::section_heading(
        ui,
        translations::text(locale, "What this device can do"),
        if locale == crate::settings::Locale::Czech {
            "Připravenost modelu a volné prostředky se ověřují při každém požadavku."
        } else {
            "Model readiness and resources are checked for each request."
        },
    );
    ui.horizontal_wrapped(|ui| {
        theme::badge(
            ui,
            &format!(
                "{} {}",
                translations::text(locale, "Active profile:"),
                profile_display(locale, operational_profile(data)),
            ),
            theme::accent(ui),
        );
        if capabilities.len() > 1 {
            let parts = [RuntimeUnavailable, HardwareLimited, Disabled, Unknown, Available]
                .into_iter().filter_map(|availability| {
                    let count = capabilities.values().filter(|cell| operational_availability(cell) == availability).count();
                    (count > 0).then(|| (translations::text(locale, availability.label()), count as u64, availability.color(ui)))
                }).collect::<Vec<_>>();
            if parts.len() > 1 {
                theme::distribution_track(ui, &parts);
            }
        }
    });
    // Show blocked and unverified capabilities before the ready inventory.
    // Label each group once, retaining each row's own reason and minimum.
    for availability in [RuntimeUnavailable, HardwareLimited, Disabled, Unknown, Available] {
        let rows: Vec<_> = capabilities.iter()
            .filter(|(_, cell)| operational_availability(cell) == availability)
            .collect();
        if rows.is_empty() {
            continue;
        }
        let color = availability.color(ui);
        ui.add_space(6.0);
        ui.horizontal_wrapped(|ui| {
            theme::badge(ui, translations::text(locale, availability.label()), color);
            ui.strong(rows.len().to_string());
        });
        let columns = if ui.available_width() >= 740.0 && rows.len() > 1 { 2 } else { 1 };
        for row in rows.chunks(columns) {
            ui.columns(columns, |cells| {
                for (column, &(id, cell)) in cells.iter_mut().zip(row) {
                    theme::card(column).inner_margin(9).show(column, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.spacing_mut().item_spacing.y = 3.0;
                        ui.horizontal_wrapped(|ui| {
                            ui.strong(translations::capability_task_label(locale, id)).on_hover_text(id.as_str());
                            ui.small(format!(
                                "{} {}",
                                translations::text(locale, "Minimum profile:"),
                                profile_display(locale, hardware_profile_key(&cell["minimum_profile"])),
                            ));
                            match cell["provider_readiness"].as_str() {
                                Some("loaded" | "verified_loaded") => {
                                    ui.small(translations::text(locale, "Provider loaded"));
                                }
                                Some("warming") => {
                                    ui.small(translations::text(locale, "Provider starting"));
                                }
                                _ => {}
                            }
                        });
                        if availability != Available {
                            ui.add(egui::Label::new(operational_reason(cell, locale)).wrap());
                        } else {
                            let actions = ["eligible_actions", "eligible_kinds"].into_iter()
                                .filter_map(|key| cell[key].as_array()).flatten()
                                .filter_map(|value| operational_action_label(locale, value)).collect::<Vec<_>>();
                            if !actions.is_empty() {
                                ui.add(egui::Label::new(egui::RichText::new(format!(
                                    "{} {}",
                                    translations::text(locale, "Enabled actions:"),
                                    actions.join(", ")
                                )).small()).wrap());
                            }
                        }
                    });
                }
            });
        }
    }
    ui.add_space(8.0);
}

fn capability_reason(cell: &Value, locale: crate::settings::Locale) -> String {
    if cell["state"] == "green" && capability_state(cell).0 == "grey" {
        return translations::text(
            locale,
            "No eligible execution route was reported. Refresh the capability snapshot.",
        )
        .into();
    }
    match cell["reason"].as_str() {
        Some("qualified_and_measured") => {
            translations::text(locale, "Task qualification and host measurements match.").into()
        }
        Some("compatible_host_envelope_missing") => translations::text(
            locale,
            "Task evidence is qualified; compatible host measurements are missing.",
        )
        .into(),
        Some("qualification_or_installation_unavailable") => translations::text(
            locale,
            "Qualification or an installation prerequisite is unavailable.",
        )
        .into(),
        Some("tasks_disabled") => {
            translations::text(locale, "Local model tasks are disabled by configuration.").into()
        }
        Some("insufficient_task_evidence") => translations::text(
            locale,
            "Current task qualification evidence is missing or insufficient.",
        )
        .into(),
        Some(reason) => format!(
            "{}: {reason}",
            translations::text(locale, "Reported reason")
        ),
        None => {
            translations::text(locale, "The source did not report an eligibility reason.").into()
        }
    }
}

fn capability_quality(cell: &Value, locale: crate::settings::Locale) -> String {
    match cell["quality"].as_str().map(str::trim).map(str::to_ascii_lowercase).as_deref() {
        Some("unknown") => translations::text(locale, "Unknown").into(),
        Some("not reported" | "not_reported") | None => {
            translations::text(locale, "Not reported").into()
        }
        Some("unavailable") => translations::text(locale, "Unavailable").into(),
        _ => display_text(locale, &cell["quality"]),
    }
}

fn capability_envelope(route: &Value, locale: crate::settings::Locale) -> String {
    let limits = &route["limits"];
    let mut parts = vec![
        format!(
            "{} ≤ {} {}",
            translations::text(locale, "Input"),
            number(&limits["max_input_tokens"]),
            translations::text(locale, "tokens")
        ),
        format!(
            "{} ≤ {} {}",
            translations::text(locale, "Output"),
            number(&limits["max_output_tokens"]),
            translations::text(locale, "tokens")
        ),
        format!(
            "{} ≤ {} {}",
            translations::text(locale, "Context"),
            number(&limits["max_context_tokens"]),
            translations::text(locale, "tokens")
        ),
    ];
    for (field, label) in [
        ("max_labels", "labels"),
        ("max_fields", "fields"),
        ("max_images", "images"),
        ("max_audio_seconds", "audio seconds"),
        ("max_items", "items"),
        ("max_candidates", "candidates"),
        ("max_payload_bytes", "payload bytes"),
    ] {
        if let Some(limit) = limits[field].as_u64() {
            parts.push(format!("≤ {limit} {}", translations::text(locale, label)));
        }
    }
    parts.join(" · ")
}

fn feature_destination(key: &str) -> Option<&'static str> {
    match key {
        "status" => Some("Runtime health"),
        "repo" | "preprocessing" => Some("Projects"),
        "tasks" | "agent_os" => Some("Tasks"),
        "rag" => Some("Search workspaces"),
        "commands" => Some("Commands"),
        "coord" => Some("Agent swarms"),
        "artifacts" => Some("Project and diagnostics archives"),
        "vision" => Some("Vision review"),
        "work_orchestrator" => Some("Work orders"),
        "subagents" => Some("Agent statistics"),
        _ => None,
    }
}

fn selection_matches(view: &str, state: &State, root: &str, data: &Value) -> bool {
    match view {
        "Task blackboard" | "Managed processes" => {
            if state.task_id.trim().is_empty()
                || root.trim().is_empty()
                || data["desktop_task_id"] != state.task_id
                || data["desktop_root"] != root
            {
                return false;
            }
            if view == "Task blackboard" {
                let board = if state.board_id.is_empty() {
                    &state.task_id
                } else {
                    &state.board_id
                };
                data["board_id"] == board.as_str()
                    && data["desktop_section"] == state.section
                    && if state.section.is_empty() {
                        data["sections"].is_object()
                    } else {
                        data["section"]["section"] == state.section
                    }
            } else if data.get("task_id").is_some_and(|id| id != &state.task_id)
                || data.get("root").is_some_and(|path| path != root)
            {
                false
            } else if state.daemon_id.is_empty() {
                data["daemons"].is_array()
                    && data["daemon_id"].is_null()
                    && data["offset"].as_u64() == Some(state.daemon_offset)
            } else {
                data["daemon_id"] == state.daemon_id && !data["daemons"].is_array()
            }
        }
        "Agent swarms" => {
            if root.trim().is_empty() || data["desktop_root"] != root {
                return false;
            }
            if state.swarm_id.is_empty() {
                data["swarms"].is_array()
                    && data["desktop_swarm_state"] == state.swarm_state
                    && data["offset"].as_u64() == Some(state.swarm_offset)
            } else {
                data["swarm_id"] == state.swarm_id && !data["swarms"].is_array()
            }
        }
        "Repair priorities" => {
            data["coverage"]["error_offset"].as_u64() == Some(state.repair_offset)
        }
        _ => true,
    }
}

fn inventory_pager(
    ui: &mut egui::Ui,
    data: &Value,
    offset: u64,
    returned: usize,
    noun: &'static str,
    enabled: bool,
    locale: crate::settings::Locale,
) -> Option<u64> {
    let mut selected = None;
    let next = data["next_offset"]
        .as_u64()
        .filter(|next| data["has_more"] == true && *next > offset && *next <= 100_000);
    ui.horizontal_wrapped(|ui| {
        if offset > 0 || data["has_more"] == true {
            if ui
                .add_enabled(
                    enabled && offset > 0,
                    egui::Button::new(translations::text(locale, "First page")),
                )
                .clicked()
            {
                selected = Some(0);
            }
            if ui
                .add_enabled(
                    enabled && offset > 0,
                    egui::Button::new(translations::text(locale, "Previous page")),
                )
                .clicked()
            {
                selected = Some(offset.saturating_sub(100));
            }
            if ui
                .add_enabled(
                    enabled && next.is_some(),
                    egui::Button::new(translations::text(locale, "Next page")),
                )
                .clicked()
            {
                selected = next;
            }
        }
        let range = if returned == 0 {
            format!("0 {}", translations::text(locale, "returned"))
        } else {
            format!("{}–{}", offset + 1, offset.saturating_add(returned as u64))
        };
        let count = if offset == 0
            && data["has_more"] == false
            && data["total"].as_u64() == Some(returned as u64)
        {
            let label = if returned == 1 {
                match noun {
                    "swarms" => translations::text(locale, "swarm"),
                    "task processes" => translations::text(locale, "task process"),
                    _ => noun,
                }
            } else {
                translations::text(locale, noun)
            };
            format!("{returned} {label}")
        } else {
            format!(
                "{range} {} {} {}",
                translations::text(locale, "of"),
                number(&data["total"]),
                translations::text(locale, noun)
            )
        };
        ui.small(count);
    });
    if data["pagination_limited"] == true {
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(
                    locale,
                    "More records exist beyond the server's paging limit.",
                ))
                .size(12.0)
                .color(ui.visuals().warn_fg_color),
            )
            .wrap(),
        );
    }
    selected
}

fn swarm_heading(ui: &mut egui::Ui, data: &Value, size: f32, locale: crate::settings::Locale) {
    let has_goal = data["goal"]
        .as_str()
        .is_some_and(|goal| !goal.trim().is_empty());
    ui.horizontal_wrapped(|ui| {
        ui.add(
            egui::Label::new(theme::title(
                display_text(locale, &data[if has_goal { "goal" } else { "swarm_id" }]),
                size,
            ))
            .wrap()
            .selectable(true),
        );
        theme::badge(
            ui,
            &display_text(locale, &data["state"]),
            theme::state_color(ui, data["state"].as_str().unwrap_or("")),
        );
    });
    if has_goal {
        ui.horizontal_wrapped(|ui| {
            ui.small(translations::text(locale, "Swarm ID"));
            ui.add(
                egui::Label::new(
                    egui::RichText::new(display_text(locale, &data["swarm_id"]))
                        .monospace()
                        .size(11.0)
                        .color(theme::muted(ui)),
                )
                .wrap()
                .selectable(true),
            );
        });
    }
}

impl Desktop {
    pub(super) fn select_task_insight(&mut self, task: String) {
        self.insights.task_id=task;
        self.insights.board_id.clear();
        self.insights.section.clear();
        self.insights.daemon_id.clear();
        self.insights.daemon_offset=0;
    }

    pub(super) fn open_observability_target(&mut self, ctx: &egui::Context, target: &str) {
        if let Some((page, view)) = view_destination(target) {
            self.open_destination(ctx, page, view);
        }
    }

    pub(super) fn open_task_observability(&mut self, ctx: &egui::Context, target: &str) {
        let task = self.entity.clone();
        if task.trim().is_empty()
            || self.repo.trim().is_empty()
            || !matches!(target, "Task blackboard" | "Managed processes")
        {
            return;
        }
        if let Some((page, view)) = view_destination(target) {
            if self.can_navigate() && self.navigate(page, view) {
                self.insights.task_id = task;
                self.insights.board_id.clear();
                self.insights.section.clear();
                self.insights.daemon_id.clear();
                self.insights.daemon_offset = 0;
                self.invalidate_insight();
                self.refresh(ctx);
            }
        }
    }

    pub(crate) fn prepare_plan_coordination(&mut self) {
        match self.current() {
            "Task blackboard" => {
                self.insights.task_id.clear();
                self.insights.board_id.clear();
                self.insights.section.clear();
                self.invalidate_insight();
            }
            "Agent swarms" => {
                self.insights.swarm_id.clear();
                self.insights.swarm_offset = 0;
                self.invalidate_insight();
            }
            _ => {}
        }
    }

    fn invalidate_insight(&mut self) {
        self.view_id = self.view_id.wrapping_add(1);
        self.clear_response();
    }

    pub(super) fn insight_request(&self) -> Option<Value> {
        if matches!(
            self.current(),
            "Agent swarms" | "Task blackboard" | "Managed processes"
        ) && self.repo.trim().is_empty()
        {
            return None;
        }
        Some(match self.current() {
            "Repair priorities" => request(
                "repair_priorities",
                json!({"offset":self.insights.repair_offset}),
            ),
            "Agent swarms" if self.insights.swarm_id.is_empty() => request(
                "swarm_page",
                json!({"root":self.repo,"state":self.insights.swarm_state,"limit":100,"offset":self.insights.swarm_offset}),
            ),
            "Agent swarms" => request(
                "swarm_detail",
                json!({"root":self.repo,"id":self.insights.swarm_id}),
            ),
            "Task blackboard" if !self.insights.task_id.trim().is_empty() => request(
                "task_blackboard",
                json!({
                "root":self.repo,"task_id":self.insights.task_id,"board_id":self.insights.board_id,"section":self.insights.section}),
            ),
            "Managed processes" if !self.insights.task_id.trim().is_empty() => request(
                "daemon_status",
                json!({
                "root":self.repo,"task_id":self.insights.task_id,"id":self.insights.daemon_id,"limit":100,"offset":self.insights.daemon_offset}),
            ),
            _ => return None,
        })
    }

    pub(super) fn render_insight(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        if !matches!(
            self.current(),
            "Capabilities"
                | "Workflow usage"
                | "Repair priorities"
                | "Agent swarms"
                | "Task blackboard"
                | "Managed processes"
        ) {
            return false;
        }
        let busy = self.operations.iter().any(|op| {
            op.scope_id == self.scope_id
                && self.operation_views.get(&op.request_id) == Some(&self.view_id)
        });
        let enabled = self.can_edit_context() && !busy;
        egui::ScrollArea::vertical().id_salt(("insight", self.current())).auto_shrink([false, false]).show(ui, |ui| {
            let current = self.current();
            if matches!(current, "Task blackboard" | "Managed processes") {
                let mut changed = false;
                let mut load = false;
                let previous_task = self.insights.task_id.clone();
                if self.insights.task_id.trim().is_empty() {
                    if ui.add_enabled_ui(enabled, |ui| theme::start_panel(ui, 2,
                        translations::text(self.locale, if current == "Task blackboard" { "Choose a task to read shared notes" } else { "Choose a task to inspect managed processes" }),
                        crate::navigation::localized_view_description(self.locale, current),
                        translations::text(self.locale, "Choose from Tasks"))).inner.clicked() {
                        self.open_observability_target(ctx, "Tasks");
                        return;
                    }
                } else {
                    ui.horizontal_wrapped(|ui| {
                        ui.small(translations::text(self.locale, "Task"));
                        ui.add(egui::Label::new(egui::RichText::new(self.insights.task_id.trim()).small().monospace()).truncate())
                            .on_hover_text(self.insights.task_id.trim());
                        load |= theme::primary_button(ui, translations::text(self.locale, "Load task data")).clicked();
                        if ui.add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Choose from Tasks"))).clicked() {
                            self.open_observability_target(ctx, "Tasks");
                        }
                    });
                    if self.current() != current { return; }
                }
                let manual_label = if self.insights.task_id.trim().is_empty() { "Enter task ID manually" } else { "Change task ID manually" };
                egui::CollapsingHeader::new(translations::text(self.locale, manual_label))
                    .id_salt(("observability_task_id_manual", current, self.scope_id))
                    .default_open(false)
                    .show(ui, |ui| {
                        ui.add_enabled_ui(enabled, |ui| {
                            ui.horizontal_wrapped(|ui| {
                                let label = ui.label(translations::text(self.locale, "Task"));
                                let edit = egui::TextEdit::singleline(&mut self.insights.task_id);
                                let edit = if current == "Task blackboard" { edit.id(egui::Id::unique(("blackboard_task", self.scope_id))) } else { edit };
                                let field = ui.add(edit.hint_text(translations::text(self.locale, "Registered task ID")).desired_width(220.0)).labelled_by(label.id);
                                changed |= field.changed();
                                load |= field.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                                load |= ui.add_enabled_ui(!self.insights.task_id.trim().is_empty(), |ui| theme::primary_button(ui, translations::text(self.locale, "Load task data"))).inner.clicked();
                            });
                        });
                    });
                if self.insights.task_id.trim().is_empty() {
                    return;
                }
                theme::card(ui).inner_margin(12).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.add_enabled_ui(enabled, |ui| {
                        if current == "Task blackboard" {
                            ui.horizontal_wrapped(|ui| {
                                let label = ui.label(translations::text(self.locale, "Board"));
                                changed |= ui.add(egui::TextEdit::singleline(&mut self.insights.board_id).hint_text(translations::text(self.locale, "Default: task ID")).desired_width(170.0)).labelled_by(label.id).changed();
                                let label = ui.label(translations::text(self.locale, "Section"));
                                changed |= ui.add(egui::TextEdit::singleline(&mut self.insights.section).hint_text(translations::text(self.locale, "All sections")).desired_width(160.0)).labelled_by(label.id).changed();
                            });
                        }
                    });
                    ui.small(translations::text(self.locale, "Only data belonging to this task in the selected repository is requested."));
                });
                if self.insights.task_id != previous_task {
                    self.insights.board_id.clear();
                    self.insights.section.clear();
                    self.insights.daemon_offset = 0;
                }
                if changed {
                    self.insights.daemon_id.clear();
                    self.invalidate_insight();
                }
                if load { self.refresh(ctx); }
            }
            if current == "Agent swarms" {
                ui.add_enabled_ui(enabled, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        if !self.insights.swarm_id.is_empty() {
                            if ui.button(translations::text(self.locale, "All swarms")).clicked() {
                                self.insights.swarm_id.clear(); self.invalidate_insight(); self.refresh(ctx);
                            }
                        } else {
                            let before = self.insights.swarm_state.clone();
                            let label = ui.label(translations::text(self.locale, "State"));
                            egui::ComboBox::from_id_salt("swarm_state")
                                .selected_text(if before.is_empty() {
                                    translations::text(self.locale, "All states").to_owned()
                                } else {
                                    swarm_state_label(self.locale, &before)
                                })
                                .show_ui(ui, |ui| {
                                    ui.selectable_value(&mut self.insights.swarm_state, String::new(), translations::text(self.locale, "All states"));
                                    for state in ["PENDING","CODING","TESTING","REVIEWING","COMPLETED","FAILED"] {
                                        ui.selectable_value(&mut self.insights.swarm_state, state.into(), swarm_state_label(self.locale, state));
                                    }
                                })
                                .response
                                .labelled_by(label.id);
                            if !before.is_empty() && ui.button(translations::text(self.locale, "Clear state filter")).clicked() {
                                self.insights.swarm_state.clear();
                            }
                            if before != self.insights.swarm_state { self.insights.swarm_offset = 0; self.invalidate_insight(); self.refresh(ctx); }
                        }
                    });
                });
            }
            let data = self.snapshot.as_ref().filter(|_| self.snapshot_view == current).cloned();
            let Some(data) = data else {
                if busy { ui.horizontal(|ui| { ui.spinner(); ui.label(translations::text(self.locale, "Loading diagnostic evidence…")); }); }
                else if self.response_error.is_none() && !matches!(current, "Task blackboard" | "Managed processes") {
                    let purpose = crate::navigation::localized_view_description(self.locale, self.current());
                    let hint = translations::text(self.locale, "Refresh to load the current source data.");
                    theme::empty_state(ui, translations::text(self.locale, "Ready to inspect"), &format!("{purpose} {hint}"));
                }
                return;
            };
            // Cached views can outlive task, filter and paging selections.
            // The bridge stamps provenance after validating the fixed read.
            if !selection_matches(current, &self.insights, &self.repo, &data) {
                theme::empty_state(ui, translations::text(self.locale, "Selection not verified"), translations::text(self.locale, "Refresh to load data matching the current repository and selection."));
                return;
            }
            match current {
                "Capabilities" => self.capability_cards(ui, ctx, &data),
                "Workflow usage" => self.workflow_usage(ui, &data),
                "Repair priorities" => self.repair_priorities(ui, ctx, &data, enabled),
                "Agent swarms" => self.swarm_cards(ui, ctx, &data, enabled),
                "Task blackboard" => self.blackboard_cards(ui, &data),
                "Managed processes" => self.process_cards(ui, ctx, &data, enabled),
                _ => {}
            }
        });
        true
    }

    fn capability_cards(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, data: &Value) {
        let manifest = &data["execution_capabilities"];
        let tasks = execution_tasks(data);
        let mut open = None;
        let task_access_configured = ["tasks", "agent_os"]
            .iter()
            .any(|key| data["features"][*key].as_bool() == Some(true));
        ui.horizontal_wrapped(|ui| {
            ui.small(translations::text(self.locale, "Hardware profile and feature switches control access. Historical qualification is informational."));
            if task_access_configured {
                if let Some(target) = feature_destination("tasks") {
                    if ui
                        .add_enabled(
                            self.can_navigate(),
                            egui::Button::new(format!(
                                "{} {}",
                                translations::text(self.locale, "Open"),
                                translations::text(self.locale, view_label(target))
                            )),
                        )
                        .clicked()
                    {
                        open = Some(target);
                    }
                }
            }
        });
        operational_capability_cards(ui, self.locale, data);
        if let Some(tasks) = tasks {
            ui.horizontal_wrapped(|ui| {
                ui.strong(translations::text(self.locale, "Model qualification evidence"));
                theme::badge(
                    ui,
                    &format!(
                        "{} {}",
                        display_text(self.locale, &manifest["profile"]),
                        translations::text(self.locale, "profile")
                    ),
                    theme::accent(ui),
                );
                ui.small(format!(
                    "Hub {}",
                    display_text(self.locale, &data["version"])
                ));
            });
            ui.small(translations::text(self.locale, "Evidence describes measured routes, not feature availability. Requests check model readiness and resources."));
            egui::CollapsingHeader::new(translations::text(self.locale, "Generation details"))
                .id_salt(("capability-generation", manifest["generation_id"].as_str()))
                .show(ui, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        ui.small(translations::text(self.locale, "Capability generation"));
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(display_text(self.locale, &manifest["generation_id"]))
                                    .monospace()
                                    .size(10.0),
                            )
                            .truncate()
                            .selectable(true),
                        )
                        .on_hover_text(display_text(self.locale, &manifest["generation_id"]));
                    });
                });
            ui.horizontal_wrapped(|ui| {
                for (state, label) in [
                    ("green", "eligible"),
                    ("amber", "conditional"),
                    ("red", "unavailable"),
                    ("grey", "unknown"),
                ] {
                    let count = tasks
                        .values()
                        .filter(|cell| capability_state(cell).0 == state)
                        .count();
                    theme::badge(
                        ui,
                        &format!("{count} {}", translations::text(self.locale, label)),
                        capability_color(ui, state),
                    );
                }
            });
            ui.add_space(8.0);
            let mut rows: Vec<_> = tasks.iter().collect();
            rows.sort_by_key(|(kind, cell)| {
                (
                    match capability_state(cell).0 {
                        "green" => 0,
                        "amber" => 1,
                        "red" => 2,
                        _ => 3,
                    },
                    *kind,
                )
            });
            let mut groups: std::collections::BTreeMap<String, Vec<(&str, &Value)>> =
                std::collections::BTreeMap::new();
            for (kind, cell) in rows {
                groups
                    .entry(capability_reason(cell, self.locale))
                    .or_default()
                    .push((kind, cell));
            }
            for (reason, group) in groups {
                ui.group(|ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal_wrapped(|ui| {
                        ui.add(egui::Label::new(egui::RichText::new(reason).strong()).wrap());
                        theme::badge(
                            ui,
                            &format!("{} {}", group.len(), translations::text(self.locale, "tasks")),
                            theme::muted(ui),
                        );
                    });
                    let qualities: std::collections::BTreeSet<_> = group
                        .iter()
                        .map(|(_, cell)| capability_quality(cell, self.locale))
                        .collect();
                    let shared_quality = (qualities.len() == 1)
                        .then(|| qualities.iter().next().cloned())
                        .flatten();
                    if let Some(quality) = shared_quality.as_deref() {
                        ui.small(format!("{} {quality}", translations::text(self.locale, "Task evidence:")));
                    }
                    for (kind, cell) in &group {
                        ui.separator();
                        ui.horizontal_wrapped(|ui| {
                            ui.strong(translations::capability_task_label(self.locale, kind))
                                .on_hover_text(*kind);
                            let (state, label) = capability_state(cell);
                            theme::badge(ui, translations::text(self.locale, label), capability_color(ui, state));
                            if shared_quality.is_none() {
                                ui.small(format!("{} {}", translations::text(self.locale, "Task evidence:"), capability_quality(cell, self.locale)));
                            }
                        });
                        if let Some(routes) = cell["routes"].as_array() {
                            if !routes.is_empty() {
                                egui::CollapsingHeader::new(format!(
                                    "{} · {}",
                                    translations::text(self.locale, "Qualified routes"),
                                    routes.len()
                                ))
                                .id_salt(("capability-routes", *kind))
                                .show(ui, |ui| {
                                    for (index, route) in routes.iter().take(8).enumerate() {
                                        ui.separator();
                                        ui.add(egui::Label::new(egui::RichText::new(display_text(self.locale, &route["model"])).strong()).wrap());
                                        ui.add(egui::Label::new(format!("{} {}", translations::text(self.locale, "Purpose:"), display_text(self.locale, &route["purpose"]))).wrap());
                                        ui.small(format!("{} · {} · {}", display_text(self.locale, &route["language"]), display_text(self.locale, &route["domain"]), display_text(self.locale, &route["modality"])));
                                        ui.add(egui::Label::new(capability_envelope(route, self.locale)).wrap());
                                        ui.small(format!("{} · {} · {}", display_text(self.locale, &route["provider"]), display_text(self.locale, &route["device_kind"]), display_text(self.locale, &route["device"])));
                                        egui::CollapsingHeader::new(translations::text(self.locale, "Qualification evidence"))
                                            .id_salt(("capability-evidence", *kind, index))
                                            .show(ui, |ui| {
                                                for field in ["receipt_id", "model_digest"] {
                                                    ui.add(egui::Label::new(format!("{}: {}", title(self.locale, field), display_text(self.locale, &route[field]))).wrap().selectable(true));
                                                }
                                                if let Some(p95) = route["p95_total_ms"].as_f64().filter(|value| value.is_finite() && *value > 0.0) {
                                                    ui.small(format!("{} {p95:.0} ms; {}", translations::text(self.locale, "Host p95 estimate:"), translations::text(self.locale, "current queue and reservations are checked at admission.")));
                                                }
                                                evidence(ui, self.locale, &route["limits"]);
                                            });
                                    }
                                    if routes.len() > 8 {
                                        ui.small(format!(
                                            "{} {}",
                                            routes.len() - 8,
                                            translations::text(
                                                self.locale,
                                                "additional qualified routes in this snapshot are not shown"
                                            )
                                        ));
                                    }
                                });
                            }
                        }
                        if cell["routes_truncated"] == true {
                            ui.small(translations::text(self.locale, "Additional qualified routes were omitted from this bounded snapshot."));
                        }
                    }
                });
                ui.add_space(6.0);
            }
        } else {
            theme::empty_state(ui, translations::text(self.locale, "Task qualification unavailable"), translations::text(self.locale, "Refresh to obtain one current capability generation. Configured model names and switches do not establish task competence."));
        }

        let configured = |ui: &mut egui::Ui| {
            let Some(features) = data["features"].as_object() else {
                ui.small(translations::text(
                    self.locale,
                    "Configured tool switches were not reported.",
                ));
                return;
            };
            let columns = if ui.available_width() >= 800.0 {
                3
            } else if ui.available_width() >= 400.0 {
                2
            } else {
                1
            };
            let rows: Vec<_> = features.iter().collect();
            for row in rows.chunks(columns) {
                ui.columns(row.len(), |columns| {
                    for (ui, (key, value)) in columns.iter_mut().zip(row) {
                        theme::card(ui).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.strong(title(self.locale, key)).on_hover_text(*key);
                            let label = match value.as_bool() {
                                Some(true) => translations::text(self.locale, "Configured on"),
                                Some(false) => translations::text(self.locale, "Configured off"),
                                None => translations::text(self.locale, "Configuration unknown"),
                            };
                            theme::badge(ui, label, theme::muted(ui));
                            if let Some(target) =
                                feature_destination(key).filter(|target| *target != "Tasks")
                            {
                                if ui
                                    .add_enabled(
                                        self.can_navigate(),
                                        egui::Button::new(format!(
                                            "{} {}",
                                            translations::text(self.locale, "Open"),
                                            translations::text(self.locale, view_label(target))
                                        )),
                                    )
                                    .clicked()
                                {
                                    open = Some(target);
                                }
                            }
                        });
                    }
                });
                ui.add_space(6.0);
            }
            if let Some(models) = data["models"].as_object() {
                ui.strong(translations::text(
                    self.locale,
                    "Configured model preferences",
                ));
                for (name, value) in models {
                    ui.add(
                        egui::Label::new(format!(
                            "{} · {}",
                            title(self.locale, name),
                            if value.as_str() == Some("") {
                                "Not configured".into()
                            } else {
                                display_text(self.locale, value)
                            }
                        ))
                        .wrap(),
                    );
                }
            }
        };
        egui::CollapsingHeader::new(translations::text(self.locale, "Configured tool switches"))
            .default_open(tasks.is_none())
            .show(ui, configured);
        if let Some(target) = open {
            self.open_observability_target(ctx, target);
        }
        if let Some(items) = data["token_saving"].as_array() {
            egui::CollapsingHeader::new(translations::text(
                self.locale,
                "How the Hub reduces repeated work",
            ))
            .show(ui, |ui| {
                for item in items {
                    ui.label(format!("• {}", display_text(self.locale, item)));
                }
            });
        }
        if let Some(manifest) = data["model_capabilities"].as_object() {
            theme::card(ui).show(ui, |ui| {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Model task capability"),
                    translations::text(
                        self.locale,
                        "Qualification evidence describes measured routes. Live actions use runtime model and resource checks.",
                    ),
                );
                if let Some(generation_id) = manifest.get("generation_id") {
                    ui.small(format!(
                        "{} · {}",
                        translations::text(self.locale, "Generation ID"),
                        display_text(self.locale, generation_id)
                    ));
                }
                let Some(tasks) = manifest.get("tasks").and_then(Value::as_object) else {
                    theme::empty_state(
                        ui,
                        translations::text(self.locale, "Task states unavailable"),
                        translations::text(
                            self.locale,
                            "The manifest did not return task capability entries.",
                        ),
                    );
                    return;
                };
                for (task, capability) in tasks {
                    ui.separator();
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(translations::capability_task_label(self.locale, task))
                            .on_hover_text(task);
                        let (label, color) =
                            task_capability_status(ui, capability["state"].as_str());
                        theme::badge(ui, translations::text(self.locale, label), color);
                    });
                    let reason = display_text(self.locale, &capability["reason"]);
                    if reason != "Not reported" && !reason.is_empty() {
                        ui.small(reason);
                    }
                    if let Some(routes) = capability["routes"].as_array() {
                        for route in routes {
                            let limits = if route["limits"].is_object() {
                                capability_envelope(route, self.locale)
                            } else {
                                translations::text(self.locale, "Limits not reported").to_owned()
                            };
                            ui.label(format!(
                                "{} · {} · {} · {}",
                                display_text(self.locale, &route["model"]),
                                display_text(self.locale, &route["purpose"]),
                                display_text(self.locale, &route["language"]),
                                limits,
                            ));
                        }
                    }
                }
            });
        } else {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Model task capability unavailable"),
                translations::text(self.locale, "The Hub did not return a task qualification manifest; no model-task status is inferred."),
            );
        }
    }

    fn workflow_usage(&self, ui: &mut egui::Ui, data: &Value) {
        if data["available"] != true {
            theme::empty_state(ui, translations::text(self.locale, "Workflow usage is unavailable"), translations::text(self.locale, "The Hub did not report an available adoption store. No zero values have been inferred."));
            return;
        }
        let usage = &data["adoption"];
        metric_row(
            ui,
            &[
                (
                    "Local use",
                    number(&usage["routing_adoption"]["local_used"]),
                    "Recorded local task use",
                ),
                (
                    "Fallbacks",
                    number(&usage["routing_adoption"]["fallback_used"]),
                    "Recorded fallback events",
                ),
                (
                    "Blocked",
                    number(&usage["totals"]["blocked"]),
                    "Policy or prerequisite blocks",
                ),
                (
                    "Failures",
                    number(&usage["totals"]["failed"]),
                    "Recorded terminal failures",
                ),
            ],
            self.locale,
        );
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::section_heading(
                ui,
                translations::text(self.locale, "Workflow outcomes"),
                &format!(
                    "{} {}",
                    number(&usage["days"]),
                    translations::text(self.locale, "days in this report")
                ),
            );
            if data["measurement"]["historical_window_coverage"].as_str() == Some("unknown") {
                ui.small(translations::text(
                    self.locale,
                    "Historical collection coverage is unknown; counts are outcome events, not unique workflows.",
                ));
            }
            if let Some(daily) = usage["daily"].as_array() {
                daily_chart(ui, daily, self.locale);
            } else {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "Daily history unavailable"),
                    translations::text(self.locale, "No daily measurements were returned."),
                );
            }
        });
        ui.add_space(8.0);
        mcp_client_usage(ui, data, self.locale);
        ui.add_space(8.0);
        let headings = match self.locale {
            crate::settings::Locale::English => [
                "Why work was blocked", "Terminal failures", "Latency distribution", "Output size distribution",
            ],
            crate::settings::Locale::Czech => [
                "Důvody blokování", "Konečná selhání", "Rozložení latence", "Rozložení velikosti výstupu",
            ],
        };
        let groups = [
            (headings[0], &usage["blocked_reasons"], "reason"),
            (headings[1], &usage["terminal_failures"], "reason"),
            (headings[2], &usage["latency_buckets"], "bucket"),
            (headings[3], &usage["output_size_buckets"], "bucket"),
        ];
        let visible: Vec<_> = groups.into_iter()
            .filter(|(_, data, _)| data.as_array().is_some_and(|rows| !rows.is_empty()))
            .collect();
        let columns = if ui.available_width() >= 630.0 { 2 } else { 1 };
        for group in visible.chunks(columns) {
            ui.columns(group.len(), |columns| {
                for (ui, &(heading, values, field)) in columns.iter_mut().zip(group) {
                    distribution(ui, heading, values, field, self.locale);
                }
            });
        }
        if let Some(actions) = usage["action_adoption"].as_array() {
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.strong(translations::text(self.locale, "Recorded actions"));
                if actions.is_empty() {
                    ui.small(translations::text(
                        self.locale,
                        "No action outcomes in this window.",
                    ));
                }
                for row in actions {
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(format!(
                            "{} · {}",
                            display_text(self.locale, &row["tool"]),
                            display_text(self.locale, &row["action"])
                        ));
                        theme::badge(
                            ui,
                            &display_text(self.locale, &row["outcome"]),
                            outcome_color(ui, row["outcome"].as_str().unwrap_or("")),
                        );
                        ui.label(number(&row["count"]));
                    });
                }
            });
        }
        if let Some(dormant) = usage["dormant_actions"]
            .as_array()
            .filter(|rows| !rows.is_empty())
        {
            egui::CollapsingHeader::new(match self.locale {
                crate::settings::Locale::English => format!("{} previously used actions with no recent activity", dormant.len()),
                crate::settings::Locale::Czech => format!("Dříve používané akce bez nedávné aktivity · {}", dormant.len()),
            })
            .show(ui, |ui| {
                for row in dormant {
                    ui.label(display_text(self.locale, row));
                }
            });
        }
    }

    fn repair_priorities(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        data: &Value,
        enabled: bool,
    ) {
        let coverage = &data["coverage"];
        ui.horizontal_wrapped(|ui| {
            theme::badge(
                ui,
                match (self.locale, data["complete"] == true) {
                    (crate::settings::Locale::English, true) => "Evidence collection complete",
                    (crate::settings::Locale::English, false) => "Partial evidence",
                    (crate::settings::Locale::Czech, true) => "Sběr podkladů dokončen",
                    (crate::settings::Locale::Czech, false) => "Neúplné podklady",
                },
                if data["complete"] == true {
                    theme::accent(ui)
                } else {
                    ui.visuals().warn_fg_color
                },
            );
            ui.small(format!(
                "{} {}",
                translations::text(self.locale, "7-day window · generated"),
                timestamp("generated_at", &data["generated_at"], self.locale)
            ))
            .on_hover_text(display_text(self.locale, &data["generated_at"]));
        });
        metric_row(
            ui,
            &[
                (
                    "Observed routes",
                    repair_count(data, "observed_routes_7d"),
                    "Routes seen in seven days",
                ),
                (
                    "Registered routes",
                    repair_count(data, "registered_routes"),
                    "Available endpoint catalog",
                ),
                (
                    "Error groups",
                    repair_count(data, "error_groups_total"),
                    "Recorded groups in this window",
                ),
                (
                    "Unobserved routes",
                    repair_count(data, "unobserved_route_count"),
                    "Registered but not seen in the 7-day window; health unknown",
                ),
            ],
            self.locale,
        );
        if data["telemetry_available"] == true && data["endpoint_stats_available"] == true {
            if let (Some(seen), Some(unseen), Some(total)) = (
                coverage["observed_routes_7d"].as_u64(),
                coverage["unobserved_route_count"].as_u64(),
                coverage["registered_routes"].as_u64(),
            ) {
                if total > 0 && seen.checked_add(unseen) == Some(total) {
                    let parts = [
                        (translations::text(self.locale, "Observed routes"), seen, theme::series_color(ui, 0)),
                        (translations::text(self.locale, "Unobserved routes"), unseen, theme::muted(ui)),
                    ];
                    theme::distribution_track(ui, &parts);
                }
            }
        }
        if data["diagnostic_details_available"] != true {
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Detailed diagnostics are off or unavailable. Recommendations use only the permitted evidence."));
        }
        if data["telemetry_available"] != true {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(self.locale, "Telemetry evidence is unavailable."),
            );
        }
        if self.insights.repair_offset > 0 || coverage["next_error_offset"].as_u64().is_some() {
            ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(
                        enabled && self.insights.repair_offset > 0,
                        egui::Button::new(translations::text(self.locale, "First evidence page")),
                    )
                    .clicked()
                {
                    self.insights.repair_offset = 0;
                    self.invalidate_insight();
                    self.refresh(ctx);
                }
                if let Some(next) = coverage["next_error_offset"].as_u64() {
                    if ui
                        .add_enabled(
                            enabled,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Next error evidence",
                            )),
                        )
                        .clicked()
                    {
                        self.insights.repair_offset = next;
                        self.invalidate_insight();
                        self.refresh(ctx);
                    }
                }
                ui.small(format!(
                    "{} {}",
                    translations::text(self.locale, "Error evidence starts at"),
                    self.insights.repair_offset
                ));
            });
        }
        let Some(priorities) = data["priorities"].as_array() else {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Repair priorities unavailable"),
                translations::text(self.locale, "No recommendation list was returned."),
            );
            return;
        };
        if priorities.is_empty() {
            theme::empty_state(
                ui,
                translations::text(self.locale, "No priorities in the available evidence"),
                translations::text(
                    self.locale,
                    "This does not establish health for unobserved routes or disabled diagnostics.",
                ),
            );
        }
        let czech = self.locale == crate::settings::Locale::Czech;
        let groups = if czech {
            ["Vše", "Chyby", "Zpoždění", "Stav systému", "Ostatní"]
        } else {
            ["All", "Errors", "Delays", "System health", "Other"]
        };
        let mut counts = [0usize; 5];
        counts[0] = priorities.len();
        for item in priorities {
            counts[repair_group(item)] += 1;
        }
        let filter_id = egui::Id::unique(("repair_group", self.scope_id, self.insights.repair_offset));
        let mut filter = ctx.data_mut(|d| d.get_temp::<usize>(filter_id)).unwrap_or_default();
        if counts.get(filter).copied().unwrap_or_default() == 0 {
            filter = 0;
        }
        if counts[1..].iter().filter(|n| **n > 0).count() > 1 {
            ui.horizontal_wrapped(|ui| {
                for (index, (name, count)) in groups.into_iter().zip(counts).enumerate() {
                    if count > 0 && theme::tab(ui, &format!("{name} · {count}"), filter == index).clicked() {
                        filter = index;
                    }
                }
            });
        }
        ctx.data_mut(|d| d.insert_temp(filter_id, filter));
        for (index, item) in priorities.iter().enumerate() {
            if filter != 0 && repair_group(item) != filter {
                continue;
            }
            ui.push_id(index, |ui| {
                theme::card(ui).inner_margin(10).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    let czech = self.locale == crate::settings::Locale::Czech;
                    let kind = item["kind"].as_str().unwrap_or_default();
                    let target = match kind {
                        "error" => "Recent errors",
                        "endpoint_error_rate" | "endpoint_latency" | "endpoint_queue" => "Endpoint analytics",
                        "hub" | "component" => "Runtime health",
                        _ => "Telemetry report",
                    };
                    let priority = item["priority"].as_str().unwrap_or(translations::text(self.locale, "Unknown"));
                    let tint = if matches!(priority, "P0" | "P1") {
                        ui.visuals().error_fg_color
                    } else {
                        ui.visuals().warn_fg_color
                    };
                    let raw = &item["evidence"];
                    let signal = match kind {
                        "error" => raw["unresolved_occurrences"].as_u64().map(|n| {
                            if czech { format!("Nevyřešeno · {n}") } else { format!("Unresolved · {n}") }
                        }),
                        "endpoint_latency" => raw["p95_duration_ms"].as_f64().filter(|n| *n >= 0.0)
                            .map(|ms| format!("{} · {}", if czech { "Odezva p95" } else { "Response p95" }, repair_delay(ms, czech))),
                        "endpoint_queue" => raw["p95_queue_wait_ms"].as_f64().filter(|n| *n >= 0.0)
                            .map(|ms| format!("{} · {}", if czech { "Čekání p95" } else { "Queue p95" }, repair_delay(ms, czech))),
                        "endpoint_error_rate" => raw["failure_rate"].as_f64().filter(|rate| (0.0..=1.0).contains(rate))
                            .map(|rate| if czech { format!("Chybovost · {:.1} %", rate * 100.0) } else { format!("Failure rate · {:.1}%", rate * 100.0) }),
                        _ => None,
                    };
                    ui.horizontal_wrapped(|ui| {
                        theme::badge(ui, priority, tint);
                        ui.strong(display_text(self.locale, &item["name"]));
                        if let Some(signal) = &signal {
                            let metric = ui.label(theme::title(signal.as_str(), 16.0).color(tint));
                            if matches!(kind, "endpoint_latency" | "endpoint_queue") {
                                let key = if kind == "endpoint_queue" { "p95_queue_wait_ms" } else { "p95_duration_ms" };
                                let help = if czech { "95 % hodnot nepřekročilo" } else { "95% of values were at or below" };
                                metric.on_hover_text(format!("{help} {} ms", raw[key]));
                            }
                        }
                        if let Some(confidence) = item["confidence"].as_str() {
                            let confidence = match (czech, confidence) {
                                (true, "high") => "vysoká",
                                (true, "medium") => "střední",
                                (true, "low") => "nízká",
                                _ => confidence,
                            };
                            ui.small(format!("{} {}", confidence, translations::text(self.locale, "confidence")));
                        }
                    });
                    if signal.is_none() || !item["impact"].is_null() {
                        ui.small(format!(
                            "{}: {}",
                            translations::text(self.locale, "Impact"),
                            display_text(self.locale, &item["impact"])
                        ));
                    }
                    let action = display_text(self.locale, &item["action"]);
                    let step = match (czech, action.as_str()) {
                        (true, "Inspect component health and restore dependency.") => "Zkontrolujte stav komponenty a obnovte závislost.",
                        (true, "Inspect Hub runtime status and degraded dependencies.") => "Zkontrolujte stav Hubu a omezené závislosti.",
                        (true, "Resolve this unresolved error group.") => "Prověřte nevyřešené výskyty této chyby.",
                        (true, "Investigate recent endpoint failures.") => "Prověřte nedávná selhání endpointu.",
                        (true, "Investigate endpoint tail latency against its service objective.") => "Porovnejte latenci p95 s cílovou dobou odezvy endpointu.",
                        (true, "Reduce time spent waiting in the request queue.") => "Zkraťte čekání požadavků ve frontě.",
                        (true, "Investigate telemetry hotspot.") => "Prověřte anomálii v telemetrii.",
                        (true, "Investigate failed quality evaluations and improve the affected workflows.") => "Prověřte neúspěšná hodnocení kvality a upravte dotčené postupy.",
                        _ => action.as_str(),
                    };
                    ui.add(egui::Label::new(format!(
                        "{}: {step}", translations::text(self.locale, "Next step"),
                    )).wrap()).on_hover_text(action.as_str());
                    if ui.add_enabled(
                        self.can_navigate(),
                        egui::Button::new(format!(
                            "{} {}",
                            translations::text(self.locale, "Open"),
                            localized_view_label(self.locale, target),
                        )).small(),
                    ).clicked() {
                        self.open_observability_target(ctx, target);
                    }
                    egui::CollapsingHeader::new(translations::text(self.locale, "Supporting evidence"))
                        .id_salt(("repair-evidence", self.scope_id, self.insights.repair_offset, index, kind, item["name"].as_str()))
                        .show(ui, |ui| evidence(ui, self.locale, raw));
                });
            });
            ui.add_space(6.0);
        }
        egui::CollapsingHeader::new(translations::text(
            self.locale,
            "Coverage and recommendation policy",
        ))
        .show(ui, |ui| {
            evidence(ui, self.locale, coverage);
            evidence(ui, self.locale, &data["quality_evidence"]);
            evidence(ui, self.locale, &data["priority_policy"]);
        });
    }

    fn swarm_cards(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, data: &Value, enabled: bool) {
        if data["desktop_root"] != self.repo {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Repository changed"),
                translations::text(self.locale, "Refresh to inspect matching swarms."),
            );
            return;
        }
        if let Some(rows) = data["swarms"].as_array() {
            if let Some(offset) = inventory_pager(
                ui,
                data,
                self.insights.swarm_offset,
                rows.len(),
                "swarms",
                enabled,
                self.locale,
            ) {
                self.insights.swarm_offset = offset;
                self.invalidate_insight();
                self.refresh(ctx);
            }
            if rows.is_empty() {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "No swarms on this page"),
                    if self.insights.swarm_offset > 0 {
                        translations::text(self.locale, "The live inventory may have changed. Return to the first page or adjust the state filter.")
                    } else {
                        translations::text(self.locale, "No matching coordinated agent work was returned for this repository and state.")
                    },
                );
            }
            for row in rows {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    swarm_heading(ui, row, 15.0, self.locale);
                    ui.small(format!(
                        "{} {} · {}",
                        translations::text(self.locale, "Updated"),
                        timestamp("updated_at", &row["updated_at"], self.locale),
                        display_text(self.locale, &row["author"])
                    ))
                    .on_hover_text(display_text(self.locale, &row["updated_at"]));
                    if ui
                        .add_enabled(
                            enabled
                                && row["swarm_id"]
                                    .as_str()
                                    .is_some_and(|id| !id.trim().is_empty()),
                            egui::Button::new(translations::text(self.locale, "Open swarm")),
                        )
                        .clicked()
                    {
                        self.insights.swarm_id =
                            row["swarm_id"].as_str().unwrap_or_default().into();
                        self.invalidate_insight();
                        self.refresh(ctx);
                    }
                });
                ui.add_space(6.0);
            }
        } else if data["swarm_id"] == self.insights.swarm_id {
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                swarm_heading(ui, data, 18.0, self.locale);
                for key in [
                    "author",
                    "updated_at",
                    "version",
                    "receipt_id",
                    "test_command",
                ] {
                    ui.label(format!(
                        "{} · {}",
                        title(self.locale, key),
                        if key == "updated_at" {
                            timestamp(key, &data[key], self.locale)
                        } else {
                            display_text(self.locale, &data[key])
                        }
                    ))
                    .on_hover_text(display_text(self.locale, &data[key]));
                }
                ui.strong(translations::text(self.locale, "Target paths"));
                if let Some(paths) = data["target_paths"].as_array() {
                    for path in paths {
                        ui.monospace(display_text(self.locale, path));
                    }
                }
            });
            ui.add_space(8.0);
            ui.strong(translations::text(self.locale, "Recorded history"));
            if let Some(history) = data["history"].as_array() {
                if history.is_empty() {
                    ui.small(translations::text(
                        self.locale,
                        "No history entries recorded.",
                    ));
                }
                for (index, row) in history.iter().enumerate() {
                    ui.push_id(index, |ui| {
                        theme::card(ui).show(ui, |ui| evidence(ui, self.locale, row));
                    });
                }
            } else {
                ui.small(translations::text(self.locale, "History was not reported."));
            }
        } else {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Selection changed"),
                translations::text(self.locale, "Refresh the selected swarm."),
            );
        }
    }

    fn blackboard_cards(&self, ui: &mut egui::Ui, data: &Value) {
        ui.horizontal_wrapped(|ui| {
            ui.strong(format!(
                "{} {}",
                translations::text(self.locale, "Board"),
                display_text(self.locale, &data["board_id"])
            ));
            theme::badge(
                ui,
                translations::text(self.locale, "Task scoped"),
                theme::accent(ui),
            );
        });
        let rows: Vec<Value> = if let Some(sections) = data["sections"].as_object() {
            sections.values().cloned().collect()
        } else {
            data.get("section").cloned().into_iter().collect()
        };
        if rows.is_empty() {
            theme::empty_state(ui,translations::text(self.locale, "No shared sections yet"),translations::text(self.locale, "The selected task board exists as an empty result. No shared notes have been returned."));
        }
        for row in rows {
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.strong(display_text(self.locale, &row["section"]));
                    theme::badge(
                        ui,
                        &format!("v{}", display_text(self.locale, &row["version"])),
                        theme::accent(ui),
                    );
                });
                ui.small(format!(
                    "{} · {}",
                    display_text(self.locale, &row["author"]),
                    timestamp("timestamp", &row["timestamp"], self.locale)
                ))
                .on_hover_text(display_text(self.locale, &row["timestamp"]));
                evidence(ui, self.locale, &row["content"]);
                egui::CollapsingHeader::new(translations::text(self.locale, "Version clock"))
                    .id_salt(display_text(self.locale, &row["section"]))
                    .show(ui, |ui| evidence(ui, self.locale, &row["clock"]));
            });
            ui.add_space(6.0);
        }
    }

    fn process_cards(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        data: &Value,
        enabled: bool,
    ) {
        if let Some(rows) = data["daemons"].as_array() {
            if let Some(offset) = inventory_pager(
                ui,
                data,
                self.insights.daemon_offset,
                rows.len(),
                "task processes",
                enabled,
                self.locale,
            ) {
                self.insights.daemon_offset = offset;
                self.invalidate_insight();
                self.refresh(ctx);
                return;
            }
            if rows.is_empty() {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "No managed processes on this page"),
                    if self.insights.daemon_offset > 0 {
                        translations::text(self.locale, "The live inventory may have changed. Return to the first page to review the current task processes.")
                    } else {
                        translations::text(self.locale, "Only processes started and tracked by the Hub for this task appear here.")
                    },
                );
            }
            for row in rows {
                let mut inspect = false;
                ui.separator();
                ui.horizontal_wrapped(|ui| {
                    process_summary(ui, self.locale, row);
                    let id = row["daemon_id"].as_str().unwrap_or_default();
                    inspect = ui.add_enabled(
                        enabled && !id.is_empty() && id.trim() == id,
                        egui::Button::new(translations::text(self.locale, "Inspect process & output")),
                    ).clicked();
                });
                if inspect {
                    self.insights.daemon_id = row["daemon_id"].as_str().unwrap_or_default().into();
                    self.invalidate_insight();
                    self.refresh(ctx);
                    return;
                }
            }
        } else if data["daemon_id"] == self.insights.daemon_id {
            let mut back = false;
            ui.horizontal_wrapped(|ui| {
                back = ui.add_enabled_ui(enabled, |ui| {
                    theme::quiet_button(ui, translations::text(self.locale, "All processes"))
                }).inner.clicked();
                process_summary(ui, self.locale, data);
            });
            if back {
                self.insights.daemon_id.clear();
                self.invalidate_insight();
                self.refresh(ctx);
                return;
            }
            theme::card(ui).show(ui,|ui| {
                ui.set_min_width(ui.available_width()); ui.strong(translations::text(self.locale, "Latest captured output"));
                ui.small(translations::text(self.locale, "Up to 30 lines / 8 KiB from the task-owned process buffer. Refresh for the latest sample."));
                if let Some(output)=data["log_tail"].as_str() {
                    let output = display_text(self.locale, &Value::String(output.into()));
                    if ui.add_enabled(!output.is_empty(),egui::Button::new(translations::text(self.locale, "Copy process output"))).clicked() { ui.ctx().copy_text(output.clone()); }
                    if output.is_empty() { ui.small(translations::text(self.locale, "No output is retained in this buffer.")); }
                    else { ui.add(egui::Label::new(egui::RichText::new(&output).monospace()).wrap().selectable(true)); }
                } else { ui.small(translations::text(self.locale, "Captured output was not reported.")); }
            });
            ui.collapsing(translations::text(self.locale, "Process details"), |ui| {
                ui.set_min_width(ui.available_width());
                ui.label(display_text(self.locale, &data["command"]));
                for key in [
                    "daemon_id",
                    "owner_id",
                    "uptime_seconds",
                    "ttl_remaining_seconds",
                    "exit_code",
                    "tree_control_capability",
                    "process_tree_stopped",
                ] {
                    ui.label(format!(
                        "{} · {}",
                        title(self.locale, key),
                        if key.ends_with("_seconds") {
                            duration(&data[key], self.locale)
                        } else {
                            display_text(self.locale, &data[key])
                        }
                    ))
                    .on_hover_text(display_text(self.locale, &data[key]));
                }
            });
        } else {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Selection changed"),
                translations::text(self.locale, "Refresh the selected process."),
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn day(date: &str, used: u64) -> Value {
        json!({"day": date,"recommended":0,"used":used,"bypassed":0,"fallback_used":0,"blocked":0,"failed":0})
    }

    fn app(view: &str, data: Value) -> Desktop {
        let mut app = Desktop::new();
        app.installation_open = false;
        app.auto_probe = false;
        app.install.root = "/nonexistent-insights-test-installation".into();
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination(view).unwrap();
        app.snapshot_view = view.into();
        app.snapshot = Some(data);
        app.insights.task_id = "task-a".into();
        app
    }

    fn input(size: egui::Vec2, events: Vec<egui::Event>) -> egui::RawInput {
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
            events,
            ..Default::default()
        }
    }

    fn painted(output: &egui::FullOutput) -> String {
        output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => Some(text.galley.text()),
                _ => None,
            })
            .collect::<Vec<_>>()
            .join("\n")
    }

    #[test]
    fn process_detail_checks_identity_and_shows_output_before_metadata() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let mut app = app("Managed processes", json!({
            "desktop_root":"/repo","desktop_task_id":"task-a","task_id":"task-a",
            "daemon_id":"proc-b","pid":2102,"name":"Worker","status":"stopped",
            "exit_code":0,"command":"hidden command","log_tail":"second worker ready"
        }));
        app.insights.daemon_id = "proc-b".into();
        let render = |app: &mut Desktop| painted(&crate::run_ui_frame(
            &ctx, input(egui::vec2(760.0, 600.0), vec![]), |ui| {
                assert!(app.render_insight(ui, &ctx));
            },
        ));
        let result = render(&mut app);
        assert!(result.contains("second worker ready") && result.contains("PID 2102"), "{result}");
        assert!(!result.contains("hidden command"));
        app.snapshot.as_mut().unwrap()["log_tail"] = json!("");
        assert!(render(&mut app).contains("No output is retained"));
        app.snapshot.as_mut().unwrap()["log_tail"] = Value::Null;
        assert!(render(&mut app).contains("Captured output was not reported"));
        app.snapshot.as_mut().unwrap()["task_id"] = json!("other");
        assert!(render(&mut app).contains("Selection not verified"));
    }

    #[test]
    fn czech_task_blackboard_renders_localized_controls_and_empty_state() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let mut app = app(
            "Task blackboard",
            json!({"desktop_root":"/repo","desktop_task_id":"task-a","board_id":"task-a","desktop_section":"","sections":{}}),
        );
        app.locale = crate::settings::Locale::Czech;
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(900.0, 700.0), vec![]), |ui| {
            assert!(app.render_insight(ui, &ctx));
        });
        let rendered = painted(&output);
        assert!(rendered.contains("Načíst data úlohy"));
        assert!(rendered.contains("Omezeno na úlohu"));
        assert!(rendered.contains("Zatím žádné sdílené sekce"));
    }

    fn button(output: &egui::FullOutput, label: &str) -> egui::Rect {
        let bounds = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            })
            .filter_map(|(_, node)| node.bounds())
            .min_by(|a, b| a.y0.total_cmp(&b.y0))
            .unwrap_or_else(|| panic!("Missing {label}"));
        egui::Rect::from_min_max(
            egui::pos2(bounds.x0 as f32, bounds.y0 as f32),
            egui::pos2(bounds.x1 as f32, bounds.y1 as f32),
        )
    }

    fn disclosure(output: &egui::FullOutput, label: &str) -> egui::Rect {
        let bounds = output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                matches!(
                    node.role(),
                    egui::accesskit::Role::Button | egui::accesskit::Role::DisclosureTriangle
                ) && node.label().or_else(|| node.value()) == Some(label)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing disclosure {label}"));
        egui::Rect::from_min_max(
            egui::pos2(bounds.x0 as f32, bounds.y0 as f32),
            egui::pos2(bounds.x1 as f32, bounds.y1 as f32),
        )
    }

    #[test]
    fn operational_availability_does_not_infer_access_from_historical_evidence() {
        use OperationalAvailability::*;
        assert_eq!(
            operational_availability(&json!({"state":"green","available":false,
                "operational_state":"feature_disabled","reason":"hardware_profile_below_minimum"})),
            HardwareLimited
        );
        assert_eq!(
            operational_availability(&json!({"state":"red","available":true,
                "operational_state":"available","evidence_reason":"old_failure"})),
            Available
        );
        assert_eq!(
            operational_availability(&json!({"available":false,"operational_state":"profile_blocked"})),
            HardwareLimited
        );
        assert_eq!(
            operational_availability(&json!({"available":false,"operational_state":"feature_disabled"})),
            Disabled
        );
        assert_eq!(
            operational_availability(&json!({"available":false,"operational_state":"model_unavailable"})),
            RuntimeUnavailable
        );
        for malformed in [
            json!({"state":"green"}),
            json!({"available":"true","operational_state":"available"}),
            json!({"available":false,"operational_state":"available"}),
            json!({"available":true,"operational_state":"feature_disabled"}),
            json!({"available":true,"operational_state":"available","reason":"hardware_profile_below_minimum"}),
        ] {
            assert_eq!(operational_availability(&malformed), Unknown);
        }
    }

    #[test]
    fn operational_profile_never_uses_historical_model_manifest() {
        assert_eq!(
            operational_profile(&json!({"hardware":{"profile":"balanced"},
                "execution_capabilities":{"profile":"max"}})),
            Some("balanced")
        );
        assert_eq!(operational_profile(&json!({"hardware_profile":"low"})), Some("low"));
        assert_eq!(
            operational_profile(&json!({"hardware_profile":"max","hardware":{"profile":"low"}})),
            None
        );
        assert_eq!(
            operational_profile(&json!({"execution_capabilities":{"profile":"max"}})),
            None
        );
    }

    #[test]
    fn operational_capability_cards_show_current_gates_actions_and_minimum_in_both_languages() {
        let data = json!({
            "hardware":{"profile":"balanced"},
            "execution_capabilities":{"profile":"max"},
            "capabilities":{
                "bounded_assistance":{"available":true,"operational_state":"available","minimum_profile":"cpu",
                    "state":"red","evidence_reason":"old_failure_should_not_render",
                    "eligible_kinds":["classify","extract","summarize"]},
                "advisory_text":{"available":true,"operational_state":"available","minimum_profile":"balanced",
                    "eligible_actions":["explore","review"],"provider_readiness":"loaded"},
                "bounded_local_work":{"available":false,"operational_state":"feature_disabled","minimum_profile":"high",
                    "state":"green","reason":"hardware_profile_below_minimum","eligible_actions":[]},
                "automation":{"available":false,"operational_state":"feature_disabled","minimum_profile":"cpu",
                    "reason":"feature_disabled"},
                "vision":{"available":false,"operational_state":"model_unavailable","minimum_profile":"balanced",
                    "reason":"no_configured_local_model"},
                "future_capability":{"available":"true","operational_state":"available","state":"green"}
            }
        });
        for (locale, expected) in [
            (crate::settings::Locale::English, [
                "What this device can do", "Active profile: Balanced", "Available to attempt",
                "Hardware limited", "Disabled by settings", "Runtime unavailable",
                "Minimum profile: High", "This action needs a higher hardware profile.",
                "Enabled actions: Classification, Extraction, Summarization",
                "Enabled actions: Explore, Review", "Provider loaded",
                "Availability was not reported consistently",
            ]),
            (crate::settings::Locale::Czech, [
                "Co toto zařízení zvládne", "Aktivní profil: Vyvážený", "Povoleno k použití",
                "Omezeno hardwarem", "Vypnuto nastavením", "Běhové prostředí není dostupné",
                "Minimální profil: Vysoký", "Tato akce vyžaduje vyšší hardwarový profil.",
                "Povolené akce: Klasifikace, Extrakce, Shrnutí",
                "Povolené akce: Průzkum, Revize", "Poskytovatel načten",
                "Údaje o dostupnosti nejsou úplné nebo si odporují",
            ]),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let output = crate::run_ui_frame(&ctx, input(egui::vec2(1000.0, 1300.0), vec![]), |ui| {
                operational_capability_cards(ui, locale, &data);
            });
            let rendered = painted(&output);
            for expected in expected {
                assert!(rendered.contains(expected), "missing {expected}: {rendered}");
            }
            assert!(!rendered.contains("old_failure_should_not_render"));
            assert!(!rendered.contains("Active profile: Maximum"));
            assert!(!rendered.contains("Aktivní profil: Maximální"));
        }
    }

    #[test]
    fn task_capability_snapshot_requires_one_current_generation() {
        let mut data = json!({
            "features":{"tasks":true},
            "models":{"reasoning":"unknown:14b"}
        });
        assert!(execution_tasks(&data).is_none());
        data["execution_capabilities"] =
            json!({"schema_version":2,"generation_id":"generation-a","tasks":{}});
        assert!(execution_tasks(&data).is_some());
        data["capability_generation"] = json!("generation-b");
        assert!(execution_tasks(&data).is_none());
        data["capability_generation"] = json!("generation-a");
        assert!(execution_tasks(&data).is_some());
        data["execution_capabilities"]["schema_version"] = json!(true);
        assert!(execution_tasks(&data).is_none());
    }

    #[test]
    fn semaphore_states_do_not_infer_eligibility_from_configuration_or_names() {
        assert_eq!(
            capability_state(&json!({"enabled":true,"model":"unknown:14b"})),
            ("grey", "Unknown")
        );
        assert_eq!(
            capability_state(&json!({"state":"green","routes":[]})),
            ("grey", "Unknown")
        );
        assert_eq!(
            capability_state(&json!({"state":"green","routes":[{"model":"tiny"}]})),
            ("green", "Eligible")
        );
        assert_eq!(
            capability_state(&json!({"state":"amber","quality":"qualified"})),
            ("amber", "Conditional")
        );
        assert_eq!(
            capability_state(&json!({"state":"red"})),
            ("red", "Unavailable")
        );
        assert_eq!(
            capability_state(&json!({"state":"future-state"})),
            ("grey", "Unknown")
        );
        assert!(capability_reason(
            &json!({"state":"green","routes":[]}),
            crate::settings::Locale::English
        )
        .contains("No eligible execution route"));
    }

    #[test]
    fn unknown_qualification_reason_keeps_source_id_with_localized_label() {
        let data = json!({"reason":"future_reason_code"});
        assert_eq!(
            capability_reason(&data, crate::settings::Locale::English),
            "Reported reason: future_reason_code"
        );
        assert_eq!(
            capability_reason(&data, crate::settings::Locale::Czech),
            "Nahlášený důvod: future_reason_code"
        );
    }

    #[test]
    fn swarm_states_use_localized_labels() {
        assert_eq!(
            swarm_state_label(crate::settings::Locale::Czech, "COMPLETED"),
            "Dokončeno"
        );
        assert_eq!(
            swarm_state_label(crate::settings::Locale::Czech, "TESTING"),
            "Testování"
        );
        assert_eq!(
            swarm_state_label(crate::settings::Locale::English, "FUTURE"),
            "FUTURE"
        );
    }

    #[test]
    fn route_limits_keep_actual_context_zero_generation_and_unknown_fields_distinct() {
        let route = json!({"limits":{"max_input_tokens":512,"max_output_tokens":0,
            "max_context_tokens":512,"max_items":4}});
        let rendered = capability_envelope(&route, crate::settings::Locale::English);
        assert!(rendered.contains("Input ≤ 512 tokens"));
        assert!(rendered.contains("Output ≤ 0 tokens"));
        assert!(rendered.contains("≤ 4 items"));
        assert!(!rendered.contains("131072"));
        assert!(
            capability_envelope(&json!({"limits":{}}), crate::settings::Locale::English)
                .contains("Unknown")
        );
    }

    #[test]
    fn capability_workspace_exposes_qualified_scope_and_generation() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let data = json!({"version":"test","features":{"tasks":true},"capability_generation":"generation-a",
            "execution_capabilities":{"schema_version":2,"generation_id":"generation-a","profile":"cpu",
                "tasks":{"classify":{"state":"green","quality":"qualified","reason":"qualified_and_measured",
                    "routes":[
                        {"model":"tiny-specialist","purpose":"log_level","language":"en","domain":"general",
                            "modality":"text","provider":"ollama","device_kind":"cpu","device":"test CPU",
                            "receipt_id":"reviewed-cases","limits":{"max_input_tokens":2048,"max_output_tokens":256,
                                "max_context_tokens":4096,"max_labels":4}},
                        {"model":"route-2"},{"model":"route-3"},{"model":"route-4"},{"model":"route-5"},
                        {"model":"route-6"},{"model":"route-7"},{"model":"route-8"},{"model":"route-9"}]},
                    "semantic_analysis":{"state":"grey","quality":"unknown","reason":"insufficient_task_evidence","routes":[]}}}});
        let mut app = app("Capabilities", data);
        let size = egui::vec2(1000.0, 900.0);
        let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        let content = painted(&output);
        for expected in [
            "Model qualification evidence",
            "Classification",
            "Generation details",
            "1 eligible",
            "1 unknown",
            "Qualified routes · 9",
            "Current task qualification evidence is missing",
        ] {
            assert!(
                content.contains(expected),
                "missing capability evidence: {expected} in {content}"
            );
        }
        assert!(!content.contains("generation-a"));
        assert!(!content.contains("tiny-specialist"));
        assert!(!content.contains("Purpose: log_level"));
        assert!(!content.contains("Input ≤ 2048 tokens"));
        let generation_details = disclosure(&output, "Generation details").center();
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                input(
                    size,
                    vec![
                        egui::Event::PointerMoved(generation_details),
                        egui::Event::PointerButton {
                            pos: generation_details,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                ),
                |ui| app.render_ui(ui),
            );
        }
        let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        let mut opened_generation = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        for _ in 0..4 {
            opened_generation = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        }
        assert!(painted(&opened_generation).contains("generation-a"));
        let position = disclosure(&opened_generation, "Qualified routes · 9").center();
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                input(
                    size,
                    vec![
                        egui::Event::PointerMoved(position),
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                ),
                |ui| app.render_ui(ui),
            );
        }
        let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        let expanded = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        let mut visible_text = painted(&expanded);
        let omitted_route_count = "1 additional qualified routes in this snapshot are not shown";
        let mut scrolled_text = String::new();
        let expected = [
            "tiny-specialist",
            "Purpose: log_level",
            "Input ≤ 2048 tokens",
            "Output ≤ 256 tokens",
            "Context ≤ 4096 tokens",
            "≤ 4 labels",
            "ollama · cpu · test CPU",
        ];
        for _ in 0..8 {
            let scrolled = crate::run_ui_frame(
                &ctx,
                input(
                    size,
                    vec![
                        egui::Event::PointerMoved(egui::pos2(800.0, 800.0)),
                        egui::Event::MouseWheel {
                            unit: egui::MouseWheelUnit::Point,
                            delta: egui::vec2(0.0, -600.0),
                            phase: egui::TouchPhase::Move,
                            source: egui::MouseWheelSource::Wheel,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                ),
                |ui| app.render_ui(ui),
            );
            scrolled_text = painted(&scrolled);
            visible_text.push_str(&scrolled_text);
            if expected.iter().all(|text| visible_text.contains(text))
                && scrolled_text.contains(omitted_route_count)
            {
                break;
            }
        }
        for expected in expected {
            assert!(
                visible_text.contains(expected),
                "missing expanded capability evidence: {expected} in {visible_text}"
            );
        }
        assert!(
            scrolled_text.contains(omitted_route_count),
            "the bounded qualified-route count remains reachable after scrolling: {scrolled_text}"
        );
        assert!(!content.contains("Capability models"));
        assert!(!content.contains("Configured on"));
    }

    #[test]
    fn capability_rows_share_common_reason_and_evidence_in_english_and_czech() {
        let mut tasks = serde_json::Map::new();
        for id in [
            "semantic_analysis", "repository_review", "cross_file_design", "code_generation",
            "vision", "automation", "reranking", "bounded_local_work", "search_summaries",
            "extract", "summarize", "compress", "preprocess", "embedding", "laya_advice",
            "transcription", "classify",
        ] {
            tasks.insert(id.into(), json!({
                "state":"grey", "quality":"unknown", "reason":"insufficient_task_evidence", "routes":[]
            }));
        }
        tasks.insert("conditional_task".into(), json!({
            "state":"amber", "quality":"partial", "reason":"compatible_host_envelope_missing", "routes":[]
        }));
        let data = json!({"version":"test","features":{"tasks":true},
            "capability_generation":"long-generation-identity-0123456789",
            "execution_capabilities":{"schema_version":2,"generation_id":"long-generation-identity-0123456789",
                "profile":"cpu","tasks":tasks}});
        for (locale, common_reason, common_quality, conditional, unknown, varied_quality) in [
            (crate::settings::Locale::English,
                "Current task qualification evidence is missing or insufficient.",
                "Task evidence: Unknown", "Conditional", "Unknown", "Task evidence: partial"),
            (crate::settings::Locale::Czech,
                "Aktuální důkazy o kvalifikaci úlohy chybí nebo jsou nedostatečné.",
                "Důkazy o úloze: Neznámé", "Podmíněné", "Neznámé", "Důkazy o úloze: partial"),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let mut app = app("Capabilities", data.clone());
            app.locale = locale;
            let output = crate::run_ui_frame(&ctx, input(egui::vec2(1000.0, 2400.0), vec![]), |ui| {
                app.capability_cards(ui, &ctx, &data);
            });
            let rendered = painted(&output);
            assert_eq!(rendered.matches(common_reason).count(), 1, "{rendered}");
            assert_eq!(rendered.matches(common_quality).count(), 1, "{rendered}");
            assert!(rendered.contains(conditional), "{rendered}");
            assert!(rendered.contains(unknown), "{rendered}");
            assert!(rendered.contains(varied_quality), "{rendered}");
            assert!(!rendered.contains("long-generation-identity-0123456789"));
        }
    }

    #[test]
    fn daily_history_distinguishes_explicit_zero_incomplete_and_invalid_counts() {
        let rows = vec![
            day("2026-11-28", 0),
            day("2026-11-29", 12),
            json!({"day":"2026-11-30","used":0}),
            json!({"day":"2026-12-01","recommended":0,"used":-1,"bypassed":0,"fallback_used":0,"blocked":0,"failed":0}),
        ];
        assert_eq!(
            daily_samples(&rows)
                .iter()
                .map(|row| row.total)
                .collect::<Vec<_>>(),
            vec![Some(0), Some(12), None, None]
        );
        let mut overflow = day("2026-12-02", u64::MAX);
        overflow["failed"] = json!(1);
        assert_eq!(daily_samples(&[overflow])[0].total, None);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let missing = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 500.0), vec![]), |ui| {
            daily_chart(
                ui,
                &[json!({"day":"2026-11-30"})],
                crate::settings::Locale::English,
            )
        });
        assert!(painted(&missing).contains("Daily history unavailable"));
        assert!(!painted(&missing).contains("outcomes are zero"));
        let zero = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 500.0), vec![]), |ui| {
            daily_chart(
                ui,
                &[day("2026-11-30", 0)],
                crate::settings::Locale::English,
            )
        });
        assert!(painted(&zero).contains("All reported daily outcomes are zero"));
        let compact = crate::run_ui_frame(&ctx, input(egui::vec2(390.0, 500.0), vec![]), |ui| {
            daily_chart(ui, &rows, crate::settings::Locale::English);
        });
        let labels = painted(&compact);
        assert!(labels.contains("2026-11-28 – 2026-12-01 UTC"));
        assert!(labels.contains("Daily values"));
        assert!(labels.contains("2 days have incomplete measurements"));
    }

    #[test]
    fn response_selection_fences_task_root_board_section_process_filter_and_page() {
        let mut state = State {
            task_id: "task-a".into(),
            ..Default::default()
        };
        let board = json!({"desktop_root":"/repo","desktop_task_id":"task-a","board_id":"task-a","desktop_section":"","sections":{}});
        assert!(selection_matches(
            "Task blackboard",
            &state,
            "/repo",
            &board
        ));
        assert!(!selection_matches(
            "Task blackboard",
            &state,
            "/other",
            &board
        ));
        state.task_id = "task-b".into();
        assert!(!selection_matches(
            "Task blackboard",
            &state,
            "/repo",
            &board
        ));
        state.task_id = "task-a".into();
        state.board_id = "other-board".into();
        assert!(!selection_matches(
            "Task blackboard",
            &state,
            "/repo",
            &board
        ));
        state.board_id.clear();
        state.section = "design".into();
        assert!(!selection_matches(
            "Task blackboard",
            &state,
            "/repo",
            &board
        ));
        assert!(selection_matches(
            "Task blackboard",
            &state,
            "/repo",
            &json!({"desktop_root":"/repo","desktop_task_id":"task-a","board_id":"task-a","desktop_section":"design","section":{"section":"design"}})
        ));
        let processes =
            json!({"desktop_root":"/repo","desktop_task_id":"task-a","offset":0,"daemons":[]});
        assert!(selection_matches(
            "Managed processes",
            &state,
            "/repo",
            &processes
        ));
        state.daemon_offset = 100;
        assert!(!selection_matches(
            "Managed processes",
            &state,
            "/repo",
            &processes
        ));
        state.daemon_offset = 0;
        state.daemon_id = "proc-a".into();
        assert!(!selection_matches(
            "Managed processes",
            &state,
            "/repo",
            &processes
        ));
        assert!(!selection_matches(
            "Managed processes",
            &state,
            "/repo",
            &json!({"desktop_root":"/repo","desktop_task_id":"task-a","daemon_id":"proc-b"})
        ));
        let swarms =
            json!({"desktop_root":"/repo","desktop_swarm_state":"","offset":0,"swarms":[]});
        assert!(selection_matches("Agent swarms", &state, "/repo", &swarms));
        state.swarm_state = "FAILED".into();
        assert!(!selection_matches("Agent swarms", &state, "/repo", &swarms));
        state.swarm_state.clear();
        state.swarm_offset = 100;
        assert!(!selection_matches("Agent swarms", &state, "/repo", &swarms));
        state.swarm_offset = 0;
        state.swarm_id = "swarm-a".into();
        assert!(!selection_matches("Agent swarms", &state, "/repo", &swarms));
        assert!(!selection_matches(
            "Repair priorities",
            &state,
            "/repo",
            &json!({"coverage":{"error_offset":100}})
        ));
    }

    #[test]
    fn plan_coordination_does_not_open_an_unrelated_task_or_swarm() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let mut app = app("Task blackboard", json!({"sections":{"old":"old note"}}));
        app.insights.board_id = "previous".into();
        app.insights.section = "old".into();
        app.prepare_plan_coordination();
        assert!(app.insight_request().is_none());
        assert!(app.snapshot.is_none());
        assert!(app.insights.board_id.is_empty() && app.insights.section.is_empty());
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(680.0, 420.0), vec![]), |ui| {
            assert!(app.render_insight(ui, &ctx));
        });
        let text = painted(&output);
        assert!(text.contains("Choose from Tasks"));
        assert!(!text.contains("old note") && !text.contains("Load task data"));
        (app.page, app.view) = view_destination("Managed processes").unwrap();
        app.insights.task_id.clear();
        assert!(app.insight_request().is_none());
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(680.0, 420.0), vec![]), |ui| {
            assert!(app.render_insight(ui, &ctx));
        });
        let text = painted(&output);
        assert!(text.contains("Choose from Tasks"));
        assert!(!text.contains("Launch") && !text.contains("Start process"));
        assert!(app.insight_request().is_none());
        (app.page, app.view) = view_destination("Agent swarms").unwrap();
        app.insights.swarm_id = "previous".into();
        app.insights.swarm_offset = 100;
        app.insights.swarm_state = "FAILED".into();
        app.prepare_plan_coordination();
        let request = app.insight_request().unwrap();
        assert_eq!(request["op"], "swarm_page");
        assert_eq!(request["args"]["offset"], 0);
        assert_eq!(request["args"]["state"], "FAILED");
    }

    #[test]
    fn requests_preserve_exact_selection_and_never_query_an_unselected_task() {
        let mut app = app("Managed processes", Value::Null);
        app.insights.daemon_offset = 100;
        let request = app.insight_request().unwrap();
        assert_eq!(request["op"], "daemon_status");
        assert_eq!(request["args"]["root"], "/repo");
        assert_eq!(request["args"]["task_id"], "task-a");
        assert_eq!(request["args"]["offset"], 100);
        assert_eq!(request["args"]["limit"], 100);
        app.insights.task_id.clear();
        assert!(app.insight_request().is_none());
        (app.page, app.view) = view_destination("Agent swarms").unwrap();
        app.insights.swarm_state = "FAILED".into();
        app.insights.swarm_offset = 200;
        let request = app.insight_request().unwrap();
        assert_eq!(request["args"]["state"], "FAILED");
        assert_eq!(request["args"]["offset"], 200);
        app.repo.clear();
        assert!(app.insight_request().is_none());
    }

    fn mcp_client_row(client: &str, attribution: &str, used: u64, failed: u64) -> Value {
        json!({
            "client": client, "client_attribution": attribution,
            "calls": used + failed, "attempts": used + failed, "retries": 0,
            "outcomes": {"used": used, "failed": failed}
        })
    }

    fn mcp_client_report(days: u64, rows: Vec<Value>) -> Value {
        json!({
            "days": days, "mcp_clients": rows,
            "mcp_activity": [{"tool":"local_ai_repo","action":"search"}],
            "mcp_activity_status": {
                "groups_returned":1,"groups_total":5,"row_limit":1,"truncated":true
            },
        })
    }

    fn mcp_client_usage_fixture() -> Value {
        json!({
            "available":true,
            "measurement":{
                "collection_enabled_now":true,"activity_detail_included":true,
                "client_attribution":"adapter_or_protocol_declared_unverified",
                "historical_window_coverage":"unknown",
            },
            "adoption":mcp_client_report(7,vec![
                mcp_client_row("http_declared_codex","protocol_declared_unverified",3,1),
                mcp_client_row("generic_mcp","adapter_identity_unverified",7,0),
            ]),
            "adoption_30d":mcp_client_report(30,vec![
                mcp_client_row("http_declared_codex","protocol_declared_unverified",5,2),
                mcp_client_row("codex","adapter_identity_unverified",1,0),
            ]),
        })
    }

    #[test]
    fn mcp_client_windows_preserve_attribution_complete_counts_and_unknown() {
        let data = mcp_client_usage_fixture();
        assert_eq!(mcp_client_detail_enabled(&data), Some(true));
        let week = mcp_client_window(&data["adoption"], 7).unwrap();
        let month = mcp_client_window(&data["adoption_30d"], 30).unwrap();
        assert_eq!(week[0], None);
        assert_eq!(week[1], Some(McpClientCounts{calls:4,used:3,failed:1,blocked:0,other_outcomes:0}));
        assert_eq!(week[10], Some(McpClientCounts{calls:7,used:7,failed:0,blocked:0,other_outcomes:0}));
        assert_eq!(month[0].unwrap().calls, 1);
        assert_eq!(month[1].unwrap().calls, 7);
        assert_eq!(month[10], None);
        assert_eq!(mcp_action_group_coverage(&data["adoption"]), Some((1,5,true)));
        assert_eq!(mcp_client_window(&json!({"days":7,"mcp_clients":[]}),7), Some([None;MCP_CLIENTS.len()]));
        assert!(mcp_client_window(&json!({"days":7,"mcp_activity":[]}),7).is_none());
        assert!(mcp_client_window(&data["adoption_30d"],7).is_none());
        let mut shorter = data["adoption_30d"].clone();
        shorter["days"] = json!(14);
        assert!(mcp_client_window(&shorter,30).is_some());
        shorter["days"] = json!(0);
        assert!(mcp_client_window(&shorter,30).is_none());
        let mut malformed = data["adoption"].clone();
        malformed["mcp_clients"][0]["client_attribution"] = json!("adapter_identity_unverified");
        assert!(mcp_client_window(&malformed,7).is_none());
        malformed = data["adoption"].clone();
        malformed["mcp_clients"][0]["outcomes"]["fallback_used"] = json!(2);
        malformed["mcp_clients"][0]["calls"] = json!(6);
        assert_eq!(mcp_client_window(&malformed,7).unwrap()[1].unwrap().other_outcomes,2);
        malformed = data["adoption"].clone();
        malformed["mcp_clients"][0]["calls"] = json!(999);
        assert!(mcp_client_window(&malformed,7).is_none());
        malformed = data["adoption"].clone();
        malformed["mcp_clients"][0]["outcomes"]["used"] = json!(-1);
        assert!(mcp_client_window(&malformed,7).is_none());
        malformed = data["adoption"].clone();
        let first = malformed["mcp_clients"][0].clone();
        malformed["mcp_clients"].as_array_mut().unwrap().push(first);
        assert!(mcp_client_window(&malformed,7).is_none());
        malformed = data["adoption"].clone();
        malformed["mcp_clients"][0]["client"] = json!("private vendor name");
        assert!(mcp_client_window(&malformed,7).is_none());
        malformed = data["adoption"].clone();
        malformed["mcp_activity_status"]["truncated"] = json!(false);
        assert!(mcp_action_group_coverage(&malformed).is_none());
        let mut opt_out = data.clone();
        opt_out["measurement"]["collection_enabled_now"] = json!(false);
        assert_eq!(mcp_client_detail_enabled(&opt_out),Some(false));
        assert_eq!(mcp_client_detail_enabled(&json!({})),None);
    }

    #[test]
    fn mcp_client_usage_renders_both_windows_and_respects_consent() {
        use crate::settings::Locale;
        let mut shorter = mcp_client_usage_fixture();
        shorter["adoption_30d"]["days"] = json!(14);
        let mut empty = mcp_client_usage_fixture();
        for key in ["adoption", "adoption_30d"] {
            empty[key]["mcp_clients"] = json!([]);
            empty[key]["mcp_activity"] = json!([]);
            empty[key]["mcp_activity_status"] = json!({"groups_returned":0,"groups_total":0,"row_limit":32,"truncated":false});
        }
        let cases = [
            (shorter, Locale::English, "30 days · 14 days in this report", "MCP action groups returned 1/5"),
            (empty, Locale::English, "No recorded MCP calls", "MCP action groups returned 0/0"),
            (mcp_client_usage_fixture(), Locale::English, "Codex (HTTP declaration)", "MCP action groups returned 1/5"),
            (mcp_client_usage_fixture(), Locale::Czech, "Codex (deklarace HTTP)", "Vrácené skupiny akcí MCP 1/5"),
            (json!({"measurement":{"activity_detail_included":false}}), Locale::English, "Client activity detail is disabled", ""),
            (json!({}), Locale::English, "Client activity totals are unavailable", ""),
        ];
        for (data, locale, expected, coverage) in cases {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let _ = crate::run_ui_frame(&ctx, input(egui::vec2(1000.0,1000.0), vec![]), |ui| {
                mcp_client_usage(ui, &data, locale)
            });
            let output = crate::run_ui_frame(&ctx, input(egui::vec2(1000.0,1000.0), vec![]), |ui| {
                mcp_client_usage(ui, &data, locale)
            });
            let visible = painted(&output);
            assert!(visible.contains(expected), "{visible}");
            if !coverage.is_empty() {
                assert!(visible.contains(coverage), "{visible}");
            } else {
                assert!(!visible.contains("Codex (HTTP declaration)"), "{visible}");
            }
        }
    }

    #[test]
    fn all_six_workspaces_render_primary_content_inside_the_compact_window() {
        let cases = [
            (
                "Capabilities",
                json!({"features":{"tasks":true},"version":"test"}),
                Some("Open Tasks"),
                "Hardware profile and feature switches",
            ),
            (
                "Workflow usage",
                json!({"available":true,"adoption":{"days":7,"routing_adoption":{"local_used":4,"fallback_used":1},"totals":{"blocked":0,"failed":0},"daily":[day("2026-11-30",4)]}}),
                None,
                "Workflow outcomes",
            ),
            (
                "Repair priorities",
                json!({"complete":true,"diagnostic_details_available":true,"telemetry_available":true,"coverage":{"error_offset":0,"next_error_offset":100,"observed_routes_7d":8,"registered_routes":12,"error_groups_total":2,"unobserved_route_count":4},"priorities":[]}),
                Some("Next error evidence"),
                "Evidence collection complete",
            ),
            (
                "Agent swarms",
                json!({"desktop_root":"/repo","desktop_swarm_state":"","offset":0,"total":201,"next_offset":100,"has_more":true,"swarms":[]}),
                Some("Next page"),
                "No swarms",
            ),
            (
                "Task blackboard",
                json!({"desktop_root":"/repo","desktop_task_id":"task-a","board_id":"task-a","desktop_section":"","sections":{}}),
                Some("Load task data"),
                "No shared sections",
            ),
            (
                "Managed processes",
                json!({"desktop_root":"/repo","desktop_task_id":"task-a","offset":0,"total":201,"next_offset":100,"has_more":true,"daemons":[]}),
                Some("Next page"),
                "No managed processes",
            ),
        ];
        for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
            for (view, data, control, content) in &cases {
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let mut app = app(view, data.clone());
                let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
                let output = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
                if let Some(control) = control {
                    let bounds = button(&output, control);
                    assert!(
                        bounds.right() <= size.x && bounds.bottom() <= size.y - 35.0,
                        "{view}: {control} must fit, got {bounds:?}"
                    );
                }
                assert!(
                    output.shapes.iter().any(|shape| match &shape.shape {
                        egui::Shape::Text(text) =>
                            text.galley.text().contains(content)
                                && shape.clip_rect.contains_rect(egui::Rect::from_min_size(
                                    text.pos,
                                    text.galley.size()
                                )),
                        _ => false,
                    }),
                    "{view}: {content} must be painted without clipping at {size:?}"
                );
            }
        }
    }

    #[test]
    fn capability_view_renders_reported_task_states_and_qualified_route_limits() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut status_labels = Vec::new();
        let _ = crate::run_ui_frame(&ctx, input(egui::vec2(1000.0, 1000.0), vec![]), |ui| {
            for state in [
                Some("green"),
                Some("amber"),
                Some("red"),
                Some("grey"),
                None,
            ] {
                status_labels.push(task_capability_status(ui, state).0);
            }
        });
        assert_eq!(
            status_labels,
            [
                "Eligible",
                "Conditional",
                "Unavailable",
                "Unknown",
                "Unknown"
            ]
        );
        let mut app = app(
            "Capabilities",
            json!({
                "features":{"tasks":true},
                "model_capabilities":{"generation_id":"generation-1","tasks":{
                    "classify":{"state":"green","reason":null,"routes":[
                        {"model":"model-a","purpose":"classification","language":"en","limits":{
                            "max_input_tokens":1024,"max_output_tokens":256,"max_context_tokens":4096}}]},
                    "extract":{"state":"amber","reason":"restricted evidence scope","routes":[]},
                    "summarize":{"state":"grey","reason":"qualification evidence missing","routes":[]}
                }}
            }),
        );
        let data = app.snapshot.clone().unwrap();
        let size = egui::vec2(1000.0, 1000.0);
        let output = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| {
            app.capability_cards(ui, &ctx, &data);
        });
        let rendered = output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => Some(text.galley.text().to_string()),
                _ => None,
            })
            .collect::<Vec<_>>()
            .join(" ");
        for expected in [
            "Model task capability",
            "Classification",
            "Eligible",
            "model-a",
            "Output ≤ 256 tokens",
            "Conditional",
            "restricted evidence scope",
            "Unknown",
            "qualification evidence missing",
        ] {
            assert!(
                rendered.contains(expected),
                "missing {expected}: {rendered}"
            );
        }
    }

    #[test]
    fn page_navigation_uses_the_returned_cursor_and_honors_busy_guard() {
        for enabled in [false, true] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let data = json!({"total":301,"next_offset":200,"has_more":true});
            let size = egui::vec2(800.0, 500.0);
            let output = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| {
                inventory_pager(
                    ui,
                    &data,
                    100,
                    100,
                    "swarms",
                    enabled,
                    crate::settings::Locale::English,
                );
            });
            let position = button(&output, "Next page").center();
            let mut selected = None;
            for pressed in [true, false] {
                let _ = crate::run_ui_frame(
                    &ctx,
                    input(
                        size,
                        vec![
                            egui::Event::PointerMoved(position),
                            egui::Event::PointerButton {
                                pos: position,
                                button: egui::PointerButton::Primary,
                                pressed,
                                modifiers: egui::Modifiers::NONE,
                            },
                        ],
                    ),
                    |ui| {
                        selected = inventory_pager(
                            ui,
                            &data,
                            100,
                            100,
                            "swarms",
                            enabled,
                            crate::settings::Locale::English,
                        )
                        .or(selected);
                    },
                );
            }
            assert_eq!(selected, if enabled { Some(200) } else { None });
        }
    }

    #[test]
    fn task_link_preserves_identity_and_existing_navigation_guard() {
        for guarded in [false, true] {
            let ctx = egui::Context::default();
            let mut app = app("Tasks", json!({}));
            app.entity = "selected-task".into();
            app.installation_open = guarded;
            app.open_task_observability(&ctx, "Managed processes");
            assert_eq!(
                app.current(),
                if guarded {
                    "Tasks"
                } else {
                    "Managed processes"
                }
            );
            if guarded {
                assert_eq!(app.insights.task_id, "task-a");
            } else {
                assert_eq!(app.insights.task_id, "selected-task");
                assert!(app.insights.daemon_id.is_empty());
                assert_eq!(app.insights.daemon_offset, 0);
            }
        }
    }

    #[test]
    fn repair_groups_keep_unfamiliar_kinds_and_use_readable_durations() {
        assert_eq!(repair_group(&json!({"kind":"endpoint_error_rate"})), 1);
        assert_eq!(repair_group(&json!({"kind":"endpoint_queue"})), 2);
        assert_eq!(repair_group(&json!({"kind":"component"})), 3);
        assert_eq!(repair_group(&json!({"kind":"future"})), 4);
        assert_eq!(repair_group(&json!({})), 4);
        assert_eq!(repair_delay(300128.0, false), "5 min 0 s");
        assert_eq!(repair_delay(1240.0, true), "1,2 s");
        assert_eq!(repair_delay(0.35, false), "<1 ms");
    }

    #[test]
    fn repair_counters_require_available_sources_before_reporting_zero() {
        let mut data = json!({"complete":false,"telemetry_available":false,"endpoint_stats_available":false,"coverage":{"error_offset":0,"observed_routes_7d":0,"registered_routes":0,"error_groups_total":0,"unobserved_route_count":0},"priorities":[]});
        let keys = [
            "observed_routes_7d",
            "registered_routes",
            "error_groups_total",
            "unobserved_route_count",
        ];
        assert_eq!(
            keys.map(|key| repair_count(&data, key)),
            ["Unavailable", "Unavailable", "Unavailable", "Unavailable"]
        );
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let mut app = app("Repair priorities", data.clone());
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 500.0), vec![]), |ui| {
            app.repair_priorities(ui, &ctx, &data, true)
        });
        let values = output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => Some(text.galley.text()),
                _ => None,
            })
            .collect::<Vec<_>>();
        assert_eq!(
            values
                .iter()
                .filter(|value| **value == "Unavailable")
                .count(),
            4
        );
        assert!(
            !values.contains(&"0"),
            "Unavailable coverage must not paint fallback zero metrics"
        );
        data["telemetry_available"] = json!(true);
        assert_eq!(
            keys.map(|key| repair_count(&data, key)),
            ["0", "Unavailable", "0", "Unavailable"]
        );
        data["endpoint_stats_available"] = json!(true);
        assert_eq!(
            keys.map(|key| repair_count(&data, key)),
            ["0", "0", "0", "0"]
        );
        data.as_object_mut().unwrap().remove("telemetry_available");
        assert_eq!(
            keys.map(|key| repair_count(&data, key)),
            ["Unknown", "0", "Unknown", "Unknown"]
        );
    }

    #[test]
    fn repair_priority_shows_impact_and_next_step_while_evidence_stays_available() {
        for (locale, impact_label, step_label, unknown, evidence_label) in [
            (
                crate::settings::Locale::English,
                "Impact",
                "Next step",
                "Not reported",
                "Supporting evidence",
            ),
            (
                crate::settings::Locale::Czech,
                "Dopad",
                "Další krok",
                "Nenahlášeno",
                "Podklady",
            ),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            let mut app = app(
                "Repair priorities",
                json!({
                    "complete":true,
                    "coverage":{},
                    "priorities":[{
                        "priority":"P1",
                        "name":"Queue latency",
                        "action":"Inspect endpoint queue",
                        "kind":"endpoint_queue",
                        "evidence":{"Summary":"Queue delay observed"}
                    }]
                }),
            );
            app.locale = locale;
            let data = app.snapshot.clone().unwrap();
            let output = crate::run_ui_frame(
                &ctx,
                input(egui::vec2(800.0, 600.0), vec![]),
                |ui| app.repair_priorities(ui, &ctx, &data, true),
            );
            let rendered = painted(&output);
            assert!(rendered.contains(impact_label));
            assert!(rendered.contains(unknown), "missing explicit unknown impact: {rendered}");
            assert!(rendered.contains(step_label));
            assert!(rendered.contains("Inspect endpoint queue"));
            assert!(rendered.contains(evidence_label));
            assert!(!rendered.contains("Queue delay observed"));
            assert!(rendered.contains(&format!(
                "{} {}",
                translations::text(locale, "Open"),
                localized_view_label(locale, "Endpoint analytics")
            )));
        }
    }

    #[test]
    fn iso_timestamps_are_concise_without_changing_the_reported_timezone() {
        assert_eq!(
            timestamp(
                "generated_at",
                &json!("2026-11-30T12:34:56.123456+00:00"),
                crate::settings::Locale::English
            ),
            "30 Nov 2026 · 12:34 UTC"
        );
        assert_eq!(
            timestamp(
                "generated_at",
                &json!("2026-11-30T12:34:56Z"),
                crate::settings::Locale::English
            ),
            "30 Nov 2026 · 12:34 UTC"
        );
        assert_eq!(
            timestamp(
                "generated_at",
                &json!("2026-11-30T12:34:56.12+02:30"),
                crate::settings::Locale::English
            ),
            "30 Nov 2026 · 12:34 UTC+02:30"
        );
        assert_eq!(
            timestamp(
                "generated_at",
                &json!("2026-11-30T12:34:56"),
                crate::settings::Locale::English
            ),
            "30 Nov 2026 · 12:34"
        );
        assert_eq!(
            timestamp(
                "generated_at",
                &json!("2026-11-30T12:34:56Z"),
                crate::settings::Locale::Czech
            ),
            "30 lis 2026 · 12:34 UTC"
        );
        assert_eq!(duration(&json!(2), crate::settings::Locale::Czech), "2 s");
        assert_eq!(
            display_text(crate::settings::Locale::Czech, &json!("model-x")),
            "model-x"
        );
        assert_eq!(
            display_text(crate::settings::Locale::Czech, &Value::Null),
            "Nenahlášeno"
        );
        for invalid in [
            "2026-02-31T12:34:56Z",
            "2026-11-30T99:34:56Z",
            "2026-11-30T12:34:56.bad",
            "not a timestamp",
        ] {
            assert_eq!(
                timestamp(
                    "generated_at",
                    &json!(invalid),
                    crate::settings::Locale::English
                ),
                invalid
            );
        }
    }

    #[test]
    fn a_single_inventory_page_has_a_count_without_disabled_paging_controls() {
        for (offset, returned, total, more, next, has_controls) in [
            (0, 0, 0, false, None, false),
            (0, 1, 1, false, None, false),
            (0, 100, 100, false, None, false),
            (0, 100, 101, true, Some(100), true),
            (100, 0, 3, false, None, true),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let data = json!({"total":total,"next_offset":next,"has_more":more});
            let output = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 500.0), vec![]), |ui| {
                inventory_pager(
                    ui,
                    &data,
                    offset,
                    returned,
                    "swarms",
                    true,
                    crate::settings::Locale::English,
                );
            });
            let controls = output
                .platform_output
                .accesskit_update
                .as_ref()
                .unwrap()
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && matches!(
                            node.label(),
                            Some("First page" | "Previous page" | "Next page")
                        )
                })
                .count();
            assert_eq!(controls, if has_controls { 3 } else { 0 });
            if !has_controls {
                assert!(painted(&output).contains(&format!(
                    "{returned} {}",
                    if returned == 1 { "swarm" } else { "swarms" }
                )));
            }
        }
    }

    #[test]
    fn dynamic_field_titles_localize_known_keys_and_humanize_unknown_ones() {
        assert_eq!(
            title(crate::settings::Locale::Czech, "NEXT_STEP"),
            "Další krok"
        );
        assert_eq!(
            title(crate::settings::Locale::Czech, "max_input_tokens"),
            "Maximální počet vstupních tokenů"
        );
        assert_eq!(
            title(crate::settings::Locale::English, "max_input_tokens"),
            "Maximum input tokens"
        );
        assert_eq!(
            title(crate::settings::Locale::Czech, "future_metric_name"),
            "Future metric name"
        );
    }

    #[test]
    fn every_known_detail_title_is_defined_in_both_locales() {
        for (field, english, czech) in DETAIL_TITLES {
            assert_eq!(title(crate::settings::Locale::English, field), *english);
            assert_eq!(title(crate::settings::Locale::Czech, field), *czech);
        }
    }

    #[test]
    fn configured_feature_flags_have_localized_labels() {
        for field in [
            "status",
            "repo",
            "tasks",
            "rag",
            "commands",
            "coord",
            "artifacts",
            "code_intelligence",
            "preprocessing",
            "subagents",
            "agent_os",
            "work_orchestrator",
            "vision",
        ] {
            assert!(
                DETAIL_TITLES.iter().any(|(key, _, _)| *key == field),
                "missing localized feature label: {field}"
            );
        }
    }

    #[test]
    fn evidence_presents_summary_goal_and_next_step_before_remaining_fields() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let data = json!({"a_incidental":"Retained evidence","Goal":"Operational goal","NEXT_STEP":"Useful next step","Summary":"Useful summary","z_other":"Other retained data"});
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 600.0), vec![]), |ui| {
            evidence(ui, crate::settings::Locale::English, &data)
        });
        let position = |value: &str| {
            output
                .shapes
                .iter()
                .find_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) if text.galley.text() == value => Some(text.pos.y),
                    _ => None,
                })
                .unwrap_or_else(|| panic!("Missing {value}"))
        };
        assert!(position("Useful summary") < position("Operational goal"));
        assert!(position("Operational goal") < position("Useful next step"));
        assert!(position("Useful next step") < position("Retained evidence"));
        assert!(painted(&output).contains("Other retained data"));
    }

    #[test]
    fn swarm_cards_and_details_lead_with_the_goal_and_retain_the_exact_identity() {
        for detail in [false, true] {
            for goal in [Some("Verify the desktop observability workflow"), None] {
                let id = "swarm_exact_01";
                let row = json!({"swarm_id":id,"goal":goal,"state":"TESTING","desktop_root":"/repo","history":[]});
                let data = if detail {
                    row.clone()
                } else {
                    json!({"desktop_root":"/repo","swarms":[row],"total":1,"has_more":false})
                };
                let mut app = app("Agent swarms", data.clone());
                if detail {
                    app.insights.swarm_id = id.into();
                }
                let ctx = egui::Context::default();
                theme::install(&ctx);
                let output =
                    crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 600.0), vec![]), |ui| {
                        app.swarm_cards(ui, &ctx, &data, true)
                    });
                let matches = |value: &str| {
                    output
                        .shapes
                        .iter()
                        .filter_map(|shape| match &shape.shape {
                            egui::Shape::Text(text) if text.galley.text() == value => {
                                Some(text.pos.y)
                            }
                            _ => None,
                        })
                        .collect::<Vec<_>>()
                };
                let identity = matches(id);
                assert_eq!(identity.len(), 1, "The exact swarm ID remains visible once");
                if let Some(goal) = goal {
                    let heading = matches(goal);
                    assert_eq!(
                        heading.len(),
                        1,
                        "The goal must not be duplicated below its heading"
                    );
                    assert!(
                        heading[0] < identity[0],
                        "The goal precedes secondary identity metadata"
                    );
                }
            }
        }
    }

    #[test]
    fn repair_paging_appears_only_for_an_actual_continuation_or_later_page() {
        for (offset, next, first_visible, next_visible) in [
            (0, None, false, false),
            (0, Some(100), true, true),
            (100, None, true, false),
        ] {
            let data = json!({"complete":true,"diagnostic_details_available":true,"telemetry_available":true,"endpoint_stats_available":true,"coverage":{"error_offset":offset,"next_error_offset":next,"observed_routes_7d":4,"registered_routes":4,"error_groups_total":0,"unobserved_route_count":0},"priorities":[]});
            let mut app = app("Repair priorities", data.clone());
            app.insights.repair_offset = offset;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 600.0), vec![]), |ui| {
                app.repair_priorities(ui, &ctx, &data, true)
            });
            let has_button = |label: &str| {
                output
                    .platform_output
                    .accesskit_update
                    .as_ref()
                    .unwrap()
                    .nodes
                    .iter()
                    .any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    })
            };
            assert_eq!(has_button("First evidence page"), first_visible);
            assert_eq!(has_button("Next error evidence"), next_visible);
            assert_eq!(
                painted(&output).contains("Error evidence starts at"),
                first_visible
            );
        }
    }
}
