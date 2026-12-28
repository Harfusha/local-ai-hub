use super::super::*;

#[path = "i18n/commands.rs"]
mod translations;
use std::collections::BTreeMap;

fn approved_operation_fields(operation: &Value, values: &BTreeMap<String, Value>) -> Value {
    let fields = operation
        .get("fields")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(|field| {
            let name = field.get("name")?.as_str()?;
            values
                .get(name)
                .cloned()
                .map(|value| (name.to_owned(), value))
        })
        .collect();
    Value::Object(fields)
}

fn catalog_has_operation(catalog: &[Value], name: &str) -> bool {
    catalog
        .iter()
        .any(|operation| operation["name"].as_str() == Some(name))
}

fn approved_operation_fields_complete(operation: &Value, values: &BTreeMap<String, Value>) -> bool {
    operation
        .get("fields")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .all(|field| {
            let required = field["required"] == true;
            let Some(name) = field["name"].as_str() else {
                return !required;
            };
            let value = values.get(name);
            if field["kind"] == "integer" {
                let Some(value) = value else {
                    return !required;
                };
                let Some(value) = value.as_str() else {
                    return false;
                };
                if value.is_empty() {
                    return !required || field["allow_empty"] == true;
                }
                let Ok(value) = value.trim().parse::<i64>() else {
                    return false;
                };
                return field["min"].as_i64().is_none_or(|min| value >= min)
                    && field["max"].as_i64().is_none_or(|max| value <= max);
            }
            if !required {
                return true;
            }
            let Some(value) = value else {
                return false;
            };
            if field["allow_empty"] == true {
                return value.is_string();
            }
            if field["kind"] == "bool" {
                value.is_boolean()
            } else {
                value.as_str().is_some_and(|value| !value.trim().is_empty())
            }
        })
}

fn command_metrics(snapshot: &Value) -> Vec<(&'static str, String)> {
    let Some(stats) = snapshot.get("commands").and_then(Value::as_object) else {
        return Vec::new();
    };
    let mut metrics: Vec<_> = [("Executed", "executed"), ("Blocked", "blocked")]
        .into_iter()
        .filter_map(|(label, key)| {
            stats
                .get(key)
                .and_then(Value::as_u64)
                .map(|count| (label, count.to_string()))
        })
        .collect();
    if let Some(count) = stats.get("active_count").and_then(Value::as_u64) {
        metrics.push(("Running", count.to_string()));
    }
    metrics
}

#[cfg(test)]
fn command_active_rows(snapshot: &Value, locale: crate::settings::Locale) -> Option<Vec<String>> {
    let active = snapshot.get("commands")?.get("active")?.as_array()?;
    Some(
        active
            .iter()
            .map(|entry| {
                let class: String = entry
                    .get("class")
                    .and_then(Value::as_str)
                    .unwrap_or(translations::text(locale, "command"))
                    .chars()
                    .take(40)
                    .collect();
                let age = entry
                    .get("age_ms")
                    .and_then(Value::as_u64)
                    .map(|age| format!("{age} ms"))
                    .unwrap_or_else(|| translations::text(locale, "age unavailable").into());
                format!("{class} · running · {age}")
            })
            .collect(),
    )
}

fn command_blocked_reasons(snapshot: &Value) -> Option<Vec<String>> {
    let reasons = snapshot
        .get("commands")?
        .get("blocked_by_reason")?
        .as_object()?;
    let mut rows: Vec<_> = reasons
        .iter()
        .filter_map(|(reason, count)| {
            let count = count.as_u64()?;
            let reason: String = reason.chars().take(160).collect();
            Some((count, reason))
        })
        .collect();
    rows.sort_by(|(left_count, left_reason), (right_count, right_reason)| {
        right_count
            .cmp(left_count)
            .then_with(|| left_reason.cmp(right_reason))
    });
    Some(
        rows.into_iter()
            .map(|(count, reason)| format!("{reason}: {count}"))
            .collect(),
    )
}

struct CommandRow {
    name: Option<String>,
    class: String,
    outcome: &'static str,
    duration: String,
    duration_ms: Option<u64>,
    age: String,
    age_ms: Option<u64>,
    cwd: String,
    timeout: String,
    timeout_seconds: Option<f64>,
    execution_id: Option<String>,
    exit_code: Option<i64>,
    output_truncated: Option<bool>,
}

struct CommandRows {
    rows: Vec<CommandRow>,
    returned_count: usize,
}

const COMMAND_DETAILS_WIDTH: f32 = 104.0;

fn command_rows(snapshot: &Value, active: bool, locale: crate::settings::Locale) -> Option<CommandRows> {
    let source = if active { "active" } else { "recent" };
    let entries = snapshot.get("commands")?.get(source)?.as_array()?;
    let missing = translations::text(locale, "Not reported");
    let rows = entries.iter().take(24).map(|entry| {
        // The broker's command field can contain arguments. Only expose metadata.
        let text = |key: &str| entry[key].as_str().filter(|value| !value.trim().is_empty());
        let outcome = if active {
            "running"
        } else {
            match text("outcome") {
                Some("succeeded") => "succeeded",
                Some("failed") => "failed",
                Some("cancelled") => "cancelled",
                Some("timed_out") => "timed out",
                _ => "unknown",
            }
        };
        let age_ms = entry["age_ms"].as_u64();
        let age = age_ms.map(|ms| {
            if active {
                format_age(ms)
            } else if locale == crate::settings::Locale::Czech {
                format!("před {}", format_age(ms))
            } else {
                format!("{} ago", format_age(ms))
            }
        }).unwrap_or_else(|| translations::text(locale, "age unavailable").into());
        let duration_ms = entry["duration_ms"].as_u64();
        let timeout_seconds = entry["timeout_seconds"].as_f64()
            .filter(|seconds| seconds.is_finite() && *seconds >= 0.0)
            .or_else(|| entry["timeout_ms"].as_u64().map(|ms| ms as f64 / 1000.0));
        let timeout = timeout_seconds.map(|seconds| format!("{seconds} s"))
            .unwrap_or_else(|| missing.into());
        CommandRow {
            name: text("name").filter(|name| {
                *name != "unknown" && name.chars().count() <= 80
                    && !name.contains(['/', '\\']) && !name.chars().any(char::is_control)
            }).map(str::to_owned),
            class: text("class").unwrap_or(translations::text(locale, "command")).chars().take(80).collect(),
            outcome,
            duration: duration_ms.map(|ms| format_duration(ms, locale))
                .unwrap_or_else(|| translations::text(locale, "duration unavailable").into()),
            duration_ms,
            age,
            age_ms,
            cwd: text("cwd").unwrap_or(missing).into(),
            timeout,
            timeout_seconds,
            execution_id: text("execution_id").map(str::to_owned),
            exit_code: if active { None } else { entry["exit_code"].as_i64() },
            output_truncated: if active { None } else { entry["output_truncated"].as_bool() },
        }
    }).collect();
    Some(CommandRows { rows, returned_count: entries.len() })
}

fn format_age(ms: u64) -> String {
    if ms < 1_000 {
        format!("{ms} ms")
    } else if ms < 60_000 {
        format!("{} s", ms / 1_000)
    } else if ms < 3_600_000 {
        format!("{} min", ms / 60_000)
    } else if ms < 86_400_000 {
        let hours = ms / 3_600_000;
        let minutes = (ms % 3_600_000) / 60_000;
        if minutes == 0 { format!("{hours} h") } else { format!("{hours} h {minutes} min") }
    } else {
        let days = ms / 86_400_000;
        let hours = (ms % 86_400_000) / 3_600_000;
        if hours == 0 { format!("{days} d") } else { format!("{days} d {hours} h") }
    }
}

