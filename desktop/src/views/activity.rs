use super::super::*;
use std::collections::BTreeSet;

#[path = "i18n/activity.rs"]
mod translations;

fn event_severity_label(locale: crate::settings::Locale, severity: &str) -> &str {
    match severity {
        "failure" => translations::text(locale, "Failures"),
        "warning" => translations::text(locale, "Warnings"),
        "success" => translations::text(locale, "Successful"),
        "info" => translations::text(locale, "Informational / result unreported"),
        _ => match locale {
            crate::settings::Locale::English => "Unknown",
            crate::settings::Locale::Czech => "Neznámé",
        },
    }
}

fn recent_event_title(locale: crate::settings::Locale, event: &Value) -> &'static str {
    let kind = event["kind"].as_str().unwrap_or_default();
    let event_type = event["event_type"].as_str().unwrap_or_default();
    let key = match kind {
        "session.initialized" => "Session started",
        "tool.completed" => "Tool completed",
        "tool.failed" => "Tool failed",
        "thread.started" => "Conversation started",
        "thread.status.changed" => "Conversation updated",
        "thread.token_usage.updated" => "Usage updated",
        kind if kind.starts_with("step_update.") => "Work updated",
        _ => match event_type {
            "http" => "Request completed",
            "request_start" => "Request started",
            "inference" => "Model response",
            "tool_accounting" => "Tool usage",
            "system" => match event["action"].as_str() {
                Some("admin.authorization") => "Authorization check",
                Some("admin.action.result") => "Admin action result",
                _ => "Hub activity",
            },
            "error" => "Something went wrong",
            "stage" => "Processing step",
            "coordination" => "Coordination activity",
            _ => "Other activity",
        },
    };
    translations::text(locale, key)
}

fn reported_outcome(event: &Value) -> Option<bool> {
    let status_failed = event["status_code"]
        .as_i64()
        .is_some_and(|status| status >= 400);
    let success = event["success"]
        .as_bool()
        .or_else(|| event["success"].as_i64().map(|value| value != 0));
    if status_failed { Some(false) } else { success }
}

fn reported_activity_duration(event: &Value) -> Option<f64> {
    if event["duration_measured"] == false {
        return None;
    }
    event["duration_ms"].as_f64().filter(|duration| duration.is_finite() && *duration >= 0.0)
}

fn recent_event_result(locale: crate::settings::Locale, event: &Value) -> &'static str {
    match reported_outcome(event) {
        Some(false) => translations::text(locale, "Failed"),
        Some(true) => translations::text(locale, "Successful"),
        None => translations::text(locale, "Result not reported"),
    }
}

fn event_color(ui: &egui::Ui, outcome: Option<bool>) -> egui::Color32 {
    match outcome {
        Some(false) => ui.visuals().error_fg_color,
        Some(true) => theme::status_color(ui, Some(true)),
        None => theme::muted(ui),
    }
}

fn activity_timestamp(event: &Value) -> Option<f64> {
    if let Some(timestamp) = event["created_at"].as_f64() {
        return timestamp.is_finite().then_some(timestamp);
    }
    let value = event["created_at"].as_str()?;
    // Agent telemetry emits UTC ISO seconds (YYYY-MM-DDTHH:MM:SSZ).
    if value.len() != 20
        || value.get(4..5)? != "-"
        || value.get(7..8)? != "-"
        || value.get(10..11)? != "T"
        || value.get(13..14)? != ":"
        || value.get(16..17)? != ":"
        || value.get(19..20)? != "Z"
    {
        return None;
    }
    let numeric_fields = [
        value.get(..4)?,
        value.get(5..7)?,
        value.get(8..10)?,
        value.get(11..13)?,
        value.get(14..16)?,
        value.get(17..19)?,
    ];
    if numeric_fields
        .iter()
        .any(|field| !field.bytes().all(|byte| byte.is_ascii_digit()))
    {
        return None;
    }
    let year = numeric_fields[0].parse::<i64>().ok()?;
    let month = numeric_fields[1].parse::<i64>().ok()?;
    let day = numeric_fields[2].parse::<i64>().ok()?;
    let hour = numeric_fields[3].parse::<i64>().ok()?;
    let minute = numeric_fields[4].parse::<i64>().ok()?;
    let second = numeric_fields[5].parse::<i64>().ok()?;
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let max_day = match month {
        2 if leap => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        _ => return None,
    };
    if year < 1 || !(1..=max_day).contains(&day) || hour > 23 || minute > 59 || second > 60 {
        return None;
    }
    // Gregorian civil date to days since Unix epoch.
    let adjusted_year = year - i64::from(month <= 2);
    let era = adjusted_year.div_euclid(400);
    let year_of_era = adjusted_year - era * 400;
    let shifted_month = month + if month > 2 { -3 } else { 9 };
    let day_of_year = (153 * shifted_month + 2) / 5 + day - 1;
    let day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
    let days = era * 146_097 + day_of_era - 719_468;
    Some((days * 86_400 + hour * 3_600 + minute * 60 + second) as f64)
}

fn recent_activity_time_label(
    locale: crate::settings::Locale,
    event: &Value,
    now_epoch_seconds: Option<f64>,
) -> String {
    let raw = &event["created_at"];
    // Keep the shared numeric path. For the UTC ISO strings already accepted
    // by activity sorting and time filters, format that same parsed timestamp.
    records::localized_relative_time(locale, "created_at", raw, now_epoch_seconds)
        .or_else(|| {
            raw.as_str()?;
            let timestamp = activity_timestamp(event)?;
            records::localized_relative_time(
                locale, "created_at", &json!(timestamp), now_epoch_seconds,
            )
        })
        .unwrap_or_else(|| translations::text(locale, "Not available").to_owned())
}

fn recent_event_order(event: &Value) -> f64 {
    activity_timestamp(event)
        .or_else(|| event["seq"].as_f64())
        .or_else(|| event["id"].as_f64())
        .unwrap_or(f64::NEG_INFINITY)
}

fn recent_event_in_period(event: &Value, period: &str, now_epoch_seconds: f64) -> bool {
    let Some(window_seconds) = (match period {
        "hour" => Some(3_600.0),
        "day" => Some(86_400.0),
        _ => None,
    }) else {
        return true;
    };
    activity_timestamp(event)
        .is_some_and(|created_at| {
            created_at >= now_epoch_seconds - window_seconds && created_at <= now_epoch_seconds
        })
}

fn linked_trace_button(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    request_id: &str,
    can_navigate: bool,
) -> egui::Response {
    let accessible_label = translations::text(locale, "Search trace events for request {}")
        .replace("{}", request_id);
    let response = ui
        .add_enabled(
            can_navigate,
            egui::Button::new(translations::text(locale, "Trace")),
        )
        .on_hover_text(request_id);
    response.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::Button,
            can_navigate,
            accessible_label.as_str(),
        )
    });
    response
}

fn activity_has_exact_trace(event: &Value) -> bool {
    event["request_id_exact"] == true && records::recovery_request_id(event).is_some()
}

fn activity_action(locale: crate::settings::Locale, event: &Value) -> Option<&str> {
    let action = event["action"].as_str().filter(|action| !action.is_empty())?;
    let translated = match action {
        "admin.authorization" => Some(translations::text(locale, "Authorization check")),
        "admin.action.result" => Some(translations::text(locale, "Admin action result")),
        _ => None,
    };
    if translated.is_some_and(|label| label == recent_event_title(locale, event)) {
        return None;
    }
    translated.or_else(|| super::known_request_action_label(locale, action))
        .or_else(|| (!action.starts_with("local_ai_")).then_some(action))
}

fn recent_event_model(event: &Value) -> Option<&str> {
    (event["event_type"].as_str() == Some("inference"))
        .then(|| event["model"].as_str())
        .flatten()
        .filter(|model| !model.trim().is_empty())
}

fn activity_event_key(app: &Desktop, event: &Value, index: usize) -> egui::Id {
    let seq = event["seq"].as_i64();
    match seq {
        Some(seq) => egui::Id::unique((
            "activity_event",
            app.scope_id,
            seq,
            activity_timestamp(event).map(f64::to_bits),
        )),
        None => egui::Id::unique((
            "activity_event",
            app.scope_id,
            index,
            event["created_at"].as_f64().map(f64::to_bits),
            event.to_string(),
        )),
    }
}

fn event_link(
    ui: &mut egui::Ui,
    app: &Desktop,
    event: &Value,
    index: usize,
    restore: Option<egui::Id>,
) -> bool {
    let key = activity_event_key(app, event, index);
    let response = ui
        .push_id(key, |ui| ui.link(recent_event_title(app.locale, event)))
        .inner
        .on_hover_text(event["seq"].as_i64().map_or_else(
            || translations::text(app.locale, "Open event record" ).to_owned(),
            |seq| translations::text(app.locale, "Open event sequence {}").replace("{}", &seq.to_string()),
        ));
    if restore == Some(key) {
        response.request_focus();
    }
    if response.clicked() {
        let slot = egui::Id::unique(("activity_return", app.scope_id));
        ui.data_mut(|data| data.insert_temp(slot, key));
    }
    response.clicked()
}

