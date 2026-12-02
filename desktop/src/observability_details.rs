//! Read-only diagnostic destinations. Task and repository identities stay
//! explicit; missing measurements never become reassuring zeroes.
use super::*;

#[derive(Clone, Default)]
pub(super) struct State {
    task_id: String,
    board_id: String,
    section: String,
    swarm_state: String,
    swarm_id: String,
    swarm_offset: u64,
    daemon_id: String,
    daemon_offset: u64,
    repair_offset: u64,
}

fn text(value: &Value) -> String {
    match inspector::sanitized_record(value) {
        Value::Null => "Not reported".into(),
        Value::String(value) => value,
        value => value.to_string(),
    }
}

fn number(value: &Value) -> String {
    value
        .as_u64()
        .map_or_else(|| "Unknown".into(), |n| n.to_string())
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
fn concise_iso_timestamp(value: &str) -> Option<String> {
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
    Some(format!(
        "{day} {} {year} · {hour:02}:{minute:02}{zone}",
        months[month - 1]
    ))
}

fn timestamp(field: &str, value: &Value) -> String {
    if let Some(timestamp) = value.as_str().and_then(concise_iso_timestamp) {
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
    .unwrap_or_else(|| text(value))
}

fn duration(value: &Value) -> String {
    match value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
    {
        Some(seconds) if seconds < 60.0 => format!("{seconds:.0} sec"),
        Some(seconds) if seconds < 3600.0 => format!("{:.1} min", seconds / 60.0),
        Some(seconds) => format!("{:.1} hr", seconds / 3600.0),
        None => "Not reported".into(),
    }
}

fn title(key: &str) -> String {
    let words = key.replace('_', " ");
    let mut chars = words.chars();
    chars.next().map_or_else(String::new, |c| {
        c.to_uppercase().collect::<String>() + chars.as_str()
    })
}

fn metric_row(ui: &mut egui::Ui, values: &[(&str, String, &str)]) {
    let count = if ui.available_width() >= 560.0 { 4 } else { 2 };
    for row in values.chunks(count) {
        ui.columns(row.len(), |columns| {
            for (ui, (label, value, note)) in columns.iter_mut().zip(row) {
                theme::card(ui).inner_margin(12).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 4.0;
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(*label)
                                .size(11.0)
                                .color(theme::muted(ui)),
                        )
                        .truncate(),
                    )
                    .on_hover_text(*label);
                    let unavailable =
                        matches!(value.as_str(), "Unknown" | "Not reported" | "Unavailable");
                    ui.add(
                        egui::Label::new(
                            theme::title(value, if unavailable { 17.0 } else { 24.0 }).color(
                                if unavailable {
                                    theme::muted(ui)
                                } else {
                                    ui.visuals().text_color()
                                },
                            ),
                        )
                        .truncate(),
                    )
                    .on_hover_text(value);
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(*note)
                                .size(10.5)
                                .color(theme::muted(ui)),
                        )
                        .truncate(),
                    )
                    .on_hover_text(*note);
                });
            }
        });
        ui.add_space(6.0);
    }
}

fn evidence(ui: &mut egui::Ui, value: &Value) {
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
                egui::CollapsingHeader::new(title(key))
                    .id_salt(key)
                    .show(ui, |ui| {
                        inspector::render_record(ui, key, value);
                    });
            } else {
                ui.horizontal_wrapped(|ui| {
                    ui.label(egui::RichText::new(title(key)).color(theme::muted(ui)));
                    ui.add(egui::Label::new(text(value)).wrap().selectable(true));
                });
            }
        }
    } else {
        ui.add(egui::Label::new(text(&value)).wrap().selectable(true));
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

fn daily_chart(ui: &mut egui::Ui, daily: &[Value]) {
    let rows = daily_samples(daily);
    let measured = rows.iter().filter(|row| row.total.is_some()).count();
    if measured == 0 {
        ui.label(theme::title("Daily history unavailable", 13.0));
        ui.small("No complete daily measurements were returned.");
        return;
    }
    let maximum = rows.iter().filter_map(|row| row.total).max().unwrap_or(0);
    ui.horizontal_wrapped(|ui| {
        for (key, label) in OUTCOMES {
            theme::badge(ui, label, outcome_color(ui, key));
        }
    });
    let width = ui.available_width();
    let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 164.0), egui::Sense::hover());
    let plot = egui::Rect::from_min_max(
        rect.min + egui::vec2(34.0, 18.0),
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
        "Events / day",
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
                "\n{label}: {}",
                count.map_or_else(|| "Not reported".into(), |count| count.to_string())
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
            tooltip.push_str("\nIncomplete day · excluded from the chart");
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
        ui.small("All reported daily outcomes are zero.");
    }
    if measured != rows.len() {
        ui.small(format!(
            "{} days have incomplete measurements and are excluded.",
            rows.len() - measured
        ));
    }
    ui.small("Outcome events; one workflow can record several outcomes.");
}