fn format_duration(ms: u64, locale: crate::settings::Locale) -> String {
    if ms < 1_000 {
        format!("{ms} ms")
    } else if ms < 60_000 {
        let tenths = (ms + 50) / 100;
        let decimal = if locale == crate::settings::Locale::Czech { ',' } else { '.' };
        if tenths % 10 == 0 {
            format!("{} s", tenths / 10)
        } else {
            format!("{}{decimal}{} s", tenths / 10, tenths % 10)
        }
    } else {
        let minutes = ms / 60_000;
        let seconds = (ms % 60_000) / 1_000;
        if seconds == 0 { format!("{minutes} min") } else { format!("{minutes} min {seconds} s") }
    }
}

fn command_recent_rows(snapshot: &Value, locale: crate::settings::Locale) -> Option<CommandRows> {
    command_rows(snapshot, false, locale)
}

fn path_picker_label(kind: &str, locale: crate::settings::Locale) -> Option<&'static str> {
    match kind {
        "file" => Some(translations::text(locale, "Choose file…")),
        "directory" => Some(translations::text(locale, "Choose folder…")),
        _ => None,
    }
}

// A completed entry's age measures time since execution, not time spent running.
fn command_timeout_usage(row: &CommandRow) -> Option<f64> {
    let seconds = row.timeout_seconds.filter(|limit| *limit > 0.0)?;
    let elapsed = if row.outcome == "running" { row.age_ms } else { row.duration_ms }?;
    let ratio = elapsed as f64 / 1000.0 / seconds;
    ratio.is_finite().then_some(ratio)
}

fn command_detail(ui: &mut egui::Ui, row: &CommandRow, locale: crate::settings::Locale) {
    let tr = |key| translations::text(locale, key);
    ui.horizontal_wrapped(|ui| {
        if let Some(name) = &row.name {
            ui.strong(name);
        }
        theme::badge(ui, &format!("{}: {}", tr("Execution class"), row.class), theme::muted(ui));
        theme::badge(ui, &format!("{}: {}", tr("Status"), tr(row.outcome)), theme::state_color(ui, row.outcome));
        if row.outcome != "running" {
            let code = row.exit_code.map(|code| code.to_string()).unwrap_or_else(|| tr("Not reported").into());
            ui.label(format!("{}: {code}", tr("Exit code")));
        }
    });
    let timings = [
        ("Age", &row.age, "Age in milliseconds", row.age_ms),
        ("Duration", &row.duration, "Duration in milliseconds", row.duration_ms),
        ("Timeout", &row.timeout, "", None),
    ];
    let fields = timings.iter().filter(|(label, ..)| *label != "Duration" || row.outcome != "running")
        .collect::<Vec<_>>();
    let columns = if ui.available_width() >= 170.0 * fields.len() as f32 { fields.len() } else { 1 };
    for group in fields.chunks(columns) {
        ui.columns(columns, |cells| {
            for (cell, &(label, value, exact, ms)) in cells.iter_mut().zip(group.iter().copied()) {
                cell.strong(format!("{}: {value}", tr(label)));
                if let Some(ms) = ms {
                    cell.small(format!("{}: {ms}", tr(exact)));
                }
            }
        });
    }
    if let Some(usage) = command_timeout_usage(row) {
        let color = if usage >= 1.0 { ui.visuals().warn_fg_color } else { theme::accent(ui) };
        let elapsed = if row.outcome == "running" { &row.age } else { &row.duration };
        let label = format!("{elapsed} / {}", row.timeout);
        theme::meter(ui, usage.min(1.0) as f32, Some(&label), ui.available_width(), color);
    }
    ui.add(egui::Label::new(format!("{}: {}", tr("Working directory"), row.cwd)).wrap().selectable(true));
    if row.outcome != "running" {
        if row.output_truncated == Some(true) {
            ui.colored_label(ui.visuals().warn_fg_color, tr("The command output was truncated."));
        }
        ui.small(tr("Command history does not include output."));
    }
    if let Some(id) = &row.execution_id {
        ui.label(format!("{}: {id}", tr("Execution ID")));
    }
    ui.small(tr("Command text and arguments stay hidden; the working directory is shown for context."));
}

fn command_column_widths(available_width: f32, item_spacing: f32, details_width: f32) -> [f32; 6] {
    let columns_width = (available_width - item_spacing * 6.0 - details_width).max(0.0);
    [21.0, 24.0, 12.0, 12.0, 12.0, 19.0]
        .map(|weight| columns_width * weight / 100.0)
}

fn command_cells(
    ui: &mut egui::Ui,
    row: Option<&CommandRow>,
    locale: crate::settings::Locale,
    column_widths: [f32; 6],
) {
    let tr = |key| translations::text(locale, key);
    let labels = ["Command", "Status", "Age", "Duration", "Timeout", "Working directory"];
    // Status has stable geometry; long names and paths truncate inside fixed cells.
    for (index, width) in column_widths.into_iter().enumerate() {
        let (value, color) = if let Some(row) = row {
            let result = row.exit_code.map(|code| format!("{} · {code}", tr(row.outcome)));
            let value = match index {
                0 => row.name.as_deref().unwrap_or(&row.class),
                1 => result.as_deref().unwrap_or_else(|| tr(row.outcome)),
                2 => &row.age,
                3 if row.outcome == "running" => "—",
                3 => &row.duration,
                4 => &row.timeout,
                _ => &row.cwd,
            };
            let color = match (index, row.outcome) {
                (1, "succeeded") => theme::status_color(ui, Some(true)),
                (1, "failed" | "timed out") => ui.visuals().error_fg_color,
                (1, "running") => theme::accent(ui),
                _ => ui.visuals().text_color(),
            };
            (value.to_owned(), color)
        } else {
            (tr(labels[index]).to_owned(), theme::muted(ui))
        };
        let missing = row.is_some_and(|entry| match index {
            2 => entry.age_ms.is_none(),
            3 => entry.duration_ms.is_none(),
            4 => entry.timeout_seconds.is_none(),
            5 => entry.cwd == tr("Not reported"),
            _ => false,
        });
        // The expanded view and hover retain the exact reason for an empty cell.
        let mut text = if missing {
            egui::RichText::new("—").color(theme::muted(ui))
        } else {
            egui::RichText::new(&value).color(color)
        };
        if index == 5 && row.is_some() {
            text = text.monospace();
        }
        if index == 5 {
            ui.allocate_ui_with_layout(egui::vec2(width, 22.0),
                egui::Layout::left_to_right(egui::Align::Center), |ui| {
                    ui.set_width(width);
                    ui.add_space(8.0);
                    ui.add(egui::Label::new(text).truncate()).on_hover_text(value);
                });
        } else {
            ui.allocate_ui_with_layout(egui::vec2(width, 22.0),
                egui::Layout::top_down(egui::Align::Min), |ui| {
                    ui.set_width(width);
                    ui.add(egui::Label::new(text).truncate()).on_hover_text(value);
                    if index == 4 {
                        if let Some(usage) = row.and_then(command_timeout_usage) {
                            let tint = if usage >= 1.0 { ui.visuals().warn_fg_color } else { theme::accent(ui) };
                            theme::progress_track(ui, usage.min(1.0) as f32, width, tint);
                        }
                    }
                });
        }
    }
}