fn activity_table_cell<R>(
    ui: &mut egui::Ui,
    rect: egui::Rect,
    id: egui::Id,
    contents: impl FnOnce(&mut egui::Ui) -> R,
) -> R {
    let clip_rect = ui.clip_rect().intersect(rect);
    let mut cell = ui.new_child(
        egui::UiBuilder::new()
            .id_salt(id)
            .max_rect(rect)
            .layout(egui::Layout::left_to_right(egui::Align::Center)),
    );
    cell.set_clip_rect(clip_rect);
    contents(&mut cell)
}

fn disclosure_button(ui: &mut egui::Ui, id: egui::Id, label: &str) -> bool {
    let open = ui.data_mut(|data| data.get_temp::<bool>(id).unwrap_or(false));
    let response = ui.selectable_label(open, label);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, label));
    if response.clicked() {
        ui.data_mut(|data| data.insert_temp(id, !open));
        !open
    } else {
        open
    }
}

fn render_recent_activity(
    ui: &mut egui::Ui,
    app: &Desktop,
    snapshot: &Value,
    can_navigate: bool,
) -> (Option<String>, Option<i64>, Option<Value>) {
    let older_pending = app.pending.as_ref().is_some_and(|pending| {
        pending.label == "Activity" && pending.payload["args"]["before"].is_number()
    });
    if app.pending.as_ref().is_some_and(|pending| pending.label == "Activity") {
        if older_pending {
            ui.small(translations::text(app.locale, "Loading older events…"));
        } else {
            ui.small(translations::text(app.locale, "Updating recent activity…"));
        }
    }

    if snapshot["success"] == false {
        ui.colored_label(
            ui.visuals().error_fg_color,
            translations::text(app.locale, "Recent activity could not be loaded."),
        );
        return (None, None, None);
    }
    let Some(events) = snapshot["events"].as_array() else {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(app.locale, "Recent activity data is incomplete."),
        );
        return (None, None, None);
    };
    if events.is_empty() {
        ui.label(translations::text(app.locale, "No recent activity yet."));
        return (None, None, None);
    }

    let now_epoch_seconds = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs_f64());
    let filtered_by_event: Vec<_> = events
        .iter()
        .filter(|event| {
            records::event_matches_filters(
                event,
                &app.event_kind_filter,
                &app.event_severity_filter,
                &app.event_source_filter,
            )
        })
        .collect();
    let unknown_timestamps = if app.recent_activity_period == "all" {
        0
    } else {
        filtered_by_event
            .iter()
            .filter(|event| activity_timestamp(event).is_none())
            .count()
    };
    let mut ordered: Vec<_> = filtered_by_event
        .into_iter()
        .filter(|event| {
            app.recent_activity_period == "all"
                || now_epoch_seconds.is_some_and(|now| {
                    recent_event_in_period(event, &app.recent_activity_period, now)
                })
        })
        .collect();
    ordered.sort_by(|left, right| recent_event_order(right).total_cmp(&recent_event_order(left)));
    let matching_event_count = ordered.len();
    let count_label = translations::text(app.locale, "Showing {shown} of {total}")
        .replace("{shown}", &matching_event_count.to_string())
        .replace("{total}", &events.len().to_string());
    if unknown_timestamps > 0 {
        ui.small(
            translations::text(app.locale, "Excluded by time filter without a timestamp · {unknown}")
                .replace("{unknown}", &unknown_timestamps.to_string()),
        );
    }
    let mut load_older_before = None;
    let oldest_loaded_sequence = app
        .activity_events
        .iter()
        .filter_map(|event| event["seq"].as_i64())
        .min();
    let mut outcomes = [
        (translations::text(app.locale, "Failed"), 0_u64, event_color(ui, Some(false))),
        (translations::text(app.locale, "Successful"), 0, event_color(ui, Some(true))),
        (translations::text(app.locale, "Result not reported"), 0, event_color(ui, None)),
    ];
    let mut longest_ms = 0.0_f64;
    for event in &ordered {
        let index = match reported_outcome(event) {
            Some(false) => 0,
            Some(true) => 1,
            None => 2,
        };
        outcomes[index].1 += 1;
        if let Some(duration) = reported_activity_duration(event) {
            longest_ms = longest_ms.max(duration);
        }
    }
    ui.horizontal_wrapped(|ui| {
        ui.small(count_label.as_str());
        if ordered.len() > 1 {
            for (label, count, color) in outcomes {
                if count > 0 {
                    ui.label(egui::RichText::new(format!("{label} · {count}")).small().color(color));
                }
            }
        }
        if app.activity_events.len() >= 500 && !app.activity_older_exhausted
            && !app.activity_older_locally_limited
        {
            ui.small(translations::text(
                app.locale,
                "Showing the newest 500 events kept locally. More history may exist on the server.",
            ));
        }
        if app.activity_events.len() < 500
            && !app.activity_older_exhausted
            && !app.activity_older_stalled
            && !app.activity_older_locally_limited
            && oldest_loaded_sequence.is_some()
            && ui
                .add_enabled(
                    app.pending.is_none() && app.busy.is_none(),
                    egui::Button::new(translations::text(app.locale, "Older events")).small(),
                )
                .clicked()
        {
            load_older_before = oldest_loaded_sequence;
        }
    });
    if app.activity_older_stalled {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(
                app.locale,
                "Older event loading stopped because the returned page did not move backward.",
            ),
        );
    }
    if app.activity_older_locally_limited {
        ui.colored_label(
            ui.visuals().warn_fg_color,
            translations::text(
                app.locale,
                "The server returned older events, but the local history limit prevented keeping them.",
            ),
        );
    }
    if ordered.is_empty() {
        ui.label(translations::text(
            app.locale,
            "No activity matches these filters.",
        ));
        return (None, load_older_before, None);
    }

    let mut open_request_trace = None;
    let mut selected = None;
    if outcomes.iter().filter(|(_, count, _)| *count > 0).count() > 1 {
        theme::distribution_track(ui, &outcomes);
    }
    let show_trace_column = ordered.iter().any(|event| activity_has_exact_trace(event));
    let slot = egui::Id::unique(("activity_return", app.scope_id));
    let restore = ui.data_mut(|data| {
        let key = data.get_temp::<egui::Id>(slot);
        data.remove::<egui::Id>(slot);
        key
    });
    let narrow = ui.available_width() < 650.0;
    if narrow {
        let previous_item_spacing = ui.spacing().item_spacing;
        ui.spacing_mut().item_spacing = egui::vec2(4.0, 2.0);
        for (index, event) in ordered.into_iter().enumerate() {
            let source = event["agent"].as_str().filter(|s| !s.is_empty());
            let created_at = recent_activity_time_label(app.locale, event, now_epoch_seconds);
            ui.separator();
            ui.horizontal_wrapped(|ui| {
                if event_link(ui, app, event, index, restore) {
                    selected = Some(event.clone());
                }
                ui.colored_label(event_color(ui, reported_outcome(event)), recent_event_result(app.locale, event));
                if let Some(duration) = reported_activity_duration(event) {
                    ui.label(format!("{duration:.0} ms"));
                }
                if activity_has_exact_trace(event) {
                    if let Some(request_id) = records::recovery_request_id(event) {
                        if linked_trace_button(ui, app.locale, request_id, can_navigate).clicked() {
                            open_request_trace = Some(request_id.to_owned());
                        }
                    }
                }
            });
            let mut parts = vec![created_at];
            if let Some(agent) = source {
                parts.push(agent.to_owned());
            }
            if let Some(action) = activity_action(app.locale, event) {
                parts.push(action.to_owned());
            }
            if let Some(model) = recent_event_model(event) {
                parts.push(format!(
                    "{}: {model}",
                    translations::text(app.locale, "Model")
                ));
            }
            let metadata = parts.join(" · ");
            ui.add(egui::Label::new(egui::RichText::new(&metadata).small()).truncate())
                .on_hover_text(metadata);
        }
        ui.spacing_mut().item_spacing = previous_item_spacing;
        return (open_request_trace, load_older_before, selected);
    }

    let spacing = ui.spacing().item_spacing.x;
    let trace_label = translations::text(app.locale, "Trace");
    let trace_text_width = ui.fonts_mut(|fonts| {
        fonts
            .layout_no_wrap(
                trace_label.to_owned(),
                ui.style().text_styles[&egui::TextStyle::Button].clone(),
                ui.visuals().text_color(),
            )
            .size()
            .x
    });
    let trace_width = (trace_text_width + ui.spacing().button_padding.x * 2.0 + 6.0)
        .max(ui.spacing().interact_size.x);
    let row_width = ui.available_rect_before_wrap().width();
    let row_height = ui.spacing().interact_size.y.max(32.0);
    let trace_gap_count = if show_trace_column { 5.0 } else { 4.0 };
    let reserved_trace_width = if show_trace_column { trace_width } else { 0.0 };
    let flexible_width = (row_width - spacing * trace_gap_count - reserved_trace_width).max(0.0);
    let flexible_column_widths = [0.13, 0.16, 0.43, 0.13, 0.15]
        .map(|share| flexible_width * share);
    let column_widths = [
        flexible_column_widths[0],
        flexible_column_widths[1],
        flexible_column_widths[2],
        flexible_column_widths[3],
        flexible_column_widths[4],
        reserved_trace_width,
    ];
    let mut headings = vec![
        (
            translations::text(app.locale, "Time").to_owned(),
            records::localized_column_label(app.locale, "created_at"),
        ),
        (
            records::localized_column_label(app.locale, "agent"),
            records::localized_column_label(app.locale, "agent"),
        ),
        (
            translations::text(app.locale, "Activity").to_owned(),
            translations::text(app.locale, "Activity / action").to_owned(),
        ),
        (
            translations::text(app.locale, "Result").to_owned(),
            translations::text(app.locale, "Result").to_owned(),
        ),
        (
            match app.locale {
                crate::settings::Locale::English => "Duration",
                crate::settings::Locale::Czech => "Doba",
            }
            .to_owned(),
            translations::text(app.locale, "Duration").to_owned(),
        ),
    ];
    if show_trace_column {
        headings.push((
            translations::text(app.locale, "Trace").to_owned(),
            translations::text(app.locale, "Trace").to_owned(),
        ));
    }
    let previous_item_spacing_y = ui.spacing().item_spacing.y;
    ui.spacing_mut().item_spacing.y = 2.0;
    let header_rect = ui
        .allocate_exact_size(egui::vec2(row_width, row_height), egui::Sense::hover())
        .0;
    let mut x = header_rect.left();
    for (index, (heading, accessible_label)) in headings.iter().enumerate() {
        let rect = egui::Rect::from_min_size(
            egui::pos2(x, header_rect.top()),
            egui::vec2(column_widths[index], header_rect.height()),
        );
        activity_table_cell(
            ui,
            rect,
            egui::Id::unique(("activity_table_header", app.scope_id, index)),
            |cell| {
                cell.add(egui::Label::new(egui::RichText::new(heading.as_str()).strong()).truncate())
                    .on_hover_text(accessible_label.as_str())
                    .widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::Label,
                            true,
                            accessible_label.as_str(),
                        )
                    });
            },
        );
        x += column_widths[index] + spacing;
    }
    ui.add_space(1.0);
    ui.separator();
    for (index, event) in ordered.into_iter().enumerate() {
        let created_at = recent_activity_time_label(app.locale, event, now_epoch_seconds);
        let agent = event["agent"]
            .as_str()
            .filter(|value| !value.trim().is_empty())
            .or_else(|| event["kind"].as_str().filter(|value| !value.trim().is_empty()))
            .unwrap_or("—");
        let row_rect = ui
            .allocate_exact_size(egui::vec2(row_width, row_height), egui::Sense::hover())
            .0;
        let mut x = row_rect.left();
        let row_id = activity_event_key(app, event, index);
        let rect = |x: f32, width: f32| {
            egui::Rect::from_min_size(
                egui::pos2(x, row_rect.top()),
                egui::vec2(width, row_rect.height()),
            )
        };
        activity_table_cell(ui, rect(x, column_widths[0]), row_id.with("time"), |cell| {
                cell.add(egui::Label::new(created_at).truncate())
                    .on_hover_text(records::display(&event["created_at"]));
            });
        x += column_widths[0] + spacing;
        activity_table_cell(ui, rect(x, column_widths[1]), row_id.with("agent"), |cell| {
            cell.add(egui::Label::new(agent).truncate()).on_hover_text(agent);
        });
        x += column_widths[1] + spacing;
        activity_table_cell(ui, rect(x, column_widths[2]), row_id.with("activity"), |cell| {
            if event_link(cell, app, event, index, restore) {
                selected = Some(event.clone());
            }
            if let Some(action) = activity_action(app.locale, event) {
                cell.add(egui::Label::new(action).truncate())
                    .on_hover_text(action);
            }
            if let Some(model) = recent_event_model(event) {
                let model_label = format!(
                    "{}: {model}",
                    translations::text(app.locale, "Model")
                );
                cell.add(egui::Label::new(egui::RichText::new(&model_label).small()).truncate())
                    .on_hover_text(model_label);
            }
        });
        x += column_widths[2] + spacing;
        activity_table_cell(ui, rect(x, column_widths[3]), row_id.with("result"), |cell| {
            let result = recent_event_result(app.locale, event);
            let color = event_color(cell, reported_outcome(event));
            cell.add(egui::Label::new(egui::RichText::new(result).color(color)).truncate()).on_hover_text(result);
        });
        x += column_widths[3] + spacing;
        activity_table_cell(ui, rect(x, column_widths[4]), row_id.with("duration"), |cell| {
            if let Some(duration) = reported_activity_duration(event) {
                let label = format!("{duration:.0} ms");
                let response = cell.add(egui::Label::new(label.as_str()).truncate());
                if longest_ms > 0.0 && duration >= 0.0 {
                    let rect = cell.max_rect();
                    let origin = rect.left_bottom() - egui::vec2(0.0, 3.0);
                    let width = rect.width() * (duration / longest_ms) as f32;
                    if width > 0.0 {
                        cell.painter().rect_filled(
                            egui::Rect::from_min_size(origin, egui::vec2(width, 3.0)),
                            1.5, theme::series_color(cell, 2),
                        );
                    }
                    response.on_hover_text(match app.locale {
                        crate::settings::Locale::English => format!("{label} · Longest shown: {longest_ms:.0} ms"),
                        crate::settings::Locale::Czech => format!("{label} · Nejdelší zobrazená doba: {longest_ms:.0} ms"),
                    });
                } else {
                    response.on_hover_text(label);
                }
            } else {
                let missing = translations::text(app.locale, "Not available");
                cell.add(egui::Label::new(missing).truncate()).on_hover_text(missing);
            }
        });
        if show_trace_column {
            x += column_widths[4] + spacing;
            activity_table_cell(ui, rect(x, column_widths[5]), row_id.with("trace"), |cell| {
                if let Some(request_id) = records::recovery_request_id(event)
                    .filter(|_| event["request_id_exact"] == true)
                {
                    if linked_trace_button(cell, app.locale, request_id, can_navigate).clicked() {
                        open_request_trace = Some(request_id.to_owned());
                    }
                } else {
                    cell.label("—");
                }
            });
        }
        ui.add_space(1.0);
        ui.separator();
    }
    ui.spacing_mut().item_spacing.y = previous_item_spacing_y;
    (open_request_trace, load_older_before, selected)
}