fn distribution(ui: &mut egui::Ui, heading: &str, rows: &Value, label_key: &str) {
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
                ui.label(text(&row[label_key]));
                ui.strong(number(&row["count"]));
            });
            if let Some(count) = count {
                ui.add(
                    egui::ProgressBar::new(if max > 0 {
                        count as f32 / max as f32
                    } else {
                        0.0
                    })
                    .desired_height(4.0)
                    .fill(theme::accent(ui)),
                );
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

fn capability_reason(cell: &Value) -> String {
    if cell["state"] == "green" && capability_state(cell).0 == "grey" {
        return "No eligible execution route was reported. Refresh the capability snapshot.".into();
    }
    match cell["reason"].as_str() {
        Some("qualified_and_measured") => "Task qualification and host measurements match.".into(),
        Some("compatible_host_envelope_missing") => {
            "Task evidence is qualified; compatible host measurements are missing.".into()
        }
        Some("qualification_or_installation_unavailable") => {
            "Qualification or an installation prerequisite is unavailable.".into()
        }
        Some("tasks_disabled") => "Local model tasks are disabled by configuration.".into(),
        Some("insufficient_task_evidence") => {
            "Current task qualification is missing or insufficient.".into()
        }
        Some(reason) => title(reason),
        None => "The source did not report an eligibility reason.".into(),
    }
}

fn capability_envelope(route: &Value) -> String {
    let limits = &route["limits"];
    let mut parts = vec![
        format!("Input ≤ {} tokens", number(&limits["max_input_tokens"])),
        format!("Output ≤ {} tokens", number(&limits["max_output_tokens"])),
        format!("Context ≤ {} tokens", number(&limits["max_context_tokens"])),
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
            parts.push(format!("≤ {limit} {label}"));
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
    noun: &str,
    enabled: bool,
) -> Option<u64> {
    let mut selected = None;
    let next = data["next_offset"]
        .as_u64()
        .filter(|next| data["has_more"] == true && *next > offset && *next <= 100_000);
    ui.horizontal_wrapped(|ui| {
        if offset > 0 || data["has_more"] == true {
            if ui
                .add_enabled(enabled && offset > 0, egui::Button::new("First page"))
                .clicked()
            {
                selected = Some(0);
            }
            if ui
                .add_enabled(enabled && offset > 0, egui::Button::new("Previous page"))
                .clicked()
            {
                selected = Some(offset.saturating_sub(100));
            }
            if ui
                .add_enabled(enabled && next.is_some(), egui::Button::new("Next page"))
                .clicked()
            {
                selected = next;
            }
        }
        let range = if returned == 0 {
            "0 returned".to_owned()
        } else {
            format!("{}–{}", offset + 1, offset.saturating_add(returned as u64))
        };
        let count = if offset == 0
            && data["has_more"] == false
            && data["total"].as_u64() == Some(returned as u64)
        {
            let label = if returned == 1 {
                match noun {
                    "swarms" => "swarm",
                    "task processes" => "task process",
                    _ => noun,
                }
            } else {
                noun
            };
            format!("{returned} {label}")
        } else {
            format!("{range} of {} {noun}", number(&data["total"]))
        };
        ui.small(count);
    });
    if data["pagination_limited"] == true {
        ui.add(
            egui::Label::new(
                egui::RichText::new("More records exist beyond the server's paging limit.")
                    .size(12.0)
                    .color(ui.visuals().warn_fg_color),
            )
            .wrap(),
        );
    }
    selected
}

fn swarm_heading(ui: &mut egui::Ui, data: &Value, size: f32) {
    let has_goal = data["goal"]
        .as_str()
        .is_some_and(|goal| !goal.trim().is_empty());
    ui.horizontal_wrapped(|ui| {
        ui.add(
            egui::Label::new(theme::title(
                text(&data[if has_goal { "goal" } else { "swarm_id" }]),
                size,
            ))
            .wrap()
            .selectable(true),
        );
        theme::badge(
            ui,
            &text(&data["state"]),
            theme::state_color(ui, data["state"].as_str().unwrap_or("")),
        );
    });
    if has_goal {
        ui.horizontal_wrapped(|ui| {
            ui.small("Swarm ID");
            ui.add(
                egui::Label::new(
                    egui::RichText::new(text(&data["swarm_id"]))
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
                theme::card(ui).inner_margin(12).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.add_enabled_ui(enabled, |ui| {
                        ui.horizontal_wrapped(|ui| {
                            let label = ui.label("Task");
                            let field = ui.add(egui::TextEdit::singleline(&mut self.insights.task_id).hint_text("Registered task ID").desired_width(220.0)).labelled_by(label.id);
                            changed |= field.changed();
                            load |= field.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                            load |= ui.add_enabled_ui(!self.insights.task_id.trim().is_empty(), |ui| theme::primary_button(ui, "Load task data")).inner.clicked();
                            if ui.button("Choose from Tasks").clicked() { self.open_observability_target(ctx, "Tasks"); }
                        });
                        if current == "Task blackboard" {
                            ui.horizontal_wrapped(|ui| {
                                let label = ui.label("Board");
                                changed |= ui.add(egui::TextEdit::singleline(&mut self.insights.board_id).hint_text("Default: task ID").desired_width(170.0)).labelled_by(label.id).changed();
                                let label = ui.label("Section");
                                changed |= ui.add(egui::TextEdit::singleline(&mut self.insights.section).hint_text("All sections").desired_width(160.0)).labelled_by(label.id).changed();
                            });
                        }
                    });
                    ui.small("Only data belonging to this task in the selected repository is requested.");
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
                            if ui.button("All swarms").clicked() {
                                self.insights.swarm_id.clear(); self.invalidate_insight(); self.refresh(ctx);
                            }
                        } else {
                            let before = self.insights.swarm_state.clone();
                            egui::ComboBox::from_label("State").selected_text(if before.is_empty() { "All states" } else { &before }).show_ui(ui, |ui| {
                                ui.selectable_value(&mut self.insights.swarm_state, String::new(), "All states");
                                for state in ["PENDING","CODING","TESTING","REVIEWING","COMPLETED","FAILED"] {
                                    ui.selectable_value(&mut self.insights.swarm_state, state.into(), title(&state.to_lowercase()));
                                }
                            });
                            if before != self.insights.swarm_state { self.insights.swarm_offset = 0; self.invalidate_insight(); self.refresh(ctx); }
                        }
                    });
                });
            }
            let data = self.snapshot.as_ref().filter(|_| self.snapshot_view == current).cloned();
            let Some(data) = data else {
                if busy { ui.horizontal(|ui| { ui.spinner(); ui.label("Loading diagnostic evidence…"); }); }
                else if self.response_error.is_none() {
                    theme::empty_state(ui, "Ready to inspect", if matches!(current, "Task blackboard" | "Managed processes") {
                        "Open a task and choose its Blackboard or Processes, or enter its ID above."
                    } else { "Refresh to load the current source data." });
                }
                return;
            };
            // Cached views can outlive task, filter and paging selections.
            // The bridge stamps provenance after validating the fixed read.
            if !selection_matches(current, &self.insights, &self.repo, &data) {
                theme::empty_state(ui, "Selection not verified", "Refresh to load data matching the current repository and selection.");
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
        if let Some(tasks) = tasks {
            ui.horizontal_wrapped(|ui| {
                ui.strong("Qualified local tasks");
                theme::badge(
                    ui,
                    &format!("{} profile", text(&manifest["profile"])),
                    theme::accent(ui),
                );
                ui.small(format!("Hub {}", text(&data["version"])));
            });
            ui.small("Eligibility uses task evidence and host measurements. Resource admission is checked for each request.");
            ui.horizontal_wrapped(|ui| {
                ui.small("Capability generation");
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(text(&manifest["generation_id"]))
                            .monospace()
                            .size(10.0),
                    )
                    .truncate()
                    .selectable(true),
                )
                .on_hover_text(text(&manifest["generation_id"]));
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
                    theme::badge(ui, &format!("{count} {label}"), capability_color(ui, state));
                }
            });
            ui.add_space(8.0);
            let columns = if ui.available_width() >= 900.0 {
                3
            } else if ui.available_width() >= 520.0 {
                2
            } else {
                1
            };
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
            for row in rows.chunks(columns) {
                ui.columns(row.len(), |columns| {
                    for (ui, (kind, cell)) in columns.iter_mut().zip(row) {
                        theme::card(ui).inner_margin(12).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(title(kind));
                                let (state, label) = capability_state(cell);
                                theme::badge(ui, label, capability_color(ui, state));
                            });
                            ui.add(egui::Label::new(capability_reason(cell)).wrap());
                            ui.small(format!("Task evidence: {}", text(&cell["quality"])));
                            if let Some(routes) = cell["routes"].as_array() {
                                for (index, route) in routes.iter().take(8).enumerate() {
                                    ui.separator();
                                    ui.add(egui::Label::new(egui::RichText::new(text(&route["model"])).strong()).wrap());
                                    ui.add(egui::Label::new(format!("Purpose: {}", text(&route["purpose"]))).wrap());
                                    ui.small(format!("{} · {} · {}", text(&route["language"]), text(&route["domain"]), text(&route["modality"])));
                                    ui.add(egui::Label::new(capability_envelope(route)).wrap());
                                    ui.small(format!("{} · {} · {}", text(&route["provider"]), text(&route["device_kind"]), text(&route["device"])));
                                    egui::CollapsingHeader::new("Qualification evidence")
                                        .id_salt(("capability-evidence", *kind, index))
                                        .show(ui, |ui| {
                                            for field in ["receipt_id", "model_digest"] {
                                                ui.add(egui::Label::new(format!("{}: {}", title(field), text(&route[field]))).wrap().selectable(true));
                                            }
                                            if let Some(p95) = route["p95_total_ms"].as_f64().filter(|value| value.is_finite() && *value > 0.0) {
                                                ui.small(format!("Host p95 estimate: {p95:.0} ms; current queue and reservations are checked at admission."));
                                            }
                                            evidence(ui, &route["limits"]);
                                        });
                                }
                            }
                            if cell["routes_truncated"] == true {
                                ui.small("Additional qualified routes were omitted from this bounded snapshot.");
                            }
                        });
                    }
                });
                ui.add_space(6.0);
            }
        } else {
            theme::empty_state(ui, "Task qualification unavailable", "Refresh to obtain one current capability generation. Configured model names and switches do not establish task competence.");
        }

        let configured = |ui: &mut egui::Ui| {
            ui.small("Configuration availability. These switches control access; task eligibility is reported separately above.");
            let Some(features) = data["features"].as_object() else {
                ui.small("Configured tool switches were not reported.");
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
                            ui.strong(title(key));
                            let label = match value.as_bool() {
                                Some(true) => "Configured on",
                                Some(false) => "Configured off",
                                None => "Configuration unknown",
                            };
                            theme::badge(ui, label, theme::muted(ui));
                            if let Some(target) = feature_destination(key) {
                                if ui
                                    .add_enabled(
                                        self.can_navigate(),
                                        egui::Button::new(format!("Open {}", view_label(target))),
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
                ui.strong("Configured model preferences");
                for (name, value) in models {
                    ui.add(
                        egui::Label::new(format!(
                            "{} · {}",
                            title(name),
                            if value.as_str() == Some("") {
                                "Not configured".into()
                            } else {
                                text(value)
                            }
                        ))
                        .wrap(),
                    );
                }
            }
        };
        egui::CollapsingHeader::new("Configured tool switches")
            .default_open(tasks.is_none())
            .show(ui, configured);
        if let Some(target) = open {
            self.open_observability_target(ctx, target);
        }
        if let Some(items) = data["token_saving"].as_array() {
            egui::CollapsingHeader::new("How the Hub reduces repeated work").show(ui, |ui| {
                for item in items {
                    ui.label(format!("• {}", text(item)));
                }
            });
        }
        if let Some(manifest) = data["model_capabilities"].as_object() {
            theme::card(ui).show(ui, |ui| {
                theme::section_heading(
                    ui,
                    "Model task capability",
                    "Qualification states and bounded routes from the current Hub manifest.",
                );
                if let Some(generation_id) = manifest.get("generation_id") {
                    ui.small(format!("Generation ID · {}", text(generation_id)));
                }
                let Some(tasks) = manifest.get("tasks").and_then(Value::as_object) else {
                    theme::empty_state(
                        ui,
                        "Task states unavailable",
                        "The manifest did not return task capability entries.",
                    );
                    return;
                };
                for (task, capability) in tasks {
                    ui.separator();
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(title(task));
                        let (label, color) =
                            task_capability_status(ui, capability["state"].as_str());
                        theme::badge(ui, label, color);
                    });
                    let reason = text(&capability["reason"]);
                    if reason != "Not reported" && !reason.is_empty() {
                        ui.small(reason);
                    }
                    if let Some(routes) = capability["routes"].as_array() {
                        for route in routes {
                            ui.label(format!(
                                "{} · {} · {} · {}",
                                text(&route["model"]),
                                text(&route["purpose"]),
                                text(&route["language"]),
                                text(&route["limits"]),
                            ));
                        }
                    }
                }
            });
        } else {
            theme::empty_state(
                ui,
                "Model task capability unavailable",
                "The Hub did not return a task qualification manifest; no model-task status is inferred.",
            );
        }
    }

    fn workflow_usage(&self, ui: &mut egui::Ui, data: &Value) {
        if data["available"] != true {
            theme::empty_state(ui, "Workflow usage is unavailable", "The Hub did not report an available adoption store. No zero values have been inferred.");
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
        );
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::section_heading(
                ui,
                "Workflow outcomes",
                &format!("{} days of recorded activity", number(&usage["days"])),
            );
            if let Some(daily) = usage["daily"].as_array() {
                daily_chart(ui, daily);
            } else {
                theme::empty_state(
                    ui,
                    "Daily history unavailable",
                    "No daily measurements were returned.",
                );
            }
        });
        ui.add_space(8.0);
        distribution(
            ui,
            "Why work was blocked",
            &usage["blocked_reasons"],
            "reason",
        );
        distribution(
            ui,
            "Terminal failures",
            &usage["terminal_failures"],
            "reason",
        );
        distribution(
            ui,
            "Latency distribution",
            &usage["latency_buckets"],
            "bucket",
        );
        distribution(
            ui,
            "Output size distribution",
            &usage["output_size_buckets"],
            "bucket",
        );
        if let Some(actions) = usage["action_adoption"].as_array() {
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.strong("Recorded actions");
                if actions.is_empty() {
                    ui.small("No action outcomes in this window.");
                }
                for row in actions {
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(format!("{} · {}", text(&row["tool"]), text(&row["action"])));
                        theme::badge(
                            ui,
                            &text(&row["outcome"]),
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
            egui::CollapsingHeader::new(format!(
                "{} previously used actions with no recent activity",
                dormant.len()
            ))
            .show(ui, |ui| {
                for row in dormant {
                    ui.label(text(row));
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
                if data["complete"] == true {
                    "Evidence collection complete"
                } else {
                    "Partial evidence"
                },
                if data["complete"] == true {
                    theme::accent(ui)
                } else {
                    ui.visuals().warn_fg_color
                },
            );
            ui.small(format!(
                "7-day window · generated {}",
                timestamp("generated_at", &data["generated_at"])
            ))
            .on_hover_text(text(&data["generated_at"]));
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
                    "No recent samples; health unknown",
                ),
            ],
        );
        if data["diagnostic_details_available"] != true {
            ui.colored_label(ui.visuals().warn_fg_color, "Detailed diagnostics are off or unavailable. Recommendations use only the permitted evidence.");
        }
        if data["telemetry_available"] != true {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                "Telemetry evidence is unavailable.",
            );
        }
        if self.insights.repair_offset > 0 || coverage["next_error_offset"].as_u64().is_some() {
            ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(
                        enabled && self.insights.repair_offset > 0,
                        egui::Button::new("First evidence page"),
                    )
                    .clicked()
                {
                    self.insights.repair_offset = 0;
                    self.invalidate_insight();
                    self.refresh(ctx);
                }
                if let Some(next) = coverage["next_error_offset"].as_u64() {
                    if ui
                        .add_enabled(enabled, egui::Button::new("Next error evidence"))
                        .clicked()
                    {
                        self.insights.repair_offset = next;
                        self.invalidate_insight();
                        self.refresh(ctx);
                    }
                }
                ui.small(format!(
                    "Error evidence starts at {}",
                    self.insights.repair_offset
                ));
            });
        }
        let Some(priorities) = data["priorities"].as_array() else {
            theme::empty_state(
                ui,
                "Repair priorities unavailable",
                "No recommendation list was returned.",
            );
            return;
        };
        if priorities.is_empty() {
            theme::empty_state(
                ui,
                "No priorities in the available evidence",
                "This does not establish health for unobserved routes or disabled diagnostics.",
            );
        }
        for (index, item) in priorities.iter().enumerate() {
            ui.push_id(index, |ui| {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal_wrapped(|ui| {
                        let priority = item["priority"].as_str().unwrap_or("Unknown");
                        theme::badge(
                            ui,
                            priority,
                            if matches!(priority, "P0" | "P1") {
                                ui.visuals().error_fg_color
                            } else {
                                ui.visuals().warn_fg_color
                            },
                        );
                        ui.strong(text(&item["name"]));
                        ui.small(format!("{} confidence", text(&item["confidence"])));
                    });
                    ui.label(text(&item["action"]));
                    evidence(ui, &item["evidence"]);
                    let target = match item["kind"].as_str() {
                        Some("error") => "Recent errors",
                        Some("endpoint_error_rate" | "endpoint_latency" | "endpoint_queue") => {
                            "Endpoint analytics"
                        }
                        Some("hub" | "component") => "Runtime health",
                        _ => "Telemetry report",
                    };
                    if ui
                        .add_enabled(
                            self.can_navigate(),
                            egui::Button::new(format!("Open {}", view_label(target))),
                        )
                        .clicked()
                    {
                        self.open_observability_target(ctx, target);
                    }
                });
            });
            ui.add_space(6.0);
        }
        egui::CollapsingHeader::new("Coverage and recommendation policy").show(ui, |ui| {
            evidence(ui, coverage);
            evidence(ui, &data["quality_evidence"]);
            evidence(ui, &data["priority_policy"]);
        });
    }

    fn swarm_cards(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, data: &Value, enabled: bool) {
        if data["desktop_root"] != self.repo {
            theme::empty_state(
                ui,
                "Repository changed",
                "Refresh to inspect matching swarms.",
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
            ) {
                self.insights.swarm_offset = offset;
                self.invalidate_insight();
                self.refresh(ctx);
            }
            if rows.is_empty() {
                theme::empty_state(
                    ui,
                    "No swarms on this page",
                    if self.insights.swarm_offset > 0 {
                        "The live inventory may have changed. Return to the first page or adjust the state filter."
                    } else {
                        "No matching coordinated agent work was returned for this repository and state."
                    },
                );
            }
            for row in rows {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    swarm_heading(ui, row, 15.0);
                    ui.small(format!(
                        "Updated {} · {}",
                        timestamp("updated_at", &row["updated_at"]),
                        text(&row["author"])
                    ))
                    .on_hover_text(text(&row["updated_at"]));
                    if ui
                        .add_enabled(
                            enabled
                                && row["swarm_id"]
                                    .as_str()
                                    .is_some_and(|id| !id.trim().is_empty()),
                            egui::Button::new("Open swarm"),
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
                swarm_heading(ui, data, 18.0);
                for key in [
                    "author",
                    "updated_at",
                    "version",
                    "receipt_id",
                    "test_command",
                ] {
                    ui.label(format!(
                        "{} · {}",
                        title(key),
                        if key == "updated_at" {
                            timestamp(key, &data[key])
                        } else {
                            text(&data[key])
                        }
                    ))
                    .on_hover_text(text(&data[key]));
                }
                ui.strong("Target paths");
                if let Some(paths) = data["target_paths"].as_array() {
                    for path in paths {
                        ui.monospace(text(path));
                    }
                }
            });
            ui.add_space(8.0);
            ui.strong("Recorded history");
            if let Some(history) = data["history"].as_array() {
                if history.is_empty() {
                    ui.small("No history entries recorded.");
                }
                for (index, row) in history.iter().enumerate() {
                    ui.push_id(index, |ui| {
                        theme::card(ui).show(ui, |ui| evidence(ui, row));
                    });
                }
            } else {
                ui.small("History was not reported.");
            }
        } else {
            theme::empty_state(ui, "Selection changed", "Refresh the selected swarm.");
        }
    }

    fn blackboard_cards(&self, ui: &mut egui::Ui, data: &Value) {
        ui.horizontal_wrapped(|ui| {
            ui.strong(format!("Board {}", text(&data["board_id"])));
            theme::badge(ui, "Task scoped", theme::accent(ui));
        });
        let rows: Vec<Value> = if let Some(sections) = data["sections"].as_object() {
            sections.values().cloned().collect()
        } else {
            data.get("section").cloned().into_iter().collect()
        };
        if rows.is_empty() {
            theme::empty_state(ui,"No shared sections yet","The selected task board exists as an empty result. No shared notes have been returned.");
        }
        for row in rows {
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.strong(text(&row["section"]));
                    theme::badge(
                        ui,
                        &format!("v{}", text(&row["version"])),
                        theme::accent(ui),
                    );
                });
                ui.small(format!(
                    "{} · {}",
                    text(&row["author"]),
                    timestamp("timestamp", &row["timestamp"])
                ))
                .on_hover_text(text(&row["timestamp"]));
                evidence(ui, &row["content"]);
                egui::CollapsingHeader::new("Version clock")
                    .id_salt(text(&row["section"]))
                    .show(ui, |ui| evidence(ui, &row["clock"]));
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
            ) {
                self.insights.daemon_offset = offset;
                self.invalidate_insight();
                self.refresh(ctx);
            }
            if rows.is_empty() {
                theme::empty_state(
                    ui,
                    "No managed processes on this page",
                    if self.insights.daemon_offset > 0 {
                        "The live inventory may have changed. Return to the first page to review the current task processes."
                    } else {
                        "Only processes started and tracked by the Hub for this task appear here."
                    },
                );
            }
            for row in rows {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(text(&row["name"]));
                        theme::badge(
                            ui,
                            &text(&row["status"]),
                            theme::state_color(ui, row["status"].as_str().unwrap_or("")),
                        );
                    });
                    ui.add(
                        egui::Label::new(text(&row["command"]))
                            .wrap()
                            .selectable(true),
                    );
                    ui.small(format!(
                        "PID {} · uptime {} · TTL {}",
                        text(&row["pid"]),
                        duration(&row["uptime_seconds"]),
                        duration(&row["ttl_remaining_seconds"])
                    ))
                    .on_hover_text(format!(
                        "Uptime: {} seconds\nTTL: {} seconds",
                        text(&row["uptime_seconds"]),
                        text(&row["ttl_remaining_seconds"])
                    ));
                    if ui
                        .add_enabled(
                            enabled
                                && row["daemon_id"]
                                    .as_str()
                                    .is_some_and(|id| !id.trim().is_empty()),
                            egui::Button::new("Inspect process & output"),
                        )
                        .clicked()
                    {
                        self.insights.daemon_id =
                            row["daemon_id"].as_str().unwrap_or_default().into();
                        self.invalidate_insight();
                        self.refresh(ctx);
                    }
                });
                ui.add_space(6.0);
            }
        } else if data["daemon_id"] == self.insights.daemon_id {
            if ui
                .add_enabled(enabled, egui::Button::new("All processes"))
                .clicked()
            {
                self.insights.daemon_id.clear();
                self.invalidate_insight();
                self.refresh(ctx);
            }
            metric_row(
                ui,
                &[
                    ("Process", text(&data["pid"]), "Reported process ID"),
                    (
                        "Status",
                        text(&data["status"]),
                        "Latest observed process state",
                    ),
                ],
            );
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.strong(text(&data["name"]));
                ui.label(text(&data["command"]));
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
                        title(key),
                        if key.ends_with("_seconds") {
                            duration(&data[key])
                        } else {
                            text(&data[key])
                        }
                    ))
                    .on_hover_text(text(&data[key]));
                }
            });
            theme::card(ui).show(ui,|ui| {
                ui.set_min_width(ui.available_width()); ui.strong("Latest captured output");
                ui.small("Up to 30 lines / 8 KiB from the task-owned process buffer. Refresh for the latest sample.");
                if let Some(output)=data["log_tail"].as_str() {
                    let output = text(&Value::String(output.into()));
                    if ui.add_enabled(!output.is_empty(),egui::Button::new("Copy process output")).clicked() { ui.ctx().copy_text(output.clone()); }
                    if output.is_empty() { ui.small("No output is retained in this buffer."); }
                    else { ui.add(egui::Label::new(egui::RichText::new(&output).monospace()).wrap().selectable(true)); }
                } else { ui.small("Captured output was not reported."); }
            });
        } else {
            theme::empty_state(ui, "Selection changed", "Refresh the selected process.");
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
        assert!(capability_reason(&json!({"state":"green","routes":[]}))
            .contains("No eligible execution route"));
    }

    #[test]
    fn route_limits_keep_actual_context_zero_generation_and_unknown_fields_distinct() {
        let route = json!({"limits":{"max_input_tokens":512,"max_output_tokens":0,
            "max_context_tokens":512,"max_items":4}});
        let rendered = capability_envelope(&route);
        assert!(rendered.contains("Input ≤ 512 tokens"));
        assert!(rendered.contains("Output ≤ 0 tokens"));
        assert!(rendered.contains("≤ 4 items"));
        assert!(!rendered.contains("131072"));
        assert!(capability_envelope(&json!({"limits":{}})).contains("Unknown"));
    }

    #[test]
    fn capability_workspace_exposes_qualified_scope_and_generation() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let data = json!({"version":"test","features":{"tasks":true},"capability_generation":"generation-a",
            "execution_capabilities":{"schema_version":2,"generation_id":"generation-a","profile":"cpu",
                "tasks":{"classify":{"state":"green","quality":"qualified","reason":"qualified_and_measured",
                    "routes":[{"model":"tiny-specialist","purpose":"log_level","language":"en","domain":"general",
                        "modality":"text","provider":"ollama","device_kind":"cpu","device":"test CPU",
                        "receipt_id":"reviewed-cases","limits":{"max_input_tokens":2048,"max_output_tokens":256,
                            "max_context_tokens":4096,"max_labels":4}}]},
                    "semantic_analysis":{"state":"grey","quality":"unknown","reason":"insufficient_task_evidence","routes":[]}}}});
        let mut app = app("Capabilities", data);
        let size = egui::vec2(1000.0, 900.0);
        let _ = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(size, vec![]), |ui| app.render_ui(ui));
        let content = painted(&output);
        for expected in [
            "Qualified local tasks",
            "generation-a",
            "1 eligible",
            "1 unknown",
            "tiny-specialist",
            "Purpose: log_level",
            "Input ≤ 2048 tokens",
            "Current task qualification is missing",
        ] {
            assert!(
                content.contains(expected),
                "missing capability evidence: {expected} in {content}"
            );
        }
        assert!(!content.contains("Capability models"));
        assert!(!content.contains("Configured on"));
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
            daily_chart(ui, &[json!({"day":"2026-11-30"})])
        });
        assert!(painted(&missing).contains("Daily history unavailable"));
        assert!(!painted(&missing).contains("outcomes are zero"));
        let zero = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 500.0), vec![]), |ui| {
            daily_chart(ui, &[day("2026-11-30", 0)])
        });
        assert!(painted(&zero).contains("All reported daily outcomes are zero"));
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

    #[test]
    fn all_six_workspaces_render_primary_content_inside_the_compact_window() {
        let cases = [
            (
                "Capabilities",
                json!({"features":{"tasks":true},"version":"test"}),
                Some("Open Tasks"),
                "Configuration availability",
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
                        {"model":"model-a","purpose":"classification","language":"en","limits":"up to 256 tokens"}]},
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
            "Eligible",
            "model-a",
            "up to 256 tokens",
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
                inventory_pager(ui, &data, 100, 100, "swarms", enabled);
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
                        selected =
                            inventory_pager(ui, &data, 100, 100, "swarms", enabled).or(selected);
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
    fn iso_timestamps_are_concise_without_changing_the_reported_timezone() {
        assert_eq!(
            timestamp("generated_at", &json!("2026-11-30T12:34:56.123456+00:00")),
            "30 Nov 2026 · 12:34 UTC"
        );
        assert_eq!(
            timestamp("generated_at", &json!("2026-11-30T12:34:56Z")),
            "30 Nov 2026 · 12:34 UTC"
        );
        assert_eq!(
            timestamp("generated_at", &json!("2026-11-30T12:34:56.12+02:30")),
            "30 Nov 2026 · 12:34 UTC+02:30"
        );
        assert_eq!(
            timestamp("generated_at", &json!("2026-11-30T12:34:56")),
            "30 Nov 2026 · 12:34"
        );
        for invalid in [
            "2026-02-31T12:34:56Z",
            "2026-11-30T99:34:56Z",
            "2026-11-30T12:34:56.bad",
            "not a timestamp",
        ] {
            assert_eq!(timestamp("generated_at", &json!(invalid)), invalid);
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
                inventory_pager(ui, &data, offset, returned, "swarms", true);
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
    fn evidence_presents_summary_goal_and_next_step_before_remaining_fields() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let data = json!({"a_incidental":"Retained evidence","Goal":"Operational goal","NEXT_STEP":"Useful next step","Summary":"Useful summary","z_other":"Other retained data"});
        let output = crate::run_ui_frame(&ctx, input(egui::vec2(800.0, 600.0), vec![]), |ui| {
            evidence(ui, &data)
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