fn command_table_header(ui: &mut egui::Ui, locale: crate::settings::Locale,
    column_widths: [f32; 6], details_width: f32) {
    let tr = |key| translations::text(locale, key);
    ui.horizontal(|ui| {
        command_cells(ui, None, locale, column_widths);
        ui.allocate_ui_with_layout(egui::vec2(details_width, 22.0),
            egui::Layout::top_down(egui::Align::Min), |ui| {
                ui.set_width(details_width);
                ui.label(egui::RichText::new(tr("Details")).color(theme::muted(ui)));
            });
    });
}

fn command_details_toggle(ui: &mut egui::Ui, is_open: bool,
    locale: crate::settings::Locale, width: f32) -> bool {
    let response = ui.allocate_ui_with_layout(egui::vec2(width, 22.0),
        egui::Layout::top_down(egui::Align::Min), |ui| {
            ui.set_width(width);
            ui.selectable_label(is_open, translations::text(locale, "Details"))
        });
    response.inner.clicked()
}

fn command_compact_row(ui: &mut egui::Ui, row: &CommandRow, active: bool,
    locale: crate::settings::Locale, is_open: bool) -> bool {
    let tr = |key| translations::text(locale, key);
    let available = ui.available_width();
    let spacing = ui.spacing().item_spacing.x;
    let details_width = COMMAND_DETAILS_WIDTH;
    let status_width = 104.0;
    let age_width = 112.0;
    let duration_width = 140.0;
    let status = row.exit_code.map(|code| format!("{} · {code}", tr(row.outcome)))
        .unwrap_or_else(|| tr(row.outcome).to_owned());
    let status_color = match row.outcome {
        "succeeded" => theme::status_color(ui, Some(true)),
        "failed" | "timed out" => ui.visuals().error_fg_color,
        "running" => theme::accent(ui),
        _ => theme::muted(ui),
    };
    let name = row.name.as_deref().unwrap_or(&row.class);
    let name_cell = |ui: &mut egui::Ui, width: f32| {
        ui.allocate_ui_with_layout(egui::vec2(width, 22.0),
            egui::Layout::top_down(egui::Align::Min), |ui| {
                ui.set_width(width);
                ui.add(egui::Label::new(egui::RichText::new(name).strong()).truncate())
                    .on_hover_text(name);
            });
    };
    let status_cell = |ui: &mut egui::Ui| {
        ui.allocate_ui_with_layout(egui::vec2(status_width, 22.0),
            egui::Layout::top_down(egui::Align::Min), |ui| {
                ui.set_width(status_width);
                ui.add(egui::Label::new(egui::RichText::new(&status).color(status_color)).truncate())
                    .on_hover_text(&status);
            });
    };
    let value_cell = |ui: &mut egui::Ui, value: &str, width: f32| {
        ui.allocate_ui_with_layout(egui::vec2(width, 22.0),
            egui::Layout::top_down(egui::Align::Min), |ui| {
                ui.set_width(width);
                ui.add(egui::Label::new(value).truncate()).on_hover_text(value);
            });
    };
    let age = format!("{}: {}", tr("Age"), row.age);
    let duration = format!("{}: {}", tr("Duration"), row.duration);
    let timeout = format!("{}: {}", tr("Timeout"), row.timeout);
    let working_directory = format!("{}: {}", tr("Working directory"), row.cwd);
    let compact = available >= 620.0;
    if compact {
        let name_width = (available - status_width - age_width - duration_width
            - details_width - spacing * 4.0).max(0.0);
        ui.horizontal(|ui| {
            name_cell(ui, name_width);
            status_cell(ui);
            value_cell(ui, &age, age_width);
            value_cell(ui, if active { &timeout } else { &duration }, duration_width);
            command_details_toggle(ui, is_open, locale, details_width)
        }).inner
    } else {
        let toggle_width = details_width;
        ui.vertical(|ui| {
            let clicked = ui.horizontal(|ui| {
                let name_width = (available - status_width - toggle_width - spacing * 2.0).max(0.0);
                name_cell(ui, name_width);
                status_cell(ui);
                command_details_toggle(ui, is_open, locale, toggle_width)
            }).inner;
            ui.horizontal_wrapped(|ui| {
                for (present, detail) in [
                    (row.age_ms.is_some(), &age),
                    (!active && row.duration_ms.is_some(), &duration),
                    (row.timeout_seconds.is_some(), &timeout),
                    (row.cwd != tr("Not reported"), &working_directory),
                ] {
                    if present {
                        ui.add(egui::Label::new(egui::RichText::new(detail).small()).wrap());
                    }
                }
            });
            clicked
        }).inner
    }
}

fn command_feed(ui: &mut egui::Ui, rows: Option<CommandRows>, active: bool,
    reported: Option<u64>, locale: crate::settings::Locale, columns: Option<[f32; 6]>) {
    let tr = |key| translations::text(locale, key);
    let Some(rows) = rows else {
        ui.small(tr(if active { "Running command details unavailable in the current snapshot." }
            else { "Command execution history unavailable in the current snapshot." }));
        return;
    };
    let shown = rows.rows.len();
    let count = reported.unwrap_or_default().max(rows.returned_count as u64);
    if count > shown as u64 {
        let template = if !active {
            "Showing first {shown} of {count} returned command results."
        } else if reported == Some(count) {
            "Showing first {shown} of {count} active commands reported."
        } else {
            "Showing first {shown} of {count} returned active command rows."
        };
        ui.small(tr(template).replace("{shown}", &shown.to_string()).replace("{count}", &count.to_string()));
    }
    if count == 0 {
        ui.small(tr(if active { "No commands running." } else { "No recent command executions." }));
    }
    for (index, row) in rows.rows.iter().enumerate() {
        let identity = row.execution_id.clone().unwrap_or_else(|| {
            format!("unidentified-{index}-{}-{}-{}", row.class, row.cwd, row.age)
        });
        ui.scope(|ui| {
            ui.spacing_mut().item_spacing.y = 3.5;
            ui.separator();
            ui.push_id((active, identity), |ui| {
                let details_id = ui.scope_id().with("command_details");
                let mut details_open = ui.data(|data| data.get_temp::<bool>(details_id).unwrap_or(false));
                let details_width = COMMAND_DETAILS_WIDTH;
                let clicked = if let Some(column_widths) = columns {
                    ui.horizontal(|ui| {
                        command_cells(ui, Some(row), locale, column_widths);
                        command_details_toggle(ui, details_open, locale, details_width)
                    }).inner
                } else {
                    command_compact_row(ui, row, active, locale, details_open)
                };
                if clicked {
                    details_open = !details_open;
                    ui.data_mut(|data| data.insert_temp(details_id, details_open));
                }
                if details_open {
                    theme::card(ui).inner_margin(10).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        command_detail(ui, row, locale);
                    });
                }
            });
        });
    }
}

fn blocked_commands(ui: &mut egui::Ui, snapshot: &Value, locale: crate::settings::Locale) {
    let tr = |key| translations::text(locale, key);
    ui.label(theme::title(tr("Blocked command reasons"), 17.0));
    let Some(rows) = command_blocked_reasons(snapshot) else {
        ui.small(tr("Blocked command reasons unavailable in the current snapshot."));
        return;
    };
    let total = snapshot["commands"]["blocked"].as_u64();
    if rows.is_empty() {
        ui.small(tr(if total == Some(0) { "No blocked commands reported." }
            else { "Blocked command reasons unavailable in the current snapshot." }));
        return;
    }
    for row in rows {
        let Some((reason, count)) = row.rsplit_once(": ") else { continue };
        let label = match reason {
            "command policy denied execution" | "command not in safe broker allowlist" => tr("This command is not allowed by the current policy."),
            "unknown command requires explicit unknown and mutation authorization" => tr("The project does not allow this unrecognized command."),
            _ => reason,
        };
        ui.separator();
        ui.horizontal_wrapped(|ui| {
            theme::badge(ui, count, ui.visuals().warn_fg_color);
            ui.add(egui::Label::new(label).wrap());
        });
        if let (Ok(value), Some(total)) = (count.parse::<u64>(), total) {
            if total > 0 && value <= total {
                theme::meter(ui, value as f32 / total as f32, None, 280.0, ui.visuals().warn_fg_color);
            }
        }
    }
}