impl Desktop {
    fn pause_activity(&mut self) {
        if self.activity_follow {
            self.activity_paused_through = Some(self.next_request_id);
            self.activity_follow = false;
        }
    }

    pub(crate) fn activity_workspace(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let mut jump = false;
        let mut service_status_open = false;
        ui.horizontal_wrapped(|ui| {
            let action = if self.activity_follow { "Pause updates" } else { "Follow latest" };
            if ui.button(translations::text(self.locale, action))
                .on_hover_text(translations::text(self.locale, "Live updates pause when this window loses focus."))
                .clicked()
            {
                if self.activity_follow {
                    self.pause_activity();
                } else {
                    self.activity_follow = true;
                    jump = true;
                    if self.pending.is_none() && self.busy.is_none() {
                        self.refresh(ctx);
                    }
                }
            }
            let focused = ctx.input(|i| i.focused);
            let state = if self.activity_follow && self.record_detail.is_none() && focused {
                "Following"
            } else if self.activity_follow && self.record_detail.is_none() {
                "Waiting for focus"
            } else {
                "Paused"
            };
            let tint = if state == "Following" { theme::accent(ui) } else { theme::muted(ui) };
            theme::badge(ui, translations::text(self.locale, state), tint);
            if self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Activity")
                .and_then(|snapshot| snapshot.get("watch_status"))
                .is_some()
            {
                service_status_open = disclosure_button(
                    ui,
                    egui::Id::unique(("activity_watch", self.scope_id)),
                    translations::text(self.locale, "Service status"),
                );
            }
        });
        let mut scroll = egui::ScrollArea::vertical()
            .id_salt(("activity_history", self.scope_id))
            .auto_shrink([false, false]);
        if jump {
            scroll = scroll.vertical_scroll_offset(0.0);
        }
        scroll.show_viewport(ui, |ui, viewport| {
            if viewport.min.y > 1.0 && !jump && self.record_detail.is_none() {
                self.pause_activity();
            }
            if service_status_open {
                if let Some(status) = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Activity")
                    .and_then(|snapshot| snapshot.get("watch_status"))
                {
                    summary::render_realtime_watch_status(ui, status, self.locale);
                }
            }
            self.activity(ui, ctx);
        });
    }