impl Desktop {
    pub(super) fn commands(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Commands" {
            let locale = self.locale;
            let tr = |key| translations::text(locale, key);
            let key = ui.scope_id().with(("command_scope", self.scope_id));
            let mut scope = ui.data(|data| data.get_temp::<usize>(key).unwrap_or_default());
            let mut catalog = false;
            ui.horizontal_wrapped(|ui| {
                for (index, label) in ["All runs", "Running", "Recent executions", "Blocked"].iter().enumerate() {
                    if theme::tab(ui, tr(label), scope == index).clicked() {
                        scope = index;
                    }
                }
                catalog = theme::quiet_button(ui, tr("Approved actions")).clicked();
                if catalog_has_operation(&self.operator_catalog, "Supervisor status")
                    && theme::quiet_button(ui, tr("Read supervisor status")).clicked()
                {
                    self.run_operator_operation(ctx, "Supervisor status", Value::Object(Default::default()));
                }
            });
            if catalog {
                if let Some((page, view)) = view_destination("Approved actions") {
                    self.open_destination(ctx, page, view);
                }
                return;
            }
            ui.data_mut(|data| data.insert_temp(key, scope));
            let Some(status) = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Commands") else {
                ui.small(tr("Command counters unavailable in the current snapshot."));
                return;
            };
            // /api/live/status exposes broker metadata only in the full response.
            // Never interpret the feature flag or a light response as an empty history.
            let snapshot = &status["runtime_stats"];
            if !snapshot["commands"].as_object().is_some_and(|stats| !stats.is_empty()) {
                let message = if status.pointer("/debug_traces/enabled") == Some(&Value::Bool(false)) {
                    "Detailed diagnostics are off. Command history is unavailable."
                } else {
                    "The Hub did not return command history. Check detailed diagnostics or refresh."
                };
                ui.label(tr(message));
                if ui.add_enabled(self.can_navigate(), egui::Button::new(tr("Telemetry settings"))).clicked() {
                    self.open_telemetry_settings(ctx);
                }
                return;
            }
            if status["snapshot_stale"] == true
                || status["dependency_status"]["runtime_stats.commands"]["stale"] == true
                || status["dependency_status"]["runtime_stats.commands"]["degraded"] == true
            {
                ui.colored_label(ui.visuals().warn_fg_color, tr("Last reported commands. Refresh before relying on these states."));
            }
            let metrics = command_metrics(snapshot);
            if !metrics.is_empty() && ui.available_width() >= metrics.len() as f32 * 145.0 {
                ui.columns(metrics.len(), |columns| {
                    for (cell, (label, count)) in columns.iter_mut().zip(&metrics) {
                        let color = match *label {
                            "Blocked" if count != "0" => cell.visuals().warn_fg_color,
                            "Running" => theme::accent(cell),
                            _ => theme::section_color(cell, 2),
                        };
                        theme::metric(cell, tr(*label), count, "", color);
                    }
                });
            } else {
                ui.horizontal_wrapped(|ui| {
                    for (label, count) in metrics {
                        theme::badge(ui, &format!("{}  {count}", tr(label)), theme::section_color(ui, 2));
                    }
                });
            }
            if scope == 3 {
                blocked_commands(ui, snapshot, locale);
                return;
            }
            let wide = ui.available_width() >= 840.0;
            let columns = if wide {
                Some(command_column_widths(
                    ui.available_width(),
                    ui.spacing().item_spacing.x,
                    COMMAND_DETAILS_WIDTH,
                ))
            } else {
                None
            };
            let active = (scope != 2).then(|| command_rows(snapshot, true, locale)).flatten();
            let recent = (scope != 1).then(|| command_recent_rows(snapshot, locale)).flatten();
            if active.as_ref().is_some_and(|rows| rows.returned_count == 0)
                && recent.as_ref().is_some_and(|rows| rows.returned_count == 0)
                && snapshot["commands"]["active_count"].as_u64().is_none_or(|count| count == 0)
            {
                theme::empty_state(ui, tr("No commands running."), tr("No recent command executions."));
                return;
            }
            if let Some(column_widths) = columns.filter(|_| {
                active.iter().chain(&recent).any(|records| !records.rows.is_empty())
            }) {
                command_table_header(ui, locale, column_widths, COMMAND_DETAILS_WIDTH);
            }
            ui.push_id(self.scope_id, |ui| {
                if scope != 2 {
                    command_feed(ui, active, true,
                        snapshot["commands"]["active_count"].as_u64(), locale, columns);
                }
                if scope != 1 {
                    command_feed(ui, recent, false, None, locale, columns);
                }
            });
        }
        if self.current() == "Worktrees" {
            self.worktrees(ui);
        }
        if self.current() == "Approved actions" {
            self.approved_actions(ui, ctx);
        }
    }

    fn approved_actions(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if theme::quiet_button(ui, translations::text(self.locale, "Command history")).clicked() {
            if let Some((page, view)) = view_destination("Commands") {
                self.open_destination(ctx, page, view);
            }
            return;
        }
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            if self.operator_catalog.is_empty() {
                ui.small(crate::navigation::localized_view_description(self.locale, "Approved actions"));
            }
            self.approved_action_form(ui, ctx);
        });
    }

    fn approved_action_form(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.operator_catalog.is_empty() {
            if self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id && operation.label == "Operator catalog"
            }) {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(translations::text(self.locale, "Loading approved actions…"));
                });
                return;
            }
            let catalog_response = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Operator catalog");
            let (message, button) = match catalog_response {
                Some(response)
                    if response["success"] == true
                        && response["operations"].as_array().is_some_and(Vec::is_empty) =>
                {
                    (
                        Some(translations::text(
                            self.locale,
                            "No approved operations are currently available.",
                        )),
                        translations::text(self.locale, "Reload approved actions"),
                    )
                }
                Some(_) => (
                    Some(translations::text(
                        self.locale,
                        "Approved actions could not be loaded.",
                    )),
                    translations::text(self.locale, "Retry loading approved actions"),
                ),
                None => (
                    None,
                    translations::text(self.locale, "Load approved actions"),
                ),
            };
            if let Some(message) = message {
                ui.label(message);
            }
            if theme::primary_button(ui, button).clicked() {
                self.refresh(ctx);
            }
            return;
        }

        let operations = &self.operator_catalog;
        let previous_operation = self.operator_operation.clone();
        if !operations
            .iter()
            .any(|operation| operation["name"].as_str().is_some_and(|name|
                !name.trim().is_empty() && name == self.operator_operation))
        {
            self.operator_operation = operations
                .iter()
                .filter_map(|operation| operation["name"].as_str())
                .find(|name| !name.trim().is_empty())
                .unwrap_or_default()
                .to_owned();
        }
        if self.operator_operation != previous_operation {
            self.operator_values.clear();
        }
        if ui.available_width() >= 760.0 {
            ui.columns(2, |columns| {
                let ready = self.approved_action_picker(&mut columns[0], 350.0);
                if ready {
                    self.approved_action_fields_ui(&mut columns[1], ctx);
                }
            });
        } else if self.approved_action_picker(ui, 145.0) {
            ui.separator();
            self.approved_action_fields_ui(ui, ctx);
        }
    }

    fn approved_action_picker(&mut self, ui: &mut egui::Ui, height: f32) -> bool {
        let locale = self.locale;
        let filter_key = egui::Id::unique(("operation_filter", self.scope_id, self.view_id));
        let mut filter = ui.data(|data| data.get_temp::<String>(filter_key).unwrap_or_default());
        let find = translations::text(locale, "Find an action");
        let count = self.operator_catalog.iter()
            .filter_map(|entry| entry["name"].as_str())
            .filter(|name| !name.trim().is_empty())
            .count();
        let label = ui.horizontal_wrapped(|ui| {
            let label = ui.strong(find);
            theme::badge(ui, &count.to_string(), theme::accent(ui))
                .on_hover_text(translations::text(locale, "Approved actions"));
            label
        }).inner;
        let search = ui.add(
            egui::TextEdit::singleline(&mut filter)
                .id(filter_key.with("input"))
                .desired_width(f32::INFINITY),
        ).labelled_by(label.id);
        let query = filter.trim().to_lowercase();
        let names = self.operator_catalog.iter()
            .filter_map(|entry| entry["name"].as_str())
            .filter(|name| !name.trim().is_empty())
            .filter(|name| name.to_lowercase().contains(&query)
                || translations::dynamic_text(locale, name).to_lowercase().contains(&query))
            .collect::<Vec<_>>();
        let mut selected = None;
        if count == 0 {
            ui.small(translations::text(locale, "No approved operations are available."));
        } else if names.is_empty() {
            ui.small(translations::text(locale, "No actions match this filter."));
        } else {
            let mut list = egui::ScrollArea::vertical()
                .id_salt(("approved_action_list", self.scope_id))
                .max_height(height)
                .auto_shrink([false, true]);
            if search.changed() {
                list = list.vertical_scroll_offset(0.0);
            }
            list.show(ui, |ui| {
                ui.spacing_mut().item_spacing.y = 3.0;
                for &name in &names {
                    let display = translations::dynamic_text(locale, name);
                    let button = egui::Button::new(display).selected(self.operator_operation == name)
                        .min_size(egui::vec2(ui.available_width(), 31.0))
                        .wrap_mode(egui::TextWrapMode::Wrap);
                    if ui.add(button).on_hover_text(name).clicked() {
                        selected = Some(name.to_owned());
                    }
                }
            });
        }
        if let Some(name) = selected {
            if self.operator_operation != name {
                self.operator_operation = name;
                self.operator_values.clear();
            }
        }
        // Filter changes never select or run an action. Hide unrelated drafts without losing them.
        let ready = names.contains(&self.operator_operation.as_str());
        ui.data_mut(|data| data.insert_temp(filter_key, filter));
        ready
    }

    fn approved_action_fields_ui(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let operations = &self.operator_catalog;
        let label = translations::dynamic_text(self.locale, &self.operator_operation);
        theme::section_heading(ui, label, translations::text(self.locale,
            "Run named local operator actions from the fixed catalog. No shell or executable input."));
        let Some(operation) = operations
            .iter()
            .find(|operation| operation["name"].as_str() == Some(&self.operator_operation))
        else {
            ui.label(translations::text(
                self.locale,
                "No approved operations are available.",
            ));
            return;
        };
        let required_root = operation["requires_root"].as_bool().unwrap_or(false);
        if required_root && !self.repo.trim().is_empty() {
            ui.add(egui::Label::new(format!("{}: {}", translations::text(self.locale, "Project"), self.repo)).wrap());
        }
        if required_root && self.repo.trim().is_empty() {
            ui.label(translations::text(
                self.locale,
                "Select the repository root in the toolbar first.",
            ));
        }

        let fields = operation["fields"].as_array().cloned().unwrap_or_default();
        for field in &fields {
            let Some(name) = field["name"].as_str() else {
                continue;
            };
            let label = translations::dynamic_text(
                self.locale,
                field["label"].as_str().unwrap_or(name),
            );
            let required = field["required"].as_bool().unwrap_or(false);
            let label = if required {
                format!("{label} *")
            } else {
                label.to_owned()
            };
            match field["kind"].as_str().unwrap_or("text") {
                "bool" => {
                    let mut value = self
                        .operator_values
                        .get(name)
                        .and_then(Value::as_bool)
                        .unwrap_or(false);
                    ui.checkbox(&mut value, label);
                    self.operator_values
                        .insert(name.to_owned(), Value::Bool(value));
                }
                "choice" => {
                    let choices = field["choices"].as_array().cloned().unwrap_or_default();
                    let mut value = self
                        .operator_values
                        .get(name)
                        .and_then(Value::as_str)
                        .unwrap_or_else(|| choices.first().and_then(Value::as_str).unwrap_or(""))
                        .to_owned();
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(label);
                        egui::ComboBox::from_id_salt(("approved_operator_field", name))
                            .selected_text(translations::dynamic_text(self.locale, &value))
                            .show_ui(ui, |ui| {
                                for choice in &choices {
                                    if let Some(choice) = choice.as_str() {
                                        ui.selectable_value(
                                            &mut value,
                                            choice.to_owned(),
                                            translations::dynamic_text(self.locale, choice),
                                        );
                                    }
                                }
                            })
                            .response
                            .labelled_by(label.id);
                    });
                    self.operator_values
                        .insert(name.to_owned(), Value::String(value));
                }
                "lines" => {
                    let mut value = self
                        .operator_values
                        .get(name)
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_owned();
                    let label = ui.label(label);
                    ui.add(
                        egui::TextEdit::multiline(&mut value)
                            .id_salt(("approved_operator_field", name))
                            .desired_rows(4)
                            .desired_width(f32::INFINITY),
                    )
                    .labelled_by(label.id);
                    self.operator_values
                        .insert(name.to_owned(), Value::String(value));
                }
                "file" | "directory" => {
                    let kind = field["kind"].as_str().unwrap_or_default();
                    let mut value = self
                        .operator_values
                        .get(name)
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_owned();
                    ui.vertical(|ui| {
                        let label = ui.label(label);
                        ui.horizontal_wrapped(|ui| {
                            ui.add(
                                egui::TextEdit::singleline(&mut value)
                                    .id_salt(("approved_operator_field", name))
                                    .desired_width(ui.available_width().min(240.0)),
                            )
                            .labelled_by(label.id);
                            if let Some(button_label) = path_picker_label(kind, self.locale) {
                                if ui.button(button_label).clicked() {
                                    let selected = if kind == "file" {
                                        rfd::FileDialog::new().pick_file()
                                    } else {
                                        rfd::FileDialog::new().pick_folder()
                                    };
                                    if let Some(path) = selected {
                                        value = path.to_string_lossy().into_owned();
                                    }
                                }
                            }
                        });
                    });
                    self.operator_values
                        .insert(name.to_owned(), Value::String(value));
                }
                _ => {
                    let mut value = self
                        .operator_values
                        .get(name)
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_owned();
                    let label = ui.label(label);
                    ui.add(
                        egui::TextEdit::singleline(&mut value)
                            .id_salt(("approved_operator_field", name))
                            .desired_width(f32::INFINITY),
                    )
                    .labelled_by(label.id);
                    self.operator_values
                        .insert(name.to_owned(), Value::String(value));
                }
            }
        }
        let fields = approved_operation_fields(operation, &self.operator_values);
        let required_fields_complete =
            approved_operation_fields_complete(operation, &self.operator_values);
        if !required_fields_complete {
            ui.label(translations::text(
                self.locale,
                "Fill in the required fields before running this operation.",
            ));
        }
        let enabled = required_fields_complete
            && !self.operation_conflicts("mutation")
            && (!required_root || !self.repo.trim().is_empty());
        ui.add_space(5.0);
        if ui.add_enabled_ui(enabled, |ui| {
            theme::primary_button(ui, translations::text(self.locale, "Run approved action"))
        }).inner.clicked()
        {
            let name = self.operator_operation.clone();
            self.run_operator_operation(ctx, &name, fields);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{
        approved_operation_fields, approved_operation_fields_complete, catalog_has_operation,
        command_active_rows, command_blocked_reasons, command_cells, command_column_widths,
        command_metrics, command_recent_rows, command_rows, command_timeout_usage,
        path_picker_label, translations, view_destination, CommandRow,
        Desktop, COMMAND_DETAILS_WIDTH,
    };
    use eframe::egui;
    use serde_json::json;
    use std::collections::BTreeMap;

    #[test]
    fn wide_command_status_column_starts_at_same_x_for_long_and_short_names() {
        let make_row = |name: &str, outcome, exit_code| CommandRow {
            name: Some(name.into()),
            class: "validation".into(),
            outcome,
            duration: "2.5 s".into(),
            duration_ms: Some(2483),
            age: "1 d ago".into(),
            age_ms: Some(86_400_000),
            cwd: "C:/repo".into(),
            timeout: "45 s".into(),
            timeout_seconds: Some(45.0),
            execution_id: None,
            exit_code: Some(exit_code),
            output_truncated: Some(false),
        };
        let long = make_row(
            "windows_terminal_command_runner_with_a_deliberately_long_basename_preview",
            "failed",
            2,
        );
        let short = make_row("git.exe", "succeeded", 0);
        let columns = command_column_widths(1120.0, 8.0, COMMAND_DETAILS_WIDTH);
        let context = egui::Context::default();
        super::super::theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 300.0),
                )),
                ..Default::default()
            },
            |ui| {
                ui.horizontal(|ui| command_cells(ui, Some(&long), crate::settings::Locale::English, columns));
                ui.horizontal(|ui| command_cells(ui, Some(&short), crate::settings::Locale::English, columns));
            },
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let status_x = |label| {
            update.nodes.iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .map(|bounds| bounds.x0)
                .unwrap_or_else(|| panic!("missing status label {label}"))
        };
        assert_eq!(status_x("failed · 2"), status_x("succeeded · 0"));
    }

    fn approved_actions_text(app: &mut Desktop, ctx: &egui::Context) -> String {
        crate::run_ui_frame(
            ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 500.0),
                )),
                ..Default::default()
            },
            |ui| app.approved_actions(ui, ctx),
        )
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
    fn populated_approved_action_fields_have_linked_labels() {
        for width in [400.0, 900.0] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            let (page, view) = view_destination("Approved actions").unwrap();
            app.navigate(page, view);
            app.operator_catalog = vec![json!({"name":"Review record", "fields":[
                {"name":"note", "label":"Note", "kind":"text", "required":true},
                {"name":"details", "label":"Details", "kind":"lines"},
                {"name":"source", "label":"Source file", "kind":"file"},
                {"name":"destination", "label":"Destination folder", "kind":"directory"},
                {"name":"format", "label":"Format", "kind":"choice", "choices":["plain", "json"]},
                {"name":"include", "label":"Include notes", "kind":"bool"}
            ]})];
            let ctx = egui::Context::default();
            super::super::theme::install(&ctx);
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 900.0),
                    )),
                    ..Default::default()
                },
                |ui| app.approved_actions(ui, &ctx),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            for expected in [
                "Note *",
                "Details",
                "Source file",
                "Destination folder",
                "Format",
            ] {
                let linked = update.nodes.iter().find(|(_, field)| {
                    matches!(
                        field.role(),
                        egui::accesskit::Role::TextInput
                            | egui::accesskit::Role::MultilineTextInput
                            | egui::accesskit::Role::ComboBox
                    ) && field.labelled_by().iter().any(|label_id| {
                        update.nodes.iter().any(|(id, node)| {
                            *id == *label_id
                                && (node.label() == Some(expected)
                                    || node.value() == Some(expected))
                        })
                    })
                });
                let (_, field) = linked.unwrap_or_else(|| {
                    panic!(
                        "No editable field linked to {expected} at {width}px: {:?}",
                        update
                            .nodes
                            .iter()
                            .map(|(_, node)| (
                                node.role(),
                                node.label(),
                                node.value(),
                                node.labelled_by()
                            ))
                            .collect::<Vec<_>>()
                    )
                });
                let bounds = field.bounds().expect("field bounds");
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= width as f64,
                    "Field {expected} overflows {width}px: {bounds:?}"
                );
            }
            assert!(
                app.operations.is_empty(),
                "Rendering the fixture launched an operation"
            );
        }
    }

    #[test]
    fn approved_actions_refresh_requests_the_typed_catalog_instead_of_an_unknown_view() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = "/nonexistent-approved-actions-fixture".into();
        app.install.python = "/nonexistent-approved-actions-python".into();
        (app.page, app.view) = view_destination("Approved actions").unwrap();
        let ctx = egui::Context::default();
        app.refresh(&ctx);
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Operator catalog");
        assert!(app.operations[0].key.starts_with("operator_catalog:"));
        assert!(!app.operations[0].mutating);
        assert!(app.pending.is_none());
    }

    #[test]
    fn commands_history_opens_approved_actions_and_shows_catalog_loading() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.install.root = "/nonexistent-command-history-fixture".into();
        (app.page, app.view) = view_destination("Commands").unwrap();
        app.snapshot_view = "Commands".into();
        app.snapshot = Some(json!({"runtime_stats":{"commands":{"active":[],"recent":[]}}}));
        let ctx = egui::Context::default();
        super::super::theme::install(&ctx);
        ctx.enable_accesskit();

        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.commands(ui, &ctx),
            )
        };
        let initial = frame(&mut app, vec![]);
        let tree = initial
            .platform_output
            .accesskit_update
            .expect("accessible command history");
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Approved actions")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Approved actions is a direct command-history action");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                vec![egui::Event::PointerButton {
                    pos: position,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
        }

        assert_eq!(app.current(), "Approved actions");
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Operator catalog");
        assert!(app.operations[0].key.starts_with("operator_catalog:"));
        assert!(!app.operations[0].mutating);
        let loading = approved_actions_text(&mut app, &ctx);
        assert!(loading.contains("Loading approved actions…"));
        assert!(!loading.contains("Load approved actions"));
    }

    #[test]
    fn approved_actions_distinguish_unloaded_from_loaded_empty_catalog() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Approved actions").unwrap();
        app.navigate(page, view);
        let ctx = egui::Context::default();
        super::super::theme::install(&ctx);

        let unloaded = approved_actions_text(&mut app, &ctx);
        assert!(unloaded.contains("Load approved actions"));
        assert!(!unloaded.contains("No approved operations are currently available."));

        app.snapshot_view = "Operator catalog".into();
        app.snapshot = Some(json!({"success": true, "operations": []}));
        let loaded_empty = approved_actions_text(&mut app, &ctx);
        assert!(loaded_empty.contains("No approved operations are currently available."));
        assert!(loaded_empty.contains("Reload approved actions"));

        app.snapshot = Some(json!({"success": false, "error": "catalog denied"}));
        let unavailable = approved_actions_text(&mut app, &ctx);
        assert!(unavailable.contains("Approved actions could not be loaded."));
        assert!(unavailable.contains("Retry loading approved actions"));
    }

    #[test]
    fn timeout_usage_uses_active_age_and_completed_duration_only() {
        let snapshot = json!({"commands":{
            "active":[{"age_ms":250,"timeout_seconds":0.5},{"age_ms":10,"timeout_ms":0}],
            "recent":[{"age_ms":99000,"duration_ms":100,"timeout_ms":400},{"age_ms":20,"timeout_ms":100}]
        }});
        let locale = crate::settings::Locale::English;
        let active = command_rows(&snapshot, true, locale).unwrap();
        let recent = command_rows(&snapshot, false, locale).unwrap();
        assert_eq!(command_timeout_usage(&active.rows[0]), Some(0.5));
        assert_eq!(command_timeout_usage(&active.rows[1]), None);
        assert_eq!(command_timeout_usage(&recent.rows[0]), Some(0.25));
        assert_eq!(command_timeout_usage(&recent.rows[1]), None);
    }

    #[test]
    fn command_metrics_preserve_unknown_and_report_real_zeroes() {
        assert!(command_metrics(&json!({})).is_empty());
        assert_eq!(
            command_metrics(&json!({"commands": {"executed": 0, "blocked": 3, "active_count": 2}})),
            vec![
                ("Executed", "0".to_owned()),
                ("Blocked", "3".to_owned()),
                ("Running", "2".to_owned())
            ]
        );
    }

    #[test]
    fn command_snapshot_exposes_bounded_active_metadata_and_block_reasons() {
        let snapshot = json!({"commands": {
            "active": [{"class": "write", "execution_id": "1234567890abcdef", "age_ms": 1200, "command": "secret --token value"}],
            "blocked_by_reason": {"policy denied": 2, "unsafe path": 1}
        }});
        assert_eq!(
            command_active_rows(&snapshot, crate::settings::Locale::English),
            Some(vec!["write · running · 1200 ms".to_owned()])
        );
        assert_eq!(
            command_blocked_reasons(&snapshot),
            Some(vec![
                "policy denied: 2".to_owned(),
                "unsafe path: 1".to_owned()
            ])
        );
        assert!(command_active_rows(
            &json!({"commands": {"active": []}}),
            crate::settings::Locale::English
        )
        .unwrap()
        .is_empty());
        assert!(
            command_blocked_reasons(&json!({"commands": {"blocked_by_reason": {}}}))
                .unwrap()
                .is_empty()
        );
    }

    #[test]
    fn active_command_details_show_working_directory_and_redact_command_arguments() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Commands").unwrap();
        app.snapshot_view = "Commands".into();
        app.snapshot = Some(json!({"runtime_stats":{"commands": {"active": [{
            "class": "write", "age_ms": 1200, "timeout_ms": 30000,
            "command": "secret --token value", "args": ["--password", "private-arg-7d"],
            "cwd": "C:/private/worktree"
        }]}}}));
        let ctx = egui::Context::default();
        super::super::theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.commands(ui, &ctx),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let tree = update
            .nodes
            .iter()
            .map(|(_, node)| {
                (
                    format!("{:?}", node.role()),
                    node.label().or_else(|| node.value()),
                )
            })
            .collect::<Vec<_>>();
        assert!(
            !tree.iter().any(|(_, label)| label.is_some_and(|label| label.contains("Execution class:"))),
            "collapsed command details rendered early: {tree:?}"
        );
        let details = update
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some("Details"))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| {
                panic!("running command has no accessible Details toggle: {tree:?}")
            });
        let position = egui::pos2(
            ((details.x0 + details.x1) / 2.0) as f32,
            ((details.y0 + details.y1) / 2.0) as f32,
        );
        let input = |pressed| egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(800.0, 900.0),
            )),
            events: vec![egui::Event::PointerButton {
                pos: position,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            }],
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(true), |ui| app.commands(ui, &ctx));
        let output = crate::run_ui_frame(&ctx, input(false), |ui| app.commands(ui, &ctx));
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for expected in [
            "write",
            "running",
            "Execution class:",
            "Age:",
            "Timeout:",
            "Working directory:",
            "C:/private/worktree",
        ] {
            assert!(
                labels.iter().any(|label| label.contains(expected)),
                "missing safe detail {expected}: {labels:?}"
            );
        }
        for secret in ["secret --token value", "--password", "private-arg-7d"] {
            assert!(
                !labels.iter().any(|label| label.contains(secret)),
                "leaked {secret}"
            );
        }
    }

    #[test]
    fn broker_metadata_preserves_safe_names_fractional_limits_and_output_state() {
        let snapshot = json!({"commands":{"recent":[
            {"name":"git","command":"git status --secret","class":"read","exit_code":0,
             "timeout_seconds":2.5,"output_truncated":true,"outcome":"succeeded"},
            {"name":"C:/private/tool.exe","outcome":"timed_out","command":"secret --password"},
            {"name":"unknown","class":"validation","output_truncated":false}
        ]}});
        let data = command_recent_rows(&snapshot, crate::settings::Locale::English).unwrap();
        assert_eq!(data.rows[0].name.as_deref(), Some("git"));
        assert_eq!(data.rows[0].timeout, "2.5 s");
        assert_eq!(data.rows[0].output_truncated, Some(true));
        assert_eq!(data.rows[1].outcome, "timed out");
        assert!(data.rows[1].name.is_none() && data.rows[1].output_truncated.is_none());
        assert!(data.rows[2].name.is_none());
        assert_eq!(data.rows[2].output_truncated, Some(false));
    }

    #[test]
    fn history_keeps_exit_codes_independent_from_outcomes_and_timeout_units() {
        let snapshot = json!({"commands":{"recent":[
            {"execution_id":"first","outcome":"failed","exit_code":0,"timeout_ms":1500},
            {"execution_id":"second","outcome":"succeeded","exit_code":7,"timeout_seconds":2},
            {"execution_id":"third","outcome":"succeeded"},
            {"outcome":"outcome_unknown","exit_code":"0"}
        ]}});
        let data = command_recent_rows(&snapshot, crate::settings::Locale::English).unwrap();
        assert_eq!(data.rows[0].exit_code, Some(0));
        assert_eq!(data.rows[0].outcome, "failed");
        assert_eq!(data.rows[0].timeout, "1.5 s");
        assert_eq!(data.rows[1].timeout, "2 s");
        assert_eq!(data.rows[1].exit_code, Some(7));
        assert_eq!(data.rows[2].exit_code, None);
        assert_eq!(data.rows[2].execution_id.as_deref(), Some("third"));
        assert_eq!(data.rows[3].outcome, "unknown");
        assert_eq!(data.rows[3].exit_code, None);
    }

    #[test]
    fn filtering_actions_never_changes_selection_or_exposes_an_unrelated_run_button() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.operator_catalog = vec![json!({"name":"Inspect"}), json!({"name":"Publish"})];
        app.operator_operation = "Inspect".into();
        app.operator_values.insert("path".into(), json!("preserve"));
        let ctx = egui::Context::default();
        super::super::theme::install(&ctx);
        let filter_key = egui::Id::unique(("operation_filter", app.scope_id, app.view_id));
        ctx.data_mut(|data| data.insert_temp(filter_key, "publish".to_owned()));
        let body = approved_actions_text(&mut app, &ctx);
        assert!(body.contains("Publish"));
        assert!(!body.contains("Run approved action"));
        assert_eq!(app.operator_operation, "Inspect");
        assert_eq!(app.operator_values["path"], "preserve");
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn switching_approved_operation_after_catalog_update_clears_previous_fields() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.operator_operation = "Removed".into();
        app.operator_values.insert("path".into(), json!("old"));
        app.operator_catalog = vec![json!({"name":"New","fields":[]})];
        let ctx = egui::Context::default();
        super::super::theme::install(&ctx);
        approved_actions_text(&mut app, &ctx);
        assert_eq!(app.operator_operation, "New");
        assert!(app.operator_values.is_empty());
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn command_snapshot_displays_recent_execution_directory_and_summary() {
        let snapshot = json!({"commands": {"recent": [{
            "class": "validation", "outcome": "succeeded", "execution_id": "1234567890abcdef",
            "duration_ms": 83, "age_ms": 2300, "cwd": "C:/repo", "command": "secret --token value"
        }]}});
        let rows = command_recent_rows(&snapshot, crate::settings::Locale::English).unwrap();
        assert_eq!(rows.returned_count, 1);
        assert_eq!(rows.rows.len(), 1);
        assert_eq!(rows.rows[0].class, "validation");
        assert_eq!(rows.rows[0].outcome, "succeeded");
        assert_eq!(rows.rows[0].duration, "83 ms");
        assert_eq!(rows.rows[0].age, "2 s ago");
        assert_eq!(rows.rows[0].age_ms, Some(2300));
        assert_eq!(rows.rows[0].duration_ms, Some(83));
        assert_eq!(rows.rows[0].cwd, "C:/repo");
    }

    #[test]
    fn command_page_discloses_active_and_recent_result_limits() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let active = (0..30)
                .map(|index| {
                    json!({
                        "class":format!("active-{index}"),
                        "age_ms":index,
                        "timeout_seconds":30,
                        "cwd":"C:/repo"
                    })
                })
                .collect::<Vec<_>>();
            let recent = (0..30)
                .map(|index| {
                    json!({
                        "class":format!("recent-{index}"),
                        "outcome":"succeeded",
                        "duration_ms":index,
                        "age_ms":index,
                        "cwd":"C:/repo"
                    })
                })
                .collect::<Vec<_>>();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            (app.page, app.view) = view_destination("Commands").unwrap();
            app.snapshot_view = "Commands".into();
            app.snapshot = Some(json!({"runtime_stats":{"commands": {
                "executed":30,
                "blocked":0,
                "active_count":30,
                "active":active,
                "recent":recent
            }}}));
            let context = egui::Context::default();
            super::super::theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 1200.0),
                    )),
                    ..Default::default()
                },
                |ui| app.commands(ui, &context),
            );
            let labels = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>();
            for (template, shown, count) in [
                (
                    "Showing first {shown} of {count} active commands reported.",
                    "24",
                    "30",
                ),
                (
                    "Showing first {shown} of {count} returned command results.",
                    "24",
                    "30",
                ),
            ] {
                let expected = super::translations::text(locale, template)
                    .replace("{shown}", shown)
                    .replace("{count}", count);
                assert!(labels.contains(&expected), "missing {expected}: {labels:?}");
            }
            assert!(labels.iter().any(|label| label == "active-0"));
            assert!(labels.iter().any(|label| label == "recent-0"));
            assert!(!labels.iter().any(|label| label == "active-29"));
            assert!(!labels.iter().any(|label| label == "recent-29"));
        }
    }

    #[test]
    fn approved_action_fields_follow_only_the_selected_catalog_entry() {
        let operation = json!({"fields": [{"name": "client"}, {"name": "model"}]});
        let values = BTreeMap::from([
            ("client".to_owned(), json!("codex")),
            ("command".to_owned(), json!("arbitrary shell")),
        ]);
        assert_eq!(
            approved_operation_fields(&operation, &values),
            json!({"client": "codex"})
        );
    }

    #[test]
    fn approved_actions_and_fields_are_searchable_in_czech_without_changing_dispatch_ids() {
        let locale = crate::settings::Locale::Czech;
        let id = "Optimize offline databases";
        assert_eq!(translations::dynamic_text(locale, id), "Optimalizovat databáze při vypnutém Hubu");
        assert!(translations::dynamic_text(locale, id).to_lowercase().contains("databáze"));
        assert!(translations::dynamic_text(locale, "Knowledge catalog").to_lowercase().contains("znalostí"));
        assert_eq!(translations::dynamic_text(locale, "Record ID"), "ID záznamu");
        assert_eq!(translations::dynamic_text(locale, "read_only"), "Pouze pro čtení");
        assert_eq!(translations::dynamic_text(locale, "opencode"), "opencode");
        assert_eq!(translations::dynamic_text(locale, "Future operation"), "Future operation");
        assert_eq!(translations::dynamic_text(crate::settings::Locale::English, id), id);
        let operation = json!({"fields": [{"name": "knowledge-mode"}]});
        let values = BTreeMap::from([("knowledge-mode".to_owned(), json!("read_only"))]);
        assert_eq!(approved_operation_fields(&operation, &values), json!({"knowledge-mode": "read_only"}));
        assert!(catalog_has_operation(&[json!({"name": id})], id));
    }

    #[test]
    fn approved_action_requires_catalog_required_fields_but_respects_allow_empty() {
        let operation = json!({"fields": [
            {"name": "task-id", "required": true},
            {"name": "expected-revision", "required": true, "allow_empty": true},
            {"name": "optional", "required": false}
        ]});
        let mut values = BTreeMap::from([
            ("task-id".to_owned(), json!("task-1")),
            ("expected-revision".to_owned(), json!("")),
        ]);
        assert!(approved_operation_fields_complete(&operation, &values));
        values.insert("task-id".to_owned(), json!("   "));
        assert!(!approved_operation_fields_complete(&operation, &values));
        values.remove("task-id");
        assert!(!approved_operation_fields_complete(&operation, &values));
    }

    #[test]
    fn approved_action_validates_integer_fields_with_catalog_bounds() {
        let operation = json!({"name": "Knowledge query", "fields": [
            {"name": "limit", "kind": "integer", "required": false, "min": 1, "max": 1000}
        ]});
        let mut values = BTreeMap::from([("limit".to_owned(), json!("1"))]);
        assert!(approved_operation_fields_complete(&operation, &values));
        values.insert("limit".to_owned(), json!("1000"));
        assert!(approved_operation_fields_complete(&operation, &values));
        values.insert("limit".to_owned(), json!("abc"));
        assert!(!approved_operation_fields_complete(&operation, &values));
        values.insert("limit".to_owned(), json!("1001"));
        assert!(!approved_operation_fields_complete(&operation, &values));

        let handoff = json!({"name": "Handoff preflight", "fields": [
            {"name": "limit", "kind": "integer", "required": true, "min": 1, "max": 64}
        ]});
        values.insert("limit".to_owned(), json!("64"));
        assert!(approved_operation_fields_complete(&handoff, &values));
        values.insert("limit".to_owned(), json!("65"));
        assert!(!approved_operation_fields_complete(&handoff, &values));
    }

    #[test]
    fn supervisor_status_shortcut_requires_the_fixed_catalog_entry() {
        assert!(catalog_has_operation(
            &[json!({"name": "Supervisor status"})],
            "Supervisor status"
        ));
        assert!(!catalog_has_operation(
            &[json!({"name": "Run command"})],
            "Supervisor status"
        ));
    }

    #[test]
    fn approved_file_and_directory_fields_use_native_picker_actions() {
        assert_eq!(
            path_picker_label("file", crate::settings::Locale::English),
            Some("Choose file…")
        );
        assert_eq!(
            path_picker_label("directory", crate::settings::Locale::English),
            Some("Choose folder…")
        );
        assert_eq!(
            path_picker_label("text", crate::settings::Locale::English),
            None
        );
    }
}