    pub(super) fn activity(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Activity" {
            let source_active = !self.event_source_filter.is_empty() || !self.event_kind_filter.is_empty();
            let filter_title = if source_active {
                format!(
                    "{} · {}",
                    translations::text(self.locale, "Source and event type"),
                    translations::text(self.locale, "Filtered")
                )
            } else {
                translations::text(self.locale, "Source and event type").to_owned()
            };
            let mut source_filters_open = false;
            ui.horizontal_wrapped(|ui| {
                let severity_name = translations::text(self.locale, "Severity");
                let severity_value = if self.event_severity_filter.is_empty() {
                    translations::text(self.locale, "All severities").to_owned()
                } else {
                    event_severity_label(self.locale, &self.event_severity_filter).to_owned()
                };
                egui::ComboBox::from_id_salt(("activity_severity", self.scope_id))
                    .selected_text(severity_value.clone())
                    .show_ui(ui, |ui| {
                        for (value, label) in [
                            ("", translations::text(self.locale, "All severities")),
                            ("failure", translations::text(self.locale, "Failures")),
                            ("warning", translations::text(self.locale, "Warnings")),
                            ("success", translations::text(self.locale, "Successful")),
                            (
                                "info",
                                translations::text(
                                    self.locale,
                                    "Informational / result unreported",
                                ),
                            ),
                        ] {
                            ui.selectable_value(
                                &mut self.event_severity_filter,
                                value.to_owned(),
                                label,
                            );
                        }
                    })
                    .response
                    .widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::ComboBox,
                            true,
                            format!("{severity_name}: {severity_value}"),
                        )
                    });
                let time_name = translations::text(self.locale, "Time");
                let time_value = translations::text(
                    self.locale,
                    match self.recent_activity_period.as_str() {
                        "hour" => "Past hour",
                        "day" => "Past 24 hours",
                        _ => "Any time",
                    },
                );
                egui::ComboBox::from_id_salt(("activity_time", self.scope_id))
                    .selected_text(time_value)
                    .show_ui(ui, |ui| {
                        for (value, label) in [
                            ("all", "Any time"),
                            ("hour", "Past hour"),
                            ("day", "Past 24 hours"),
                        ] {
                            ui.selectable_value(
                                &mut self.recent_activity_period,
                                value.to_owned(),
                                translations::text(self.locale, label),
                            );
                        }
                    })
                    .response
                    .widget_info(|| {
                        egui::WidgetInfo::labeled(
                            egui::Role::ComboBox,
                            true,
                            format!("{time_name}: {time_value}"),
                        )
                    });
                if ui
                    .add_enabled(
                        source_active || !self.event_severity_filter.is_empty() || self.recent_activity_period != "all",
                        egui::Button::new(translations::text(self.locale, "Reset filters")).small(),
                    )
                    .clicked()
                {
                    self.event_kind_filter.clear();
                    self.event_severity_filter.clear();
                    self.event_source_filter.clear();
                    self.recent_activity_period = "all".into();
                }
                source_filters_open = disclosure_button(
                    ui,
                    egui::Id::unique(("activity_source_kind", self.scope_id)),
                    &filter_title,
                );
            });
            if source_filters_open {
                ui.horizontal_wrapped(|ui| {
                    let source_label = ui.label(translations::text(self.locale, "Event source"));
                    ui.add(
                        egui::TextEdit::singleline(&mut self.event_source_filter)
                            .desired_width(250.0),
                    )
                    .labelled_by(source_label.id);
                    let kinds: BTreeSet<String> = self
                        .snapshot
                        .as_ref()
                        .filter(|_| self.snapshot_view == "Activity")
                        .and_then(|value| value["events"].as_array())
                        .into_iter()
                        .flatten()
                        .filter_map(|event| event["kind"].as_str().map(str::to_owned))
                        .collect();
                    egui::ComboBox::from_label(translations::text(self.locale, "Event kind filter"))
                        .selected_text(if self.event_kind_filter.is_empty() {
                            translations::text(self.locale, "All event kinds")
                        } else {
                            &self.event_kind_filter
                        })
                        .show_ui(ui, |ui| {
                            ui.selectable_value(
                                &mut self.event_kind_filter,
                                String::new(),
                                translations::text(self.locale, "All event kinds"),
                            );
                            for kind in kinds {
                                ui.selectable_value(&mut self.event_kind_filter, kind.clone(), kind);
                            }
                        });
                });
            }
            if self.activity_reset_from.is_some() {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(self.locale, "The activity history was reset."),
                );
            }
            if self.activity_gap.is_some() {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(self.locale, "Some events are missing."),
                );
            }
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Activity")
            {
                if snapshot["success"] != false && snapshot.get("watch_status").is_none() {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(
                            self.locale,
                            "Activity response did not include watch status.",
                        ),
                    );
                }
            } else {
                let loading = self
                    .pending
                    .as_ref()
                    .is_some_and(|pending| pending.label == "Activity");
                if loading {
                    ui.horizontal(|ui| {
                        ui.spinner();
                        ui.label(translations::text(self.locale, "Loading recent activity…"));
                    });
                } else {
                    theme::empty_state(ui, translations::text(self.locale, "Recent activity has not been loaded."),
                        translations::text(self.locale, "Refresh to load Hub status and recent events."));
                }
            }
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Activity")
            {
                let (open_request_trace, load_older_before, selected) =
                    render_recent_activity(ui, self, snapshot, self.can_navigate());
                if let Some(record) = selected {
                    self.record_detail = Some(record);
                    return;
                }
                if let Some(request_id) = open_request_trace {
                    self.open_request_trace_search(ctx, request_id);
                    return;
                }
                if let Some(before) = load_older_before {
                    self.pause_activity();
                    let previous_request_id = self.next_request_id;
                    self.submit(
                        ctx,
                        "Activity".into(),
                        activity_older_page_request(before, 50),
                    );
                    self.activity_older_request_id = (self.next_request_id != previous_request_id)
                        .then_some(self.next_request_id);
                    self.activity_older_before = self
                        .activity_older_request_id
                        .map(|_| before);
                    return;
                }
            }
            egui::CollapsingHeader::new(translations::text(self.locale, "Event details"))
            .id_salt("activity_stream_controls")
            .default_open(false)
            .show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    let label =
                        ui.label(translations::text(self.locale, "Resume after sequence"));
                    if ui
                        .add(egui::DragValue::new(&mut self.activity_after).range(0..=i64::MAX))
                        .labelled_by(label.id)
                        .changed()
                    {
                        self.pause_activity();
                        self.activity_events.clear();
                        self.activity_older_exhausted = false;
                        self.activity_older_stalled = false;
                        self.activity_older_locally_limited = false;
                        self.activity_older_request_id = None;
                        self.activity_older_before = None;
                        self.activity_gap = None;
                        self.activity_reset_from = None;
                        self.snapshot = None;
                        self.snapshot_view.clear();
                        self.rows.clear();
                        self.visible.clear();
                    }
                });
                if let Some(snapshot) = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Activity")
                {
                    if snapshot["success"] == false && snapshot["error"].is_string() {
                        let error = inspector::sanitized_record(&snapshot["error"]);
                        if let Some(message) = error.as_str() {
                            ui.label(message);
                        }
                    }
                    ui.small(format!(
                        "{} {}–{} · {} {} · {} {}",
                        translations::text(self.locale, "Retained sequence"),
                        snapshot["oldest"],
                        snapshot["cursor"],
                        translations::text(self.locale, "current cursor"),
                        self.activity_after,
                        translations::text(self.locale, "local buffer limit"),
                        snapshot["desktop_event_buffer_limit"]
                    ));
                }
                if let Some(previous) = self.activity_reset_from {
                    ui.small(translations::text(self.locale, "Hub event sequence reset after {previous}; intervening process history is unavailable.").replace("{previous}", &previous.to_string()));
                }
                if let Some((first, last)) = self.activity_gap {
                    ui.small(translations::text(self.locale, "Activity feed gap: sequences {first}–{last} were skipped or are unavailable through this bounded feed.").replace("{first}", &first.to_string()).replace("{last}", &last.to_string()));
                }
            });
            return;
        }
        if self.current() == "Agent event stream" {
            let project_root = self.repo.clone();
            let selected_stream = !self.stream_id.trim().is_empty();
            if selected_stream {
                ui.small(
                    translations::text(self.locale, "Selected stream: {stream}")
                        .replace("{stream}", &self.stream_id),
                );
                ui.small(
                    translations::text(self.locale, "Selected project: {root}")
                        .replace("{root}", &project_root),
                );
                if ui
                    .add_enabled(
                        self.can_navigate(),
                        egui::Button::new(translations::text(self.locale, "Change task")),
                    )
                    .clicked()
                {
                    let (page, view) =
                        crate::navigation::view_destination("Tasks").expect("Tasks view exists");
                    self.open_destination(ctx, page, view);
                    return;
                }
            } else {
                ui.label(translations::text(
                    self.locale,
                    "Choose a task, then open its run history or live events.",
                ));
                let choose_task = ui.add_enabled_ui(!project_root.trim().is_empty() && self.can_navigate(),
                    |ui| theme::primary_button(ui, translations::text(self.locale, "Choose a task")))
                    .inner.clicked();
                if project_root.trim().is_empty() {
                    ui.small(translations::text(self.locale, "Select a project to browse task events."));
                } else {
                    ui.small(
                        translations::text(self.locale, "Selected project: {root}")
                            .replace("{root}", &project_root),
                    );
                }
                if choose_task {
                    let (page, view) =
                        crate::navigation::view_destination("Tasks").expect("Tasks view exists");
                    self.open_destination(ctx, page, view);
                    return;
                }
            }

            egui::CollapsingHeader::new(translations::text(self.locale, "Advanced stream options"))
                .id_salt(("agent_event_advanced", self.scope_id))
                .default_open(!self.stream_id.trim().is_empty())
                .show(ui, |ui| {
                    ui.small(translations::text(
                        self.locale,
                        "Use this when you already know the stream ID.",
                    ));
                    let scope_ready =
                        !self.repo.trim().is_empty() && !self.stream_id.trim().is_empty();
                    let label = ui.label(translations::text(self.locale, "Stream ID"));
                    if ui
                        .text_edit_singleline(&mut self.stream_id)
                        .labelled_by(label.id)
                        .changed()
                    {
                        self.event_cursor = 0;
                        self.event_kind_filter.clear();
                        self.event_severity_filter.clear();
                        self.event_source_filter.clear();
                        self.clear_response();
                    }
                    ui.horizontal_wrapped(|ui| {
                        egui::ComboBox::from_label(translations::text(self.locale, "Event severity"))
                            .selected_text(if self.event_severity_filter.is_empty() {
                                translations::text(self.locale, "All severities")
                            } else {
                                event_severity_label(self.locale, &self.event_severity_filter)
                            })
                            .show_ui(ui, |ui| {
                                for (value, label) in [
                                    ("", translations::text(self.locale, "All severities")),
                                    ("failure", translations::text(self.locale, "Failures")),
                                    ("warning", translations::text(self.locale, "Warnings")),
                                    ("success", translations::text(self.locale, "Successful")),
                                    (
                                        "info",
                                        translations::text(
                                            self.locale,
                                            "Informational / result unreported",
                                        ),
                                    ),
                                ] {
                                    ui.selectable_value(
                                        &mut self.event_severity_filter,
                                        value.to_owned(),
                                        label,
                                    );
                                }
                            });
                        let label = ui.label(translations::text(self.locale, "Event source"));
                        ui.text_edit_singleline(&mut self.event_source_filter)
                            .labelled_by(label.id);
                    });
                    let kinds: BTreeSet<String> = self
                        .snapshot
                        .as_ref()
                        .filter(|_| self.snapshot_view == "Agent event stream")
                        .and_then(|value| value["events"].as_array())
                        .into_iter()
                        .flatten()
                        .filter_map(|event| event["kind"].as_str().map(str::to_owned))
                        .collect();
                    egui::ComboBox::from_label(translations::text(self.locale, "Event kind filter"))
                        .selected_text(if self.event_kind_filter.is_empty() {
                            translations::text(self.locale, "All event kinds")
                        } else {
                            &self.event_kind_filter
                        })
                        .show_ui(ui, |ui| {
                            ui.selectable_value(
                                &mut self.event_kind_filter,
                                String::new(),
                                translations::text(self.locale, "All event kinds"),
                            );
                            for kind in kinds {
                                ui.selectable_value(&mut self.event_kind_filter, kind.clone(), kind);
                            }
                        });
                    ui.small(translations::text(
                        self.locale,
                        "Filter events by severity, source or type.",
                    ));
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(translations::text(self.locale, "Start after event"));
                        if ui
                            .add(egui::DragValue::new(&mut self.event_cursor).range(0..=i64::MAX))
                            .labelled_by(label.id)
                            .changed()
                        {
                            self.auto_live = false;
                            self.live_events.clear();
                        }
                        if ui
                            .add_enabled(
                                scope_ready,
                                egui::Button::new(translations::text(self.locale, "Read event history")),
                            )
                            .clicked()
                        {
                            self.auto_live = false;
                            self.live_events.clear();
                            self.refresh(ctx);
                        }
                        if ui
                            .add_enabled(
                                scope_ready,
                                egui::Button::new(translations::text(self.locale, "Listen for live events (5 seconds)")),
                            )
                            .clicked()
                        {
                            self.submit(ctx, "Agent event stream".into(), request("event_stream",
                                json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
                        }
                    });
                });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sequenced_activity_focus_keys_distinguish_utc_timestamps_after_reset() {
        let app = Desktop::ready_for_test();
        let first = json!({"seq": 7, "created_at": "2026-12-29T10:00:00Z"});
        let reset = json!({"seq": 7, "created_at": "2026-12-29T10:01:00Z"});
        assert_eq!(activity_event_key(&app, &first, 0), activity_event_key(&app, &first, 1));
        assert_ne!(activity_event_key(&app, &first, 0), activity_event_key(&app, &reset, 0));
    }

    #[test]
    fn recent_activity_titles_localize_known_kinds_and_hide_unknown_values() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let authorization = json!({"event_type":"system","action":"admin.authorization"});
            assert_eq!(recent_event_title(locale, &authorization), translations::text(locale, "Authorization check"));
            assert!(activity_action(locale, &authorization).is_none());
            assert_eq!(
                recent_event_title(locale, &json!({"kind":"tool.completed"})),
                translations::text(locale, "Tool completed")
            );
            assert_eq!(
                recent_event_title(locale, &json!({"event_type":"http"})),
                translations::text(locale, "Request completed")
            );
            assert_eq!(
                recent_event_title(locale, &json!({"kind":"future-internal-event"})),
                translations::text(locale, "Other activity")
            );
            assert_ne!(
                recent_event_title(locale, &json!({"kind":"future-internal-event"})),
                "future-internal-event"
            );
        }
    }

    #[test]
    fn trace_link_accessible_name_keeps_exact_request_identity() {
        for (locale, expected) in [
            (
                crate::settings::Locale::English,
                "Search trace events for request req-exact-42",
            ),
            (
                crate::settings::Locale::Czech,
                "Hledat události stopy požadavku req-exact-42",
            ),
        ] {
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(400.0, 100.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    linked_trace_button(ui, locale, "req-exact-42", true);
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
            assert!(labels.iter().any(|label| label == expected), "{labels:?}");
        }
    }

    #[test]
    fn recent_activity_prefers_http_failure_status() {
        let newer = json!({"created_at":1_731_000_002.5,"seq":4});
        let older = json!({"created_at":1_731_000_001.5,"seq":5});
        assert!(recent_event_order(&newer) > recent_event_order(&older));
        let locale = crate::settings::Locale::English;
        assert_eq!(
            recent_event_result(locale, &json!({"success":1,"status_code":200})),
            translations::text(locale, "Successful")
        );
        assert_eq!(
            recent_event_result(locale, &json!({"success":1,"status_code":503})),
            translations::text(locale, "Failed")
        );
        assert_eq!(
            recent_event_result(locale, &json!({"success":0,"status_code":503})),
            translations::text(locale, "Failed")
        );
    }

    #[test]
    fn recent_activity_orders_and_filters_utc_iso_timestamps() {
        let iso_newer = json!({"created_at":"2031-02-03T04:05:06Z","seq":6});
        let iso_older = json!({"created_at":"2031-02-03T04:05:05Z","seq":7});
        assert_eq!(activity_timestamp(&iso_newer), Some(1_927_857_906.0));
        assert!(recent_event_order(&iso_newer) > recent_event_order(&iso_older));
        assert!(recent_event_in_period(&iso_newer, "day", 1_927_857_907.0));
        assert!(!recent_event_in_period(&iso_older, "hour", 1_927_861_507.0));
        let future = json!({"created_at":"2031-02-03T04:05:07Z"});
        assert!(!recent_event_in_period(&future, "hour", 1_927_857_906.0));
        assert!(!recent_event_in_period(&future, "day", 1_927_857_906.0));
        assert!(recent_event_in_period(&future, "all", 1_927_857_906.0));
        assert!(activity_timestamp(&json!({"created_at":"2031-02-03T04:05:06Z"})).is_some());
        assert!(activity_timestamp(&json!({"created_at":"2031-02-30T04:05:06Z"})).is_none());
        for invalid in [
            "2031-02-03T-1:05:06Z",
            "2031-02-03T04:-1:06Z",
            "2031-02-03T04:05:-1Z",
            "2031-02-03T+4:05:06Z",
        ] {
            assert!(
                activity_timestamp(&json!({"created_at":invalid})).is_none(),
                "accepted invalid timestamp {invalid}"
            );
        }
    }

    #[test]
    fn recent_activity_formats_supported_iso_timestamps_like_numeric_seconds() {
        use crate::settings::Locale;

        let accepted = [
            ("2031-02-03T04:05:06Z", 1_927_857_906.0),
            ("1970-01-01T00:00:00Z", 0.0),
            ("2000-02-29T00:00:00Z", 951_782_400.0),
        ];
        for locale in [Locale::English, Locale::Czech] {
            for (iso, timestamp) in accepted {
                let event = json!({"created_at":iso});
                let numeric = json!({"created_at":timestamp});
                assert_eq!(activity_timestamp(&event), Some(timestamp));
                for delta in [-86_400.0, -60.0, -0.5, 0.0, 0.5, 1.0, 60.0, 3600.0, 86_400.0] {
                    let now = Some(timestamp + delta);
                    let expected = records::localized_relative_time(
                        locale, "created_at", &numeric["created_at"], now,
                    ).unwrap();
                    assert_eq!(recent_activity_time_label(locale, &event, now), expected);
                    assert_eq!(recent_activity_time_label(locale, &numeric, now), expected);
                }
                assert_eq!(recent_activity_time_label(locale, &event, None),
                    translations::text(locale, "Not available"));
            }
            for invalid in [Value::Null, json!(true), json!({}), json!(""), json!("0"),
                json!("2031-02-30T04:05:06Z"), json!("2031-02-03T04:05:06+00:00"),
                json!("2031-02-03T04:05:06.000Z"), json!("2031-02-03T-1:05:06Z")]
            {
                assert_eq!(recent_activity_time_label(locale, &json!({"created_at":invalid}),
                    Some(1_927_857_907.0)), translations::text(locale, "Not available"));
            }
        }
    }

    #[test]
    fn recent_activity_shows_iso_age_in_both_layouts() {
        use crate::settings::Locale;

        for locale in [Locale::English, Locale::Czech] {
            for width in [400.0, 1300.0] {
                let context = egui::Context::default();
                theme::install(&context);
                context.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                app.recent_activity_period = "all".into();
                let snapshot = json!({"success":true,"events":[
                    {"seq":1,"created_at":"2000-02-29T00:00:00Z",
                    "event_type":"system","agent":"fixture"}
                ]});
                let input = || egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(width, 700.0),
                    )),
                    ..Default::default()
                };
                let _ = crate::run_ui_frame(&context, input(), |ui| {
                    let _ = render_recent_activity(ui, &app, &snapshot, false);
                });
                let output = crate::run_ui_frame(&context, input(), |ui| {
                    let _ = render_recent_activity(ui, &app, &snapshot, false);
                });
                let labels: Vec<_> = output.platform_output.accesskit_update.unwrap().nodes
                    .into_iter().filter_map(|(_, node)| {
                        node.label().or_else(|| node.value()).map(str::to_owned)
                    }).collect();
                assert!(labels.iter().any(|label| if locale == Locale::Czech {
                    label.contains("Před ") && label.contains(" dny")
                } else {
                    label.contains(" days ago")
                }), "ISO age missing at {width}: {labels:?}");
                assert!(app.operations.is_empty());
                assert!(app.pending.is_none());
            }
        }
    }

    #[test]
    fn activity_duration_preserves_unmeasured_and_measured_zero() {
        assert_eq!(reported_activity_duration(&json!({"duration_ms": 0, "duration_measured": false})), None);
        assert_eq!(reported_activity_duration(&json!({"duration_ms": 12, "duration_measured": false})), None);
        assert_eq!(reported_activity_duration(&json!({"duration_ms": null, "duration_measured": true})), None);
        assert_eq!(reported_activity_duration(&json!({"duration_ms": 0, "duration_measured": true})), Some(0.0));
        assert_eq!(reported_activity_duration(&json!({"duration_ms": 12})), Some(12.0));
        assert_eq!(reported_activity_duration(&json!({"duration_ms": -1})), None);
    }

    #[test]
    fn recent_activity_time_filter_omits_unknown_timestamps_only_for_bounded_windows() {
        let now = 1_731_000_000.0;
        let recent = json!({"created_at": now - 120.0});
        let old = json!({"created_at": now - 7_200.0});
        let unknown = json!({"seq": 9});

        assert!(recent_event_in_period(&recent, "hour", now));
        assert!(!recent_event_in_period(&old, "hour", now));
        assert!(recent_event_in_period(&old, "day", now));
        assert!(!recent_event_in_period(&unknown, "day", now));
        assert!(recent_event_in_period(&unknown, "all", now));
        assert!(records::records("Activity", &json!({"success":true,"events":[]})).is_none());
    }

    #[test]
    fn activity_omitted_timestamp_count_respects_other_filters() {
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.event_severity_filter = "failure".into();
        app.recent_activity_period = "hour".into();
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64();
        let snapshot = json!({
            "success":true,
            "events":[
                {"seq":1,"success":true},
                {"seq":2,"success":false},
                {"seq":3,"success":false,"created_at":now - 7200.0}
            ]
        });
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 600.0),
                )),
                ..Default::default()
            },
            |ui| {
                let _ = render_recent_activity(ui, &app, &snapshot, true);
            },
        );
        let labels = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect::<Vec<_>>();
        let expected = translations::text(app.locale, "Excluded by time filter without a timestamp · {unknown}")
            .replace("{unknown}", "1");
        let count = translations::text(app.locale, "Showing {shown} of {total}")
            .replace("{shown}", "0")
            .replace("{total}", "3");
        assert!(labels.contains(&count), "{labels:?}");
        assert!(labels.iter().any(|label| label == &expected), "{labels:?}");
    }

    #[test]
    fn recent_activity_feed_distinguishes_empty_incomplete_and_failed_states() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;

        let labels_for = |app: &Desktop, snapshot: Value| {
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 600.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let _ = render_recent_activity(ui, app, &snapshot, true);
                },
            );
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>()
        };

        assert!(labels_for(&app, json!({"success":true,"events":[]}))
            .contains(&"No recent activity yet.".into()));
        assert!(labels_for(&app, json!({"success":true}))
            .contains(&"Recent activity data is incomplete.".into()));
        assert!(labels_for(&app, json!({"success":false,"events":[]}))
            .contains(&"Recent activity could not be loaded.".into()));
    }

    #[test]
    fn event_severity_filter_labels_are_localized_without_changing_keys() {
        let locale = crate::settings::Locale::Czech;
        for (key, translation) in [
            ("failure", "Failures"),
            ("warning", "Warnings"),
            ("success", "Successful"),
            ("info", "Informational / result unreported"),
        ] {
            assert_eq!(
                event_severity_label(locale, key),
                translations::text(locale, translation)
            );
            assert_ne!(event_severity_label(locale, key), key);
        }
        for (locale, expected) in [
            (crate::settings::Locale::English, "Unknown"),
            (crate::settings::Locale::Czech, "Neznámé"),
        ] {
            assert_eq!(event_severity_label(locale, "custom-severity"), expected);
        }
    }

    #[test]
    fn event_severity_combo_localizes_selection_and_open_menu_in_both_locales() {
        for (locale, selected_key, selected_label, menu_labels) in [
            (
                crate::settings::Locale::English,
                "warning",
                "Warnings",
                [
                    "All severities",
                    "Failures",
                    "Warnings",
                    "Successful",
                    "Informational / result unreported",
                ],
            ),
            (
                crate::settings::Locale::Czech,
                "warning",
                "Varování",
                [
                    "Všechny závažnosti",
                    "Selhání",
                    "Varování",
                    "Úspěšné",
                    "Informativní / výsledek neuveden",
                ],
            ),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = "/repo".into();
            app.stream_id = "stream".into();
            app.event_severity_filter = selected_key.into();
            (app.page, app.view) =
                crate::navigation::view_destination("Agent event stream").unwrap();

            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1000.0, 800.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.activity(ui, &ctx),
                )
            };

            let initial = frame(&mut app, vec![]);
            let tree = initial.platform_output.accesskit_update.unwrap();
            let combo = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::ComboBox && node.value() == Some(selected_label)
                })
                .map(|(_, node)| node);
            let combo = combo.expect("Selected Event severity ComboBox should be accessible");
            assert!(
                combo.bounds().is_some(),
                "ComboBox should have visible bounds"
            );
            let bounds = combo.bounds().expect("ComboBox has bounds");
            let position = egui::pos2(
                ((bounds.x0 + bounds.x1) * 0.5) as f32,
                ((bounds.y0 + bounds.y1) * 0.5) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    &mut app,
                    vec![
                        egui::Event::PointerMoved(position),
                        egui::Event::PointerButton {
                            pos: position,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                );
            }
            let opened = frame(&mut app, vec![]);
            let nodes = opened.platform_output.accesskit_update.unwrap().nodes;
            for label in menu_labels {
                assert!(
                    nodes.iter().any(|(_, node)| node.label() == Some(label)),
                    "Open severity menu should expose {label:?}"
                );
            }
            assert_eq!(app.event_severity_filter, "warning");
        }
    }

    #[test]
    fn activity_pause_keeps_late_response_out_of_history_until_next_read() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = crate::navigation::view_destination("Activity").unwrap();
        app.activity_follow = true;
        app.activity_after = 10;
        app.activity_events = vec![json!({"seq":10})];
        app.snapshot_view = "Activity".into();
        app.snapshot = Some(json!({"success":true,"events":[{"seq":10}]}));
        for request_id in [1, 2] {
            let (sender, receiver) = std::sync::mpsc::channel();
            app.next_request_id = request_id;
            app.operations.push(RunningOperation {
                request_id,
                scope_id: app.scope_id,
                key: "read:activity".into(),
                conflict_scope: app.repo.clone(),
                label: "Activity".into(),
                mutating: false,
                lifecycle_restart: false,
                receiver,
            });
            if request_id == 1 {
                app.pause_activity();
            } else {
                app.activity_follow = true;
            }
            sender.send(Completed {
                request_id,
                scope_id: app.scope_id,
                view_id: app.view_id,
                label: "Activity".into(),
                result: Ok(json!({
                    "success":true,"cursor":11,"oldest":1,"events":[{"seq":11}]
                })),
                probe: false,
                live: true,
            }).unwrap();
            app.receive();
            let expected = if request_id == 1 { 10 } else { 11 };
            assert_eq!(app.activity_after, expected);
            assert_eq!(app.activity_events.last().unwrap()["seq"], expected);
            assert_eq!(app.snapshot.as_ref().unwrap()["events"].as_array().unwrap().len(), request_id as usize);
        }
    }

    #[test]
    fn activity_opens_exact_filtered_event_in_both_layouts() {
        for width in [650.0, 1100.0] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = crate::settings::Locale::English;
            (app.page, app.view) = crate::navigation::view_destination("Activity").unwrap();
            app.activity_follow = true;
            app.snapshot_view = "Activity".into();
            app.event_severity_filter = "failure".into();
            app.snapshot = Some(json!({
                "success":true,
                "events":[
                    {"seq":11,"action":"local_ai_task","event_type":"http","success":true},
                    {"seq":10,"action":"local_ai_task","event_type":"http","success":false},
                    {"seq":9,"action":"local_ai_task","event_type":"http","success":false}
                ]
            }));
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO, egui::vec2(width, 720.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.activity_workspace(ui, &ctx),
                )
            };
            let _ = frame(&mut app, vec![]);
            let tree = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            let mut links: Vec<_> = tree.nodes.iter().filter_map(|(_, node)| {
                (node.label() == Some("Request completed")).then(|| node.bounds()).flatten()
            }).collect();
            links.sort_by(|a,b| a.y0.total_cmp(&b.y0));
            assert_eq!(links.len(), 2);
            let b = links[1];
            assert!(b.y1 < 720.0 && b.x1 <= f64::from(width));
            let pos = egui::pos2(((b.x0+b.x1)*0.5) as f32, ((b.y0+b.y1)*0.5) as f32);
            for pressed in [true, false] {
                let _ = frame(&mut app, vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos, pressed,
                        button: egui::PointerButton::Primary,
                        modifiers: egui::Modifiers::NONE,
                    },
                ]);
            }
            assert_eq!(app.record_detail.as_ref().unwrap()["seq"], 9);
            assert!(app.activity_follow, "Opening a record must not change the follow preference");
            assert_eq!(app.event_severity_filter, "failure");
            let paused = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            assert!(paused.nodes.iter().any(|(_, node)| {
                node.value() == Some("Paused") || node.label() == Some("Paused")
            }));
            app.record_detail = None;
            let _ = frame(&mut app, vec![]);
            let returned = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
            let focused = returned.nodes.iter()
                .find(|(id, _)| *id == returned.focus)
                .map(|(_, node)| node)
                .expect("focus returns to the selected activity");
            assert_eq!(focused.label(), Some("Request completed"));
            assert_eq!(focused.bounds(), Some(b));
        }
    }

    #[test]
    fn activity_event_identity_does_not_restore_focus_across_server_sequence_reset() {
        let app = Desktop::ready_for_test();
        let before = json!({"seq":9,"created_at":100.5,"action":"request"});
        let same_event_at_new_position = json!({"seq":9,"created_at":100.5,"action":"request"});
        let after_reset = json!({"seq":9,"created_at":200.5,"action":"request"});
        assert_eq!(activity_event_key(&app, &before, 0), activity_event_key(&app, &same_event_at_new_position, 4));
        assert_ne!(activity_event_key(&app, &before, 0), activity_event_key(&app, &after_reset, 0));
    }

    #[test]
    fn activity_scrolling_pauses_follow_and_keeps_filtered_identity() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        (app.page, app.view) = crate::navigation::view_destination("Activity").unwrap();
        app.activity_follow = true;
        app.snapshot_view = "Activity".into();
        app.event_severity_filter = "failure".into();
        let events: Vec<_> = (1..=35)
            .map(|seq| json!({"seq":seq,"agent":"demo","success":false,"action":"read"}))
            .collect();
        let key = activity_event_key(&app, &events[12], 0);
        assert_eq!(key, activity_event_key(&app, &events[12], 4));
        assert_ne!(key, activity_event_key(&app, &events[13], 0));
        app.snapshot = Some(json!({"success":true,"events":events}));
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO, egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.activity_workspace(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        assert!(app.activity_follow);
        let _ = frame(&mut app, vec![
            egui::Event::PointerMoved(egui::pos2(230.0, 380.0)),
            egui::Event::MouseWheel {
                unit: egui::MouseWheelUnit::Point,
                delta: egui::vec2(0.0, -360.0),
                phase: egui::TouchPhase::Move,
                source: egui::MouseWheelSource::Wheel,
                modifiers: egui::Modifiers::NONE,
            },
        ]);
        for _ in 0..4 {
            let _ = frame(&mut app, vec![]);
        }
        assert!(!app.activity_follow);
        assert_eq!(app.event_severity_filter, "failure");
        let tree = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label() == Some("Follow latest") && node.bounds().is_some_and(|b| b.y1 < 80.0)
        }));
    }

    #[test]
    fn activity_controls_are_visible_on_open() {
        for (locale, state, follow, service_label, source_label, details_label, sequence) in [
            (
                crate::settings::Locale::English,
                "Paused",
                "Follow latest",
                "Service status",
                "Source and event type",
                "Event details",
                "Resume after sequence",
            ),
            (
                crate::settings::Locale::Czech,
                "Pozastaveno",
                "Sledovat nejnovější",
                "Stav služby",
                "Zdroj a typ události",
                "Podrobnosti událostí",
                "Pokračovat po pořadovém čísle",
            ),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            (app.page, app.view) = crate::navigation::view_destination("Activity").unwrap();
            app.snapshot = Some(json!({"success":true,"events":[],"watch_status":{}}));
            app.snapshot_view = "Activity".into();

            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.activity_workspace(ui, &ctx),
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let details = nodes
                .iter()
                .find(|(_, node)| node.label() == Some(details_label))
                .and_then(|(_, node)| node.is_expanded());

            assert_eq!(
                details,
                Some(false),
                "technical details should start collapsed"
            );
            for label in [state, follow, service_label, source_label] {
                assert!(
                    nodes.iter().any(|(_, node)| node.label().or_else(|| node.value()) == Some(label)),
                    "primary Activity control should be visible: {label}"
                );
            }
            assert!(
                !nodes.iter().any(|(_, node)| node.label() == Some(sequence)),
                "technical sequence position should stay inside collapsed details"
            );
        }
    }

    #[test]
    fn event_stream_reads_require_a_project_and_stream_id() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        (app.page, app.view) = crate::navigation::view_destination("Agent event stream").unwrap();
        app.repo.clear();
        app.stream_id = "stream-1".into();

        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.activity(ui, &ctx),
            )
        };
        let _ = frame(&mut app);
        let tree = frame(&mut app).platform_output.accesskit_update.unwrap();
        for label in ["Read event history", "Listen for live events (5 seconds)"] {
            let button = tree
                .nodes
                .iter()
                .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                button.1.is_disabled(),
                "{label} needs project and stream scope"
            );
        }

        app.repo = "/repo".into();
        let _ = frame(&mut app);
        let tree = frame(&mut app).platform_output.accesskit_update.unwrap();
        for label in ["Read event history", "Listen for live events (5 seconds)"] {
            let button = tree
                .nodes
                .iter()
                .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(
                !button.1.is_disabled(),
                "{label} needs an accepted project and stream"
            );
        }

        app.stream_id.clear();
        let _ = frame(&mut app);
        let tree = frame(&mut app).platform_output.accesskit_update.unwrap();
        for label in ["Read event history", "Listen for live events (5 seconds)"] {
            let button = tree
                .nodes
                .iter()
                .find(|(_, node)| node.role() == egui::Role::Button && node.label() == Some(label))
                .unwrap_or_else(|| panic!("Missing {label}"));
            assert!(button.1.is_disabled(), "{label} needs a stream ID");
        }
    }

    #[test]
    fn agent_event_stream_offers_task_selection_in_the_current_project() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        app.repo = "C:/projects/verified-task-root".into();
        app.stream_id.clear();
        (app.page, app.view) = crate::navigation::view_destination("Agent event stream").unwrap();

        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.activity(ui, &ctx),
            )
        };

        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label() == Some("Choose a task") && !node.is_disabled()
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value())
                == Some("Selected project: C:/projects/verified-task-root")
        }));
        assert!(!tree.nodes.iter().any(|(_, node)| node.label() == Some("Stream ID")));

        let bounds = tree.nodes.iter().find_map(|(_, node)| {
            (node.label() == Some("Choose a task"))
                .then(|| node.bounds())
                .flatten()
        }).expect("task chooser button has bounds");
        let position = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(position),
                    egui::Event::PointerButton {
                        pos: position,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert_eq!(app.current(), "Tasks");
        assert_eq!(app.repo, "C:/projects/verified-task-root");
        assert!(app.stream_id.is_empty());
    }

    #[test]
    fn task_event_deep_link_shows_exact_stream_and_change_task_has_keyboard_focus() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::English;
        app.repo = "C:/projects/beta".into();
        (app.page, app.view) =
            crate::navigation::view_destination("Agent event stream").unwrap();
        app.stream_id = "task:fixture-task-42".into();
        app.snapshot_view = "Agent event stream".into();
        app.snapshot = Some(json!({
            "success":true,
            "events":[{"stream_id":app.stream_id,"seq":12,"kind":"task.checkpoint"}]
        }));

        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.activity(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let tree = frame(&mut app, vec![]).platform_output.accesskit_update.unwrap();
        let visible: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(visible.contains(&"Selected stream: task:fixture-task-42"));
        assert!(visible.contains(&"Selected project: C:/projects/beta"));
        assert!(visible.contains(&"Change task"));
        assert!(!visible.contains(&"Choose a task"));
        assert!(!visible.iter().any(|label| label.contains("verified")));

        for key in [egui::Key::Tab, egui::Key::Enter] {
            let _ = frame(
                &mut app,
                vec![egui::Event::Key {
                    key,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
        }
        assert_eq!(app.current(), "Tasks");
        assert_eq!(app.repo, "C:/projects/beta");
        assert_eq!(app.stream_id, "task:fixture-task-42");
    }

    #[test]
    fn trace_column_requires_visible_exact_usable_request_id_and_reclaims_width() {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64();
        let render = |events: Vec<Value>, width: f32| {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.activity_events = events.clone();
            let snapshot = json!({"success":true,"events":events});
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 720.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let _ = render_recent_activity(ui, &app, &snapshot, true);
                },
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let trace_heading = nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Label
                    && node.label().or_else(|| node.value()) == Some("Trace")
            });
            let trace_action = nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label()
                        == Some("Search trace events for request req-exact-activity-fixture")
            });
            let duration_right = nodes.iter().find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Label
                    && node.label().or_else(|| node.value()) == Some("Duration"))
                    .then(|| node.bounds().map(|bounds| bounds.x1))
                    .flatten()
            });
            (trace_heading, trace_action, duration_right)
        };

        let valid = json!({
            "kind":"tool.completed", "action":"run-check", "success":true,
            "duration_ms":42, "created_at":now, "seq":2,
            "request_id":"req-exact-activity-fixture", "request_id_exact":true
        });
        let masked = json!({
            "kind":"tool.completed", "action":"run-check", "success":true,
            "duration_ms":42, "created_at":now, "seq":1,
            "request_id":"<redacted>", "request_id_exact":true
        });

        let (has_trace, has_action, duration_with_trace) = render(vec![valid.clone()], 800.0);
        assert!(has_trace && has_action);
        let (has_trace, has_action, duration_without_trace) = render(vec![masked.clone()], 800.0);
        assert!(!has_trace && !has_action);
        assert!(duration_without_trace > duration_with_trace);

        let (has_trace, has_action, _) = render(vec![valid], 390.0);
        assert!(!has_trace && has_action, "compact row keeps exact trace action");
        let (has_trace, has_action, _) = render(vec![masked], 390.0);
        assert!(!has_trace && !has_action, "compact row hides unusable trace action");
    }

    #[test]
    fn populated_recent_activity_is_accessible_at_800_and_1200_px_with_larger_text() {
        for width in [650.0, 696.0, 800.0, 1200.0] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            for theme in [egui::Theme::Light, egui::Theme::Dark] {
                ctx.style_mut_of(theme, |style| {
                    for font in style.text_styles.values_mut() {
                        font.size *= 1.25;
                    }
                });
            }
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = crate::settings::Locale::English;
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_secs_f64();
            let long_agent = "worker-alpha-with-a-very-long-agent-name-that-must-not-hide-the-trace-action";
            let snapshot = json!({
                "success": true,
                "events": [{
                    "kind": "tool.completed",
                    "agent": long_agent,
                    "action": "run-check",
                    "success": true,
                    "duration_ms": 42,
                    "created_at": now,
                    "request_id": "req-exact-activity-fixture",
                    "request_id_exact": true,
                    "seq": 50
                }]
            });
            app.activity_events = snapshot["events"].as_array().unwrap().clone();
            let mut table_layout = false;

            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 720.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    table_layout = ui.available_width() >= 650.0;
                    let _ = render_recent_activity(ui, &app, &snapshot, true);
                },
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let visible: Vec<String> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect();

            if table_layout {
                for label in ["Activity / action", "Result", "Duration", "Trace"] {
                    let heading_bounds = nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Label
                                && node.label().or_else(|| node.value()) == Some(label)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .unwrap_or_else(|| panic!("{width}px table should expose its {label:?} heading"));
                    let row_text_bounds = nodes
                        .iter()
                        .find(|(_, node)| {
                            node.label().or_else(|| node.value()) == Some("run-check")
                        })
                        .and_then(|(_, node)| node.bounds())
                        .unwrap_or_else(|| panic!("{width}px table should expose row action text"));
                    assert!(
                        heading_bounds.y1 <= row_text_bounds.y0,
                        "{width}px {label:?} heading should precede row text: {heading_bounds:?} / {row_text_bounds:?}"
                    );
                }
            }
            for label in ["Successful", "42 ms"] {
                assert!(
                    visible.iter().any(|value| value == label),
                    "{width}px populated row should expose {label:?}"
                );
            }
            assert!(
                visible.iter().any(|value| value == "run-check" || value.contains("run-check")),
                "{width}px populated row should expose the action in its row text"
            );
            assert!(
                visible.iter().any(|value| value == long_agent || value.contains(long_agent)),
                "{width}px populated row should expose the complete agent name in its row text"
            );
            assert!(
                visible.iter().any(|value| value == "Older events"),
                "{width}px Activity should expose the older events control"
            );
            let count_bounds = nodes.iter().find_map(|(_, node)| {
                node.label()
                    .or_else(|| node.value())
                    .is_some_and(|text| text.contains("Showing 1 of 1"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("visible loaded event count");
            let older_bounds = nodes.iter().find_map(|(_, node)| {
                (node.label() == Some("Older events")).then(|| node.bounds()).flatten()
            })
            .expect("visible Older events control");
            assert!(
                (count_bounds.y0 - older_bounds.y0).abs() < 30.0,
                "{width}px count and Older events should share a compact row: {count_bounds:?} / {older_bounds:?}"
            );
            let trace_action = nodes.iter().find(|(_, node)| {
                node.role() == egui::Role::Button
                    && node.label()
                        == Some("Search trace events for request req-exact-activity-fixture")
                    && !node.is_disabled()
            });
            let trace_action = trace_action.unwrap_or_else(|| {
                panic!("{width}px populated row should expose an enabled exact trace action")
            });
            let bounds = trace_action.1.bounds().unwrap_or_else(|| {
                panic!("{width}px exact trace action should have visible bounds")
            });
            assert!(
                bounds.x0 >= 0.0
                    && bounds.x1 <= f64::from(width)
                    && bounds.y0 >= 0.0
                    && bounds.y1 <= 720.0,
                "{width}px exact trace action should remain inside the visible window: {bounds:?}"
            );
        }
    }

    #[test]
    fn activity_shows_recorded_model_only_on_inference_rows_in_both_layouts() {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64();
        let model = "qwen2.5-coder:7b-instruct-q4_K_M";
        let snapshot = json!({
            "success": true,
            "events": [
                {
                    "event_type": "inference", "model": model,
                    "action": "delegate:reasoning", "success": true,
                    "created_at": now, "seq": 51
                },
                {
                    "event_type": "tool.completed", "model": "must-not-display",
                    "action": "run-check", "success": true,
                    "created_at": now, "seq": 50
                }
            ]
        });

        for width in [390.0, 800.0] {
            for locale in [crate::settings::Locale::English, crate::settings::Locale::Czech] {
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                app.activity_events = snapshot["events"].as_array().unwrap().clone();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 600.0),
                        )),
                        ..Default::default()
                    },
                    |ui| {
                        let _ = render_recent_activity(ui, &app, &snapshot, true);
                    },
                );
                let accessibility = output.platform_output.accesskit_update.unwrap();
                let visible = accessibility
                    .nodes
                    .iter()
                    .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                    .collect::<Vec<_>>();
                assert!(
                    visible.iter().any(|text| text.contains(model)),
                    "{width}px {locale:?} inference row should expose its recorded model"
                );
                assert!(
                    !visible.iter().any(|text| text.contains("must-not-display")),
                    "{width}px {locale:?} non-inference row must not show a model"
                );
            }
        }
    }

    #[test]
    fn older_events_control_is_localized_in_czech() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::Czech;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64();
        let event = json!({"seq":50,"created_at":now,"kind":"tool.completed"});
        app.activity_events = vec![event.clone()];
        let snapshot = json!({"success":true,"events":[event]});

        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 720.0),
                )),
                ..Default::default()
            },
            |ui| {
                let _ = render_recent_activity(ui, &app, &snapshot, true);
            },
        );
        let labels: Vec<String> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|label| label == "Starší události"));
    }

    #[test]
    fn local_activity_history_limit_is_explained_in_czech() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.locale = crate::settings::Locale::Czech;
        app.activity_older_locally_limited = true;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64();
        let event = json!({"seq":50,"created_at":now,"kind":"tool.completed"});
        app.activity_events = vec![event.clone()];
        let snapshot = json!({"success":true,"events":[event]});

        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 720.0),
                )),
                ..Default::default()
            },
            |ui| {
                let _ = render_recent_activity(ui, &app, &snapshot, true);
            },
        );
        let labels: Vec<String> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|label| {
            label == "Server vrátil starší události, ale místní limit historie je neumožnil uchovat."
        }));
        assert!(!labels.iter().any(|label| label == "Starší události"));
    }

    #[test]
    fn full_local_activity_history_explains_unconfirmed_server_end_in_both_locales() {
        for (locale, expected) in [
            (
                crate::settings::Locale::English,
                "Showing the newest 500 events kept locally. More history may exist on the server.",
            ),
            (
                crate::settings::Locale::Czech,
                "Zobrazeno je nejnovějších 500 místně uchovaných událostí. Na serveru může být k dispozici starší historie.",
            ),
        ] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.activity_events = (1..=500).map(|seq| json!({"seq":seq})).collect();
            let event = json!({"seq":500,"kind":"tool.completed","success":true});
            let snapshot = json!({"success":true,"events":[event]});
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 720.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    let _ = render_recent_activity(ui, &app, &snapshot, true);
                },
            );
            let labels: Vec<_> = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect();
            assert!(labels.iter().any(|label| label == expected));
            assert!(!labels.iter().any(|label| label == "Older events"));
        }
    }
}
