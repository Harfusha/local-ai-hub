use super::super::*;

#[path = "i18n/models.rs"]
mod translations;

#[path = "model_library.rs"]
mod model_library;

#[path = "models/recipe_preprocessing_operator.rs"]
mod recipe_preprocessing_operator;

const WORKSPACE_REVIEW_LABEL: &str = "Review this page";

fn workspace_availability_label(locale: crate::settings::Locale, value: &str) -> &'static str {
    let label = match value {
        "" => "All reported states",
        "available" => "Available",
        "missing" => "Missing",
        "unverified" => "Unverified",
        "unknown" => "Unknown",
        "unregistered" => "Unregistered",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

fn evaluation_cohort_label(locale: crate::settings::Locale, value: &str) -> &'static str {
    let label = match value {
        "hub_on" => "Hub on",
        "hub_off" => "Hub off",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

#[cfg(test)]
fn ollama_inventory_status(snapshot: Option<&Value>) -> &'static str {
    ollama_inventory_status_for(crate::settings::Locale::English, snapshot)
}

fn ollama_inventory_requires_refresh(data: &Value) -> bool {
    data["snapshot_stale"] == true
        || data["snapshot_cached"] == true
        || data["snapshot_warming"] == true
        || data["outcome_unknown"] == true
}

fn ollama_inventory_is_current(data: &Value) -> bool {
    data["success"] == true && !ollama_inventory_requires_refresh(data) && data["models"].is_array()
}

fn ollama_inventory_status_for(
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
) -> &'static str {
    match snapshot {
        None => translations::text(
            locale,
            "Model inventory has not been loaded. Refresh to check installed models.",
        ),
        Some(data) if ollama_inventory_requires_refresh(data) => translations::text(
            locale,
            "The Ollama model list is out of date. Refresh to load current data.",
        ),
        Some(data) if data["success"] != true => translations::text(
            locale,
            "Model inventory is unavailable. Check the Hub and Ollama connection, then refresh.",
        ),
        Some(data) => match data["models"].as_array() {
            Some(models) if models.is_empty() => {
                translations::text(locale, "No models are installed in Ollama.")
            }
            Some(_) => translations::text(
                locale,
                "Installed-model inventory loaded. Configured routes do not confirm availability.",
            ),
            None => translations::text(
                locale,
                "Installed-model inventory is unknown. Refresh to retrieve model data.",
            ),
        },
    }
}

fn evaluation_result_select(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    label: &'static str,
    value: &mut Option<bool>,
) {
    egui::ComboBox::from_label(translations::text(locale, label))
        .selected_text(match *value {
            None => translations::text(locale, "Not reported"),
            Some(true) => translations::text(locale, "Passed"),
            Some(false) => translations::text(locale, "Failed"),
        })
        .show_ui(ui, |ui| {
            ui.selectable_value(value, None, translations::text(locale, "Not reported"));
            ui.selectable_value(value, Some(true), translations::text(locale, "Passed"));
            ui.selectable_value(value, Some(false), translations::text(locale, "Failed"));
        });
}

fn workspace_matches(item: &Value, availability: &str) -> bool {
    availability.trim().is_empty() || workspace_status(item) == availability
}

fn workspace_response_matches_query(data: &Value, query: &str) -> bool {
    data["query"].as_str().unwrap_or("").trim() == query.trim()
}

fn workspace_status(item: &Value) -> &'static str {
    if item["root"].as_str().is_none() {
        match item["registration_status"].as_str() {
            Some("unregistered") => return "unregistered",
            Some("unknown") => return "unknown",
            _ => {}
        }
    }
    crate::records::workspace_availability(item)
}

#[cfg(test)]
fn workspace_root_label(item: &Value) -> &str {
    item["root"]
        .as_str()
        .unwrap_or(match item["registration_status"].as_str() {
            Some("unregistered") => "Unregistered project (RAG index only)",
            Some("unknown") => "Project root unknown",
            _ => "Root not reported",
        })
}

fn workspace_root_label_for(
    locale: crate::settings::Locale,
    item: &Value,
) -> std::borrow::Cow<'_, str> {
    match item["root"].as_str() {
        Some(root) => std::borrow::Cow::Borrowed(root),
        None => {
            let label = match item["registration_status"].as_str() {
                Some("unregistered") => "Unregistered project (RAG index only)",
                Some("unknown") => "Project root unknown",
                _ => "Root not reported",
            };
            std::borrow::Cow::Borrowed(translations::text(locale, label))
        }
    }
}

fn workspace_path_preview(root: &str) -> String {
    let separator = root
        .rfind(['/', '\\'])
        .map(|index| &root[index..index + 1])
        .unwrap_or("\\");
    let mut parts = root
        .split(['/', '\\'])
        .filter(|part| !part.is_empty())
        .rev()
        .take(2)
        .collect::<Vec<_>>();
    parts.reverse();
    if parts.is_empty() {
        root.to_owned()
    } else {
        format!("…{separator}{}", parts.join(separator))
    }
}

fn workspace_root_text(ui: &mut egui::Ui, root: &str) {
    let preview = workspace_path_preview(root);
    ui.add(egui::Label::new(egui::RichText::new(preview).small()).truncate())
        .on_hover_text(root)
        .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, root));
}

fn workspace_title_text(ui: &mut egui::Ui, title: &str, exact_root: &str) {
    let accessible = if title == exact_root {
        title.to_owned()
    } else {
        format!("{title} · {exact_root}")
    };
    ui.add(egui::Label::new(egui::RichText::new(title).strong()).truncate())
        .on_hover_text(&accessible)
        .widget_info(|| {
            egui::WidgetInfo::labeled(egui::Role::Label, true, accessible.clone())
        });
}

fn workspace_offsets(data: &Value, offset: usize, returned: usize) -> (usize, Option<usize>) {
    let step = data["limit"].as_u64().filter(|n| *n > 0).unwrap_or(100) as usize;
    let previous = offset.saturating_sub(step);
    let end = offset.saturating_add(returned);
    let total = data["total"].as_u64().map(|n| n as usize);
    let more = total.map_or(data["has_more"] == true, |n| end < n);
    (previous, (more && end > offset).then_some(end))
}

fn workspace_verification_time(item: &Value) -> Option<String> {
    ["last_verified_at", "verified_at", "verifiedAt"]
        .iter()
        .map(|key| &item[*key])
        .find(|value| !value.is_null() && value.as_str().is_none_or(|s| !s.trim().is_empty()))
        .map(crate::records::display)
}

fn workspace_display_names(rows: &[&Value], locale: crate::settings::Locale) -> Vec<String> {
    let names = rows.iter().map(|item| {
        item["project"].as_str().filter(|name| !name.trim().is_empty())
    }).collect::<Vec<_>>();
    rows.iter().enumerate().map(|(index, item)| {
        let Some(name) = names[index] else {
            return workspace_root_label_for(locale, item).into_owned();
        };
        let duplicates = names.iter().enumerate().filter(|(_, other)| **other == Some(name)).count();
        if duplicates < 2 {
            return name.to_owned();
        }
        let root = item["root"].as_str().unwrap_or_default();
        let parts = root
            .split(|ch| ch == '/' || ch == '\\')
            .filter(|part| !part.is_empty())
            .collect::<Vec<_>>();
        for count in 1..=parts.len() {
            let suffix = parts[parts.len() - count..].join("/");
            let conflicts = rows.iter().enumerate().any(|(other_index, other)| {
                other_index != index && names[other_index] == Some(name)
                    && other["root"].as_str().is_some_and(|other_root| {
                        let other_parts = other_root
                            .split(|ch| ch == '/' || ch == '\\')
                            .filter(|part| !part.is_empty())
                            .collect::<Vec<_>>();
                        other_parts.len() >= count && other_parts[other_parts.len() - count..].join("/") == suffix
                    })
            });
            if !conflicts {
                return format!("{name} · …/{suffix}");
            }
        }
        format!("{name} · {root}")
    }).collect()
}

fn workspace_preprocessing_status(locale: crate::settings::Locale, item: &Value) -> Option<String> {
    let status = item["preprocessing"]["status"].as_str().filter(|s| !s.trim().is_empty())?;
    let label = match status {
        "complete" | "completed" => translations::text(locale, "Ready"),
        "running" => translations::text(locale, "Running"),
        "waiting" => translations::text(locale, "Waiting"),
        "queued" => translations::text(locale, "Queued"),
        "paused" => translations::text(locale, "Paused"),
        "error" | "failed" => translations::text(locale, "Needs attention"),
        _ => status,
    };
    Some(format!("{} · {label}", translations::text(locale, "Recorded preprocessing")))
}

fn workspace_inventory_rows(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    rows: &[&Value],
    show_verification_column: bool,
) -> Option<String> {
    let mut open_project = None;
    let tr = |key| translations::text(locale, key);
    let width = ui.available_width();
    let compact = width < 590.0;
    let columns = if show_verification_column { 6.0 } else { 5.0 };
    let weight = if show_verification_column { 100.0 } else { 82.0 };
    let unit = (width - (columns - 1.0) * ui.spacing().item_spacing.x - 2.0) / weight;
    let widths = [30.0, 15.0, 18.0, 21.0, 8.0, 8.0];
    let button_width = ui.painter().layout_no_wrap(
        tr("Details").to_owned(),
        egui::TextStyle::Button.resolve(ui.style()),
        ui.visuals().text_color(),
    ).size().x + 2.0 * ui.spacing().button_padding.x;
    let title_width = (unit * widths[0] - button_width.ceil()
        - ui.spacing().item_spacing.x - 2.0).max(20.0);
    ui.spacing_mut().item_spacing.y = 3.0;
    let headings = [
        "Workspace",
        "Root availability",
        "Last verification",
        "Index status",
        "Files",
        "Chunks",
    ];
    let cell = |ui: &mut egui::Ui, col: usize, text: &str, header: bool| {
        ui.allocate_ui_with_layout(
            egui::vec2(unit * widths[col], 20.0),
            egui::Layout::top_down(egui::Align::Min),
            |ui| {
                ui.set_width(unit * widths[col]);
                let mut label = egui::RichText::new(text);
                if header || col == 0 {
                    label = label.strong();
                }
                if header {
                    label = label.small();
                }
                // The recorded preprocessing state follows its source label.
                // Keep both visible even when the translated label fills the cell.
                let label = egui::Label::new(label);
                let label = if col == 3 && !header { label.wrap() } else { label.truncate() };
                let response = ui.add(label).on_hover_text(text);
                response.widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::Label, true, text)
                });
            },
        );
    };
    if !compact {
        ui.horizontal_top(|ui| {
            for (col, key) in headings
                .iter()
                .enumerate()
                .filter(|(col, _)| show_verification_column || *col != 2)
            {
                cell(ui, col, tr(key), true);
            }
        });
    }
    let titles = workspace_display_names(rows, locale);
    for (row_index, item) in rows.iter().enumerate() {
        let path = workspace_root_label_for(locale, item);
        let reported_root = item["root"]
            .as_str()
            .filter(|root| !root.trim().is_empty());
        let title = titles[row_index].as_str();
        let status = workspace_availability_label(locale, workspace_status(item));
        let verified = workspace_verification_time(item)
            .unwrap_or_else(|| tr("Not reported").into());
        let state = match item["status"].as_str().or_else(|| item["state"].as_str()) {
            Some("ready") => tr("Ready"),
            Some("indexed") => tr("Indexed"),
            Some("indexing") => tr("Indexing"),
            Some("failed") => tr("Failed"),
            Some(s) if !s.trim().is_empty() => s,
            _ => "",
        };
        let state = if state.is_empty() {
            workspace_preprocessing_status(locale, item).unwrap_or_else(|| tr("Not reported").into())
        } else {
            state.to_owned()
        };
        let count = |value: &Value| {
            value
                .as_u64()
                .map(|n| n.to_string())
                .unwrap_or_else(|| tr("Unknown").into())
        };
        let files = count(item.get("files").unwrap_or(&item["documents"]));
        let chunks = count(&item["chunks"]);
        let values = [title, status, &verified, &state, &files, &chunks];
        ui.separator();
        if compact {
            ui.horizontal(|ui| {
                workspace_title_text(ui, title, reported_root.unwrap_or(&path));
                if workspace_details_menu(
                    ui,
                    locale,
                    item,
                    &path,
                    &verified,
                    show_verification_column,
                ) {
                    open_project = reported_root.map(str::to_owned);
                }
            });
            if let Some(root) = reported_root {
                workspace_root_text(ui, root);
            }
            ui.horizontal_wrapped(|ui| {
                for col in 1..values.len() {
                    if col == 2 && !show_verification_column {
                        continue;
                    }
                    ui.label(format!("{} · {}", tr(headings[col]), values[col]));
                }
            });
        } else {
            ui.horizontal(|ui| {
                for (col, value) in values
                    .iter()
                    .enumerate()
                    .filter(|(col, _)| show_verification_column || *col != 2)
                {
                    if col == 0 {
                        ui.allocate_ui_with_layout(
                            egui::vec2(unit * widths[col], 20.0),
                            egui::Layout::top_down(egui::Align::Min),
                            |ui| {
                                ui.set_width(unit * widths[col]);
                                ui.horizontal(|ui| {
                                    ui.allocate_ui_with_layout(
                                        egui::vec2(title_width, 20.0),
                                        egui::Layout::top_down(egui::Align::Min),
                                        |ui| {
                                            ui.set_width(title_width);
                                            workspace_title_text(ui, *value, reported_root.unwrap_or(&path));
                                        },
                                    );
                                    if workspace_details_menu(
                                        ui,
                                        locale,
                                        item,
                                        &path,
                                        &verified,
                                        show_verification_column,
                                    ) {
                                        open_project = reported_root.map(str::to_owned);
                                    }
                                });
                            },
                        );
                    } else {
                        cell(ui, col, value, false);
                    }
                }
            });
        }
    }
    open_project
}

fn workspace_details_menu(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    item: &Value,
    path: &str,
    verified: &str,
    show_verification: bool,
) -> bool {
    let tr = |key| translations::text(locale, key);
    let model = item["embedding_model"]
        .as_str()
        .or_else(|| item["model"].as_str());
    let row_id = item["root"]
        .as_str()
        .or_else(|| item["workspace"].as_str())
        .unwrap_or(path);
    let mut open_project = false;
    ui.push_id(("rag_workspace_details", row_id), |ui| {
        let response = ui.menu_button(tr("Details"), |ui| {
            ui.label(format!("{}: {}", tr("Project path"), path));
            ui.label(format!(
                "{}: {}",
                tr("Embedding model"),
                model.unwrap_or(tr("Not reported"))
            ));
            if let Some(status) = workspace_preprocessing_status(locale, item) {
                ui.label(status);
                if let Some(phase) = item["preprocessing"]["phase"].as_str() {
                    ui.label(format!("{}: {phase}", tr("Phase")));
                }
            }
            if show_verification {
                ui.label(format!("{}: {}", tr("Last verification"), verified));
            }
            if workspace_project_index_root(item).is_some()
                && ui.button(tr("Open project index")).clicked()
            {
                open_project = true;
                ui.close();
            }
        });
        response.response.widget_info(|| {
            egui::WidgetInfo::labeled(egui::Role::Button, true, tr("Details"))
        });
    });
    open_project
}

fn workspace_project_index_root(item: &Value) -> Option<&str> {
    item["root"].as_str()
        .filter(|root| !root.trim().is_empty() && item["root_available"] == true)
}

fn workspace_inventory_state(snapshot: Option<&Value>) -> &'static str {
    match snapshot {
        None => "not_loaded",
        Some(data) if data["success"] == false => "unavailable",
        Some(data) if data["success"] == true && data["workspaces"].is_array() => "loaded",
        Some(_) => "unknown",
    }
}

fn workspace_page_bounds(offset: usize, returned: usize, total: usize) -> (usize, usize) {
    if returned == 0 || total == 0 || offset >= total {
        (0, 0)
    } else {
        (offset + 1, (offset + returned).min(total))
    }
}

#[cfg(test)]
fn model_overview_metric(snapshot: Option<&Value>, path: &str) -> String {
    model_overview_metric_for(crate::settings::Locale::English, snapshot, path)
}

fn observed_model_count(snapshot: Option<&Value>, path: &str) -> Option<u64> {
    snapshot
        .filter(|snapshot| {
            snapshot["success"] != false
                && snapshot["outcome_unknown"] != true
                && snapshot["snapshot_warming"] != true
        })
        .and_then(|snapshot| {
            let (component_name, dependency_name) = match path.split('/').nth(1)? {
                "scheduler" => ("scheduler", "scheduler"),
                "observability" => ("observability", "telemetry.summary"),
                _ => return None,
            };
            let component = snapshot.get(component_name)?;
            let dependency = &snapshot["dependency_status"][dependency_name];
            if component["success"] == false
                || component["enabled"] == false
                || component["degraded"] == true
                || dependency["success"] == false
                || dependency["enabled"] == false
                || dependency["degraded"] == true
            {
                return None;
            }

            let reported = snapshot.pointer(path).and_then(Value::as_u64);
            reported.or_else(|| {
                if path == "/scheduler/pending_jobs_total" {
                    component["queued"].as_u64().or_else(|| {
                        let jobs = component["pending_jobs"].as_array()?;
                        (component["pending_jobs_truncated"] != true && component["has_more"] != true)
                            .then_some(jobs.len() as u64)
                    })
                } else {
                    None
                }
            })
        })
}

#[cfg(test)]
fn model_overview_metric_for(
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
    path: &str,
) -> String {
    observed_model_count(snapshot, path)
        .map_or_else(
            || translations::text(locale, "Not reported").into(),
            |value| value.to_string(),
        )
}

fn model_use_telemetry(snapshot: Option<&Value>) -> Option<&Value> {
    let snapshot = snapshot?;
    let dependency = &snapshot["dependency_status"]["telemetry.summary"];
    let observability = &snapshot["observability"];
    if snapshot["success"] == false
        || snapshot["snapshot_stale"] == true
        || snapshot["snapshot_cached"] == true
        || snapshot["outcome_unknown"] == true
        || snapshot["snapshot_warming"] == true
        || snapshot["hub_online"] == false
        || dependency["degraded"] == true
        || dependency["stale"] == true
        || snapshot["summary_cache_stale"] == true
        || observability["data_available"] != true
        || observability["stale"] == true
        || observability["summary_cache_stale"] == true
    {
        return None;
    }
    snapshot
        .get("observability")
        .filter(|value| value.is_object() && value["success"] != false)
        .filter(|value| value["enabled"] != false)
}

fn activity_period(locale: crate::settings::Locale, period: &str) -> &'static str {
    translations::text(locale, match period {
        "process" => "Since restart",
        "window" => "Last 30 days",
        _ => "Period not reported",
    })
}

fn model_activity_rows<'a>(telemetry: &'a Value, period: &str) -> Option<&'a [Value]> {
    if !matches!(period, "process" | "window") || telemetry["scope"].as_str() != Some(period) {
        return None;
    }
    let rows = telemetry["by_model"].as_array()?;
    let has_attempts = rows.iter().any(|row| attempt_count(row).is_some());
    if telemetry["inference_events"].as_u64() == Some(0) && !has_attempts {
        return Some(&[]);
    }
    Some(rows.as_slice())
}

fn attempt_count(row: &Value) -> Option<u64> {
    (row["inference_attempts_status"].as_str() == Some("observed"))
        .then(|| row["inference_attempts"].as_u64().filter(|count| *count > 0))
        .flatten()
}

fn attempt_time(row: &Value) -> Option<f64> {
    attempt_count(row)?;
    row["last_attempt_at"].as_f64().filter(|time| time.is_finite() && *time > 0.0)
}

fn activity_time(row: &Value) -> Option<f64> {
    if attempt_count(row).is_some() {
        attempt_time(row)
    } else {
        event_time(row)
    }
}

fn exact_model_activity<'a>(rows: &'a [Value], exact_tag: &str, inference_events: Option<u64>) -> Option<&'a Value> {
    rows.iter().find(|row| {
        row["model"].as_str() == Some(exact_tag)
            && (attempt_count(row).is_some()
                || (inference_events != Some(0) && row["calls"].as_u64().is_some_and(|count| count > 0)))
    })
}

fn recent_model_activity(rows: &[Value], inference_events: Option<u64>) -> Vec<&Value> {
    let mut measured: Vec<_> = rows.iter().filter(|row| {
        row["model"].as_str().is_some_and(|name| !name.trim().is_empty())
            && (attempt_count(row).is_some()
                || (inference_events != Some(0) && row["calls"].as_u64().is_some_and(|count| count > 0)))
    }).collect();
    measured.sort_by(|a, b| {
        attempt_count(b).is_some().cmp(&attempt_count(a).is_some())
            .then_with(|| activity_time(b).unwrap_or_default().total_cmp(&activity_time(a).unwrap_or_default()))
    });
    measured
}

fn event_time(row: &Value) -> Option<f64> {
    row["calls"].as_u64().filter(|n| *n > 0)?;
    row["last_used_at"].as_f64().filter(|n| n.is_finite() && *n > 0.0)
}

fn model_event_line(locale: crate::settings::Locale, row: &Value) -> String {
    let calls = row["calls"].as_u64();
    let mut parts = Vec::new();
    if let Some(count) = calls {
        parts.push(format!("{} {count}", translations::text(locale, "Events")));
    }
    if let Some(failed) = row["failures"].as_u64().filter(|n| calls.is_some_and(|total| *n <= total)) {
        parts.push(format!("{} {failed}", translations::text(locale, "Failures")));
    }
    if let Some(timestamp) = event_time(row) {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
            .ok().map(|duration| duration.as_secs_f64());
        if let Some(when) = records::localized_relative_time(locale, "last_used_at", &Value::from(timestamp), now) {
            parts.push(format!("{} · {when}", translations::text(locale, "Last event")));
        }
    }
    parts.join("   ")
}

fn model_attempt_line(locale: crate::settings::Locale, row: &Value) -> String {
    let mut parts = vec![format!("{} {}", translations::text(locale, "Attempts"), attempt_count(row).unwrap_or_default())];
    let result = match row["last_attempt_success"].as_bool() {
        Some(true) => translations::text(locale, "Succeeded"),
        Some(false) => translations::text(locale, "Failed"),
        None => translations::text(locale, "Result unknown"),
    };
    parts.push(result.into());
    if let Some(timestamp) = attempt_time(row) {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
            .ok().map(|duration| duration.as_secs_f64());
        if let Some(when) = records::localized_relative_time(locale, "last_used_at", &Value::from(timestamp), now) {
            parts.push(format!("{} · {when}", translations::text(locale, "Last attempt")));
        }
    }
    parts.join("   ")
}

fn model_use_preview(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
    period: &str,
) {
    let telemetry = model_use_telemetry(snapshot);
    let t = |key| translations::text(locale, key);
    theme::card(ui).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(t("Recorded activity"), 16.0));
            ui.small(activity_period(locale, period));
        });
        let Some(rows) = telemetry.and_then(|obs| model_activity_rows(obs, period)) else {
            ui.small(t("Model-use data unavailable in this snapshot."));
            return;
        };
        let measured = recent_model_activity(rows, telemetry.and_then(|obs| obs["inference_events"].as_u64()));
        if measured.is_empty() {
            ui.small(if telemetry.is_some_and(|obs| obs["inference_events"] == 0) {
                t("No recorded inference")
            } else {
                t("Model-use data unavailable in this snapshot.")
            });
            return;
        }
        for row in measured.iter().take(3) {
            ui.horizontal_wrapped(|ui| {
                ui.strong(row["model"].as_str().unwrap_or_default());
                ui.small(if attempt_count(row).is_some() {
                    model_attempt_line(locale, row)
                } else {
                    model_event_line(locale, row)
                });
            });
        }
        ui.small(t("Events may include cached or shared results."));
    });
}

fn loaded_models_preview(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
    last_known: bool,
    missing_snapshot_message: &'static str,
) {
    let t = |key| translations::text(locale, key);
    theme::card(ui).show(ui, |ui| {
        ui.label(theme::title(t("Loaded models"), 16.0));
        let Some(snapshot) = snapshot else {
            ui.small(t(missing_snapshot_message));
            return;
        };
        if last_known {
            ui.small(t("Last known from Loaded models"));
        }
        let inventory = snapshot.get("overview_resident_models").unwrap_or(snapshot);
        let dependency = &snapshot["dependency_status"]["runtime.loaded_model_details"];
        let stale = snapshot["snapshot_stale"] == true
            || snapshot["snapshot_cached"] == true
            || snapshot["snapshot_warming"] == true
            || snapshot["hub_online"] == false
            || snapshot["loaded_model_inventory_stale"] == true
            || inventory["snapshot_stale"] == true
            || inventory["loaded_model_inventory_stale"] == true
            || inventory["stale"] == true
            || dependency["stale"] == true;
        let resident_state = crate::summary::resident_inventory(inventory);
        let partial = resident_state == "Partial";
        if snapshot["success"] == false || inventory["success"] == false
            || snapshot["outcome_unknown"] == true || inventory["outcome_unknown"] == true
            || inventory["degraded"] == true || dependency["degraded"] == true
            || stale || resident_state == "Stale"
            || (!partial && (inventory["loaded_models_available"] == false
                || inventory["model_inventory_available"] == false
                || inventory["loaded_model_inventory_partial"] == true))
        {
            ui.small(t("Loaded model inventory is unavailable or stale."));
            return;
        }
        if resident_state == "Unknown" {
            ui.small(t(if inventory.get("loaded_models").is_some() || inventory.get("loaded_model_details").is_some() {
                "Loaded model inventory is unavailable or stale."
            } else {
                "Loaded model inventory is not included in this snapshot."
            }));
            return;
        }
        // Partial producer receipts prove only the confirmed detail rows. The
        // absent remainder of the runtime inventory is not a measured zero.
        let names = if partial {
            Vec::new()
        } else {
            inventory["loaded_models"].as_array().into_iter().flatten()
                .filter_map(Value::as_str).filter(|name| !name.trim().is_empty())
                .collect::<Vec<_>>()
        };
        let names = if names.is_empty() {
            inventory["loaded_model_details"].as_array().into_iter().flatten()
                .filter_map(|row| row["name"].as_str()).filter(|name| !name.trim().is_empty())
                .collect::<Vec<_>>()
        } else { names };
        if partial {
            ui.small(t("Some runtimes could not be checked. Showing confirmed loaded models."));
            if names.is_empty() {
                ui.small(t("No confirmed loaded models reported."));
                return;
            }
        }
        if names.is_empty() {
            if resident_state == "None loaded" {
                ui.small(t("None loaded"));
            } else {
                ui.small(t("Loaded model inventory is not included in this snapshot."));
            }
        } else {
            let count = names.len();
            let details = inventory["loaded_model_details"]
                .as_array()
                .into_iter()
                .flatten()
                .take(3)
                .collect::<Vec<_>>();
            let detail_count = details.len();
            if details.is_empty() {
                for name in names.iter().take(3) { ui.label(*name); }
                if count > 3 {
                    ui.small(format!("+{}", count - 3));
                }
                ui.small(t("Runner details are not reported in this snapshot."));
            }
            for row in details {
                let name = row["name"].as_str().unwrap_or_default();
                if name.is_empty() {
                    continue;
                }
                ui.separator();
                ui.strong(name);
                for (label, value) in loaded_model_runtime_fields(locale, row) {
                    ui.horizontal_wrapped(|ui| {
                        ui.small(t(label));
                        ui.label(value);
                    });
                }
            }
            if detail_count > 0 && count > detail_count {
                ui.small(format!("+{}", count - detail_count));
            }
        }
    });
}

fn model_configuration_category(locale: crate::settings::Locale, category: &str) -> &'static str {
    let label = match category {
        "models" => "Model routes",
        "routing" => "Optional routing",
        "ollama" => "Ollama",
        "smart_ollama" => "Smart Ollama",
        "llama_cpp" => "llama.cpp",
        "vision" => "Vision",
        "openvino" => "OpenVINO",
        "model_execution" => "Execution profiles",
        "token_saving" => "Caveman",
        _ => "Other settings",
    };
    translations::text(locale, label)
}

fn is_model_assignment(key: &str) -> bool {
    matches!(key, "models.primary" | "routing.fast_plain_text_model" | "models.background_code" | "models.draft_code" | "models.fast_code"
        | "models.heavy_code" | "models.reasoning" | "models.general" | "models.opencode"
        | "models.vision" | "models.context_relevance_model" | "models.compression_fallback"
        | "models.embedding")
}

fn configuration_display_value<'a>(locale: crate::settings::Locale, key: &str, value: &'a str) -> &'a str {
    use crate::settings::Locale;
    match (locale, value) {
        (Locale::Czech, "not configured") => "Nenastaveno",
        (Locale::English, "not configured") => "Not configured",
        _ if is_model_assignment(key) => value,
        (Locale::Czech, "true") => "Ano",
        (Locale::Czech, "false") => "Ne",
        (Locale::English, "true") => "Yes",
        (Locale::English, "false") => "No",
        _ => value,
    }
}

// One destination can serve several roles. Preserve exact tags, case and order.
// Group after filtering so a search never brings back a nonmatching setting.
fn assignment_groups(entries: &[(String, String)]) -> Vec<(&str, Vec<&str>)> {
    let mut groups: Vec<(&str, Vec<&str>)> = Vec::new();
    for (key, value) in entries {
        if !is_model_assignment(key) { continue; }
        if let Some((_, roles)) = groups.iter_mut().find(|(target, _)| *target == value.as_str()) {
            roles.push(key);
        } else {
            groups.push((value, vec![key]));
        }
    }
    groups
}

/// Compact, grouped settings. All labels and values originate in the redacted
/// configuration allowlist, including the comparison limit for profile bars.
fn render_model_settings(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    category: &str,
    entries: &[(String, String)],
    series: usize,
) {
    let tint = theme::series_color(ui, series);
    theme::card(ui).inner_margin(12).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 5.0;
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(model_configuration_category(locale, category), 17.0));
            theme::badge(ui, &entries.len().to_string(), tint);
        });
        if matches!(category, "models" | "routing") {
            for (target, roles) in assignment_groups(entries) {
                ui.separator();
                let title = configuration_display_value(locale, roles[0], target);
                let color = if target == "not configured" { theme::muted(ui) } else { tint };
                ui.add(egui::Label::new(theme::title(title, 14.0).color(color)).wrap().selectable(true));
                ui.horizontal_wrapped(|ui| {
                    ui.spacing_mut().item_spacing.x = 5.0;
                    for role in roles {
                        theme::badge(ui, &model_configuration_field(locale, role), theme::muted(ui))
                            .on_hover_text(role);
                    }
                });
            }
            if entries.iter().any(|(key, _)| !is_model_assignment(key)) {
                ui.separator();
            }
        }
        let mut previous = String::new();
        for (key, value) in entries {
            if is_model_assignment(key) { continue; }
            let full = model_configuration_field(locale, key);
            let (group, label): (&str, &str) = if category == "model_execution" || key.starts_with("llama_cpp.models.") {
                full.rsplit_once(" · ").unwrap_or(("", &full))
            } else {
                ("", full.as_str())
            };
            if group != previous {
                ui.add_space(4.0);
                ui.separator();
                ui.add(egui::Label::new(theme::title(group, 14.0).color(tint)).wrap());
                previous = group.to_owned();
            }
            let fraction = key.rsplit_once('.').and_then(|(profile, field)| {
                if category != "model_execution" || !matches!(field,
                    "context_tokens" | "large_context_tokens" | "background_context_tokens"
                    | "max_prompt_tokens" | "context_reserve_tokens") {
                    return None;
                }
                let maximum = format!("{profile}.max_context_tokens");
                let limit = entries.iter().find(|(k, _)| k == &maximum)?.1.parse::<u64>().ok()?;
                let count = value.parse::<u64>().ok()?;
                (limit > 0 && count <= limit).then(|| (count as f32 / limit as f32, limit))
            });
            let field = |ui: &mut egui::Ui| {
                ui.add(egui::Label::new(egui::RichText::new(label)
                    .size(12.0).color(theme::muted(ui))).wrap()).on_hover_text(key);
            };
            let setting = |ui: &mut egui::Ui| {
                let displayed = configuration_display_value(locale, key, value);
                if matches!(value.as_str(), "true" | "false") {
                    let color = if value == "true" { theme::accent(ui) } else { theme::muted(ui) };
                    ui.horizontal_wrapped(|ui| {
                        theme::badge(ui, displayed, color).on_hover_text(value);
                    });
                } else {
                    ui.add(egui::Label::new(egui::RichText::new(displayed)
                        .size(14.0).strong()).wrap().selectable(true));
                }
                if let Some((ratio, limit)) = fraction {
                    theme::progress_track(ui, ratio, ui.available_width(), tint)
                        .on_hover_text(format!("{value} / {limit} · {}", translations::text(locale, "Maximum context tokens")));
                }
            };
            if ui.available_width() < 285.0 {
                field(ui);
                setting(ui);
            } else {
                ui.columns(2, |cols| {
                    field(&mut cols[0]);
                    setting(&mut cols[1]);
                });
            }
        }
    });
}

fn model_configuration_field(locale: crate::settings::Locale, key: &str) -> String {
    let parts = key.split('.').collect::<Vec<_>>();
    let field = parts.last().copied().unwrap_or(key);
    let label = match field {
        "primary" => translations::text(locale, "Primary model (foreground default)").to_owned(),
        "fast_plain_text_model" => translations::text(locale, "Optional Fast plain-text model").to_owned(),
        "allow_hf_downloads" => translations::text(locale, "Hugging Face downloads").to_owned(),
        "background_code" => translations::text(locale, "Background code").to_owned(),
        "draft_code" => translations::text(locale, "Draft code").to_owned(),
        "fast_code" => translations::text(locale, "Fast code").to_owned(),
        "heavy_code" => translations::text(locale, "High-complexity code").to_owned(),
        "general" => translations::text(locale, "General model").to_owned(),
        "opencode" => "OpenCode".to_owned(),
        "vision" => translations::text(locale, "Vision").to_owned(),
        "reasoning" | "embedding" => match (locale, field) {
            (crate::settings::Locale::Czech, "reasoning") => "Uvažování",
            (_, "reasoning") => "Reasoning",
            (crate::settings::Locale::Czech, _) => "Vektorizace",
            _ => "Embedding",
        }.to_owned(),
        "context_relevance_model" => translations::text(locale, "Context relevance").to_owned(),
        "compression_fallback" => translations::text(locale, "Compression fallback").to_owned(),
        "embedding_backend" => translations::text(locale, "Embedding backend").to_owned(),
        "embedding_device" => translations::text(locale, "Embedding device").to_owned(),
        "fallback_to_ollama" => translations::text(locale, "Ollama fallback").to_owned(),
        "cloud_fallback_enabled" => translations::text(locale, "Cloud fallback").to_owned(),
        "device_priority" => translations::text(locale, "Device priority").to_owned(),
        "served_model" => translations::text(locale, "Served model").to_owned(),
        "load_mode" => translations::text(locale, "Requested load mode").to_owned(),
        "no_repack" => translations::text(locale, "Disable model repacking").to_owned(),
        "gpu_layers" => translations::text(locale, "GPU layers").to_owned(),
        "n_cpu_moe" => translations::text(locale, "MoE experts on CPU").to_owned(),
        "moe_cache_mib" => translations::text(locale, "MoE cache size").to_owned(),
        "cache_type_k" => translations::text(locale, "KV cache K type").to_owned(),
        "cache_type_v" => translations::text(locale, "KV cache V type").to_owned(),
        "batch_size" => translations::text(locale, "Batch size").to_owned(),
        "ubatch_size" => translations::text(locale, "Microbatch size").to_owned(),
        "mode" => translations::text(locale, "Mode").to_owned(),
        "context_tokens" => translations::text(locale, "Context tokens").to_owned(),
        "large_context_tokens" => translations::text(locale, "Large context tokens").to_owned(),
        "background_context_tokens" => match locale {
            crate::settings::Locale::Czech => "Kontext na pozadí v tokenech".to_owned(),
            crate::settings::Locale::English => "Background context tokens".to_owned(),
        },
        "max_context_tokens" => translations::text(locale, "Maximum context tokens").to_owned(),
        "parallel" => translations::text(locale, "Parallel requests").to_owned(),
        "max_prompt_tokens" => translations::text(locale, "Maximum prompt tokens").to_owned(),
        "context_reserve_tokens" => translations::text(locale, "Reserved context tokens").to_owned(),
        "thinking" => translations::text(locale, "Thinking").to_owned(),
        "reasoning_effort" => translations::text(locale, "Reasoning effort").to_owned(),
        "compress_local_input" => translations::text(locale, "Compact local input").to_owned(),
        "concise_local_output" => translations::text(locale, "Concise local output").to_owned(),
        _ => crate::records::localized_column_label(locale, field),
    };
    if parts.first() == Some(&"model_execution") && parts.len() >= 3 {
        let profile = match parts[1] {
            "background" => translations::text(locale, "Background"),
            "fast" => translations::text(locale, "Fast"),
            "smart" => translations::text(locale, "Smart"),
            "generic" => translations::text(locale, "Generic"),
            "opencode" => translations::text(locale, "Max (OpenCode)"),
            "vision" => translations::text(locale, "Vision"),
            _ => parts[1],
        };
        format!("{profile} · {label}")
    } else if parts.first() == Some(&"token_saving")
        || ((parts.first() == Some(&"models") || parts.first() == Some(&"routing")) && parts.len() == 2) {
        label
    } else if parts.first() == Some(&"llama_cpp") && parts.len() == 2 {
        label
    } else if let Some(model_fields) = key.strip_prefix("llama_cpp.models.") {
        let suffix = format!(".{field}");
        let model = model_fields.strip_suffix(&suffix).unwrap_or(model_fields);
        format!("{model} · {label}")
    } else if parts.len() > 1 {
        let path = parts[..parts.len() - 1].join(" · ");
        format!("{path} · {label}")
    } else {
        label
    }
}

fn reported_model_runtime_value(
    locale: crate::settings::Locale,
    value: &Value,
) -> Option<String> {
    match value {
        Value::String(value) if !value.trim().is_empty() => Some(value.chars().take(2048).collect()),
        Value::Bool(value) => Some(translations::text(locale, if *value { "Yes" } else { "No" }).into()),
        Value::Number(value) => Some(value.to_string()),
        _ => None,
    }
}

fn loaded_model_runtime_fields(
    locale: crate::settings::Locale,
    row: &Value,
) -> Vec<(&'static str, String)> {
    let mut fields = Vec::new();
    for (label, key) in [
        ("Runner", "backend"),
        ("Served model", "served_model"),
        ("Runtime status", "status"),
    ] {
        if row[key].as_str().is_some_and(|value| !value.trim().is_empty()) {
            fields.push((label, row[key].as_str().unwrap_or_default().to_owned()));
        }
    }
    if row["context_length"].as_u64().is_some_and(|value| value > 0) {
        fields.push((
            "Effective context",
            format!("{} tokens", row["context_length"].as_u64().unwrap_or_default()),
        ));
    }
    if row["placement_observed"] == true {
        for (label, key) in [("GPU allocation", "vram_bytes"), ("CPU allocation", "cpu_bytes")] {
            if row[key].as_u64().is_some() {
                fields.push((label, format!("{} bytes", row[key].as_u64().unwrap_or_default())));
            }
        }
    }
    let mut runner_settings_reported = false;
    for (label, key) in [
        ("Runner-reported load mode", "load_mode"),
        ("Runner-reported no-repack", "no_repack"),
        ("Runner-reported GPU layers", "gpu_layers"),
        ("Runner-reported MoE CPU experts", "n_cpu_moe"),
        ("Runner-reported MoE cache", "moe_cache_mib"),
        ("Runner-reported KV cache K", "cache_type_k"),
        ("Runner-reported KV cache V", "cache_type_v"),
        ("Runner-reported batch size", "batch_size"),
        ("Runner-reported microbatch size", "ubatch_size"),
        ("Fallback reason", "fallback_reason"),
    ] {
        if let Some(value) = reported_model_runtime_value(locale, &row[key]) {
            runner_settings_reported |= key != "fallback_reason";
            fields.push((label, value));
        }
    }
    if row["backend"] == "basalt-cuda" {
        let plan = &row["native_plan_settings"];
        if let Some(kv) = plan["kv"].as_str().filter(|value| !value.trim().is_empty()) {
            fields.push(("Native plan KV cache", kv.to_owned()));
            runner_settings_reported = true;
        }
        if let Some(spec) = plan["spec"].as_u64() {
            fields.push(("Native plan speculative tokens", spec.to_string()));
            runner_settings_reported = true;
        }
        for (label, key) in [("Planned GPU memory (estimate)", "gpu_planned_bytes"),
                            ("Host expert weights (planned complement)", "host_expert_planned_bytes")] {
            if let Some(bytes) = plan[key].as_u64() {
                fields.push((label, format!("{:.2} GiB", bytes as f64 / 1024_f64.powi(3))));
                runner_settings_reported = true;
            }
        }
        if row["placement_observed"] != true {
            fields.push(("Current physical memory allocation", translations::text(locale, "Not reported").into()));
        }
    }
    if !runner_settings_reported {
        fields.push((
            "Runner execution settings",
            translations::text(locale, "Not reported").into(),
        ));
    }
    fields
}

impl Desktop {
    pub(crate) fn model_statistics_links(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let mut destination = None;
        ui.horizontal_wrapped(|ui| {
            let library = ui.button(translations::text(self.locale, "Installed models"));
            let focus = ctx.data_mut(|data| data.remove_temp::<(u64, u64)>(
                egui::Id::unique("focus_statistics_library")
            ));
            if focus == Some((self.scope_id, self.view_id)) && self.can_navigate()
                && !ctx.egui_wants_keyboard_input() && !ctx.input(|input| input.pointer.any_pressed()) {
                library.request_focus();
            }
            if library.clicked() {
                destination = view_destination("Model inventory");
            }
            if theme::quiet_button(ui, translations::text(self.locale, "Resident models")).clicked() {
                destination = view_destination("Resident inventory");
            }
        });
        if let Some((page, view)) = destination {
            self.open_destination(ctx, page, view);
            return true;
        }
        false
    }

    pub(super) fn models(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Model inventory" {
            let id = egui::Id::new(("recipe_cpu_preprocessing", &self.scope_id));
            if let Some(payload) = recipe_preprocessing_operator::controls(ui, ctx, self.locale, id) {
                self.submit(ctx, "CPU preprocessing comparison".into(), payload);
            }
        }
        self.model_workspace(ui, ctx);
    }

    fn model_overview(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let mut destination = None;
        ui.horizontal(|ui| {
            if theme::primary_button(ui, translations::text(self.locale, "Installed models"))
                .clicked()
            {
                destination = view_destination("Model inventory");
            }
            ui.add_space(6.0);
            ui.separator();
            ui.add_space(6.0);
            if theme::quiet_button(ui, translations::text(self.locale, "Loaded models"))
                .clicked()
            {
                destination = view_destination("Resident inventory");
            }
        });
        ui.add_space(10.0);
        let snapshot_value = self
            .snapshot
            .clone()
            .filter(|_| {
                self.snapshot_view == "Models & search"
                    && self.response_error.is_none()
                    && self.service != Some(false)
            });
        let snapshot = snapshot_value.as_ref();
        if let Some(training) = snapshot.and_then(|data| data.get("model_training_status")) {
            ui.group(|ui| {
                ui.label(translations::text(self.locale, "Model training"));
                if training["success"] != true {
                    ui.label(translations::text(self.locale, "Not reported"));
                    return;
                }
                let count = |path: &str| training.pointer(path).and_then(Value::as_u64)
                    .map_or_else(|| translations::text(self.locale, "Not reported").to_owned(), |n| n.to_string());
                ui.label(format!("{}: {} · {}: {} · {}: {} · {}: {}",
                    translations::text(self.locale, "Examples"), count("/examples/total"),
                    translations::text(self.locale, "Approved groups"), count("/approved_group_count"),
                    translations::text(self.locale, "Teacher queue"), count("/teacher_queue/total"),
                    translations::text(self.locale, "Training jobs"), count("/training_jobs/open")));
                let job_control_id = egui::Id::new(("training_job_control", &self.scope_id));
                let (mut job_id, mut job_revision, mut job_operation, mut job_confirm) = ui.ctx()
                    .data(|data| data.get_temp::<(String, u64, String, bool)>(job_control_id))
                    .unwrap_or_else(|| (String::new(), 0, "pause".into(), false));
                ui.collapsing("Training job control", |ui| {
                    if let Some(items) = training.pointer("/training_jobs/items").and_then(Value::as_array) {
                        ui.small("Latest 25 training jobs");
                        for item in items {
                            if let (Some(id), Some(revision), Some(state)) = (
                                item["job_id"].as_str(), item["revision"].as_u64(), item["state"].as_str(),
                            ) {
                                let pending = item["control_request"].as_str().unwrap_or("none");
                                if ui.button(format!("{id} · {state} · {revision} · request={pending}")).clicked() {
                                    job_id = id.to_owned();
                                    job_revision = revision;
                                    job_confirm = false;
                                }
                            }
                        }
                    }
                    ui.label(format!("{job_id} · revision {job_revision}"));
                    let previous = job_operation.clone();
                    egui::ComboBox::from_id_salt(job_control_id).selected_text(&job_operation).show_ui(ui, |ui| {
                        for choice in ["pause", "resume", "cancel"] {
                            ui.selectable_value(&mut job_operation, choice.into(), choice);
                        }
                    });
                    if previous != job_operation { job_confirm = false; }
                    ui.checkbox(&mut job_confirm, "Confirm this training job operation");
                    if ui.add_enabled(job_confirm && !job_id.is_empty() && job_revision > 0,
                        egui::Button::new("Apply training job control")).clicked() {
                        job_confirm = false;
                        self.submit(ui.ctx(), "Training job control".into(), request("training_job_control",
                            json!({"confirmed": true, "job_id": job_id, "revision": job_revision,
                                   "operation": job_operation})));
                    }
                });
                ui.ctx().data_mut(|data| data.insert_temp(job_control_id,
                    (job_id, job_revision, job_operation, job_confirm)));
                let control_id = egui::Id::new(("teacher_queue_control", &self.scope_id));
                let (mut queue_id, mut revision, mut operation, mut approve) = ui.ctx()
                    .data(|data| data.get_temp::<(String, String, String, bool)>(control_id))
                    .unwrap_or_else(|| (String::new(), String::new(), "pause".into(), false));
                ui.collapsing("Teacher queue control", |ui| {
                    if let Some(items) = training.pointer("/teacher_queue/items").and_then(Value::as_array) {
                        ui.small("First 25 queue entries");
                        for item in items {
                            if let (Some(id), Some(rev), Some(task), Some(status)) = (
                                item["queue_id"].as_str(), item["revision"].as_u64(),
                                item["task"].as_str(), item["status"].as_str(),
                            ) {
                                if ui.button(format!("{task} · {status} · {id}")).clicked() {
                                    queue_id = id.to_owned();
                                    revision = rev.to_string();
                                    approve = false;
                                }
                            }
                        }
                    }
                    ui.label("Queue ID");
                    let mut changed = ui.text_edit_singleline(&mut queue_id).changed();
                    ui.label("Expected revision");
                    changed |= ui.text_edit_singleline(&mut revision).changed();
                    ui.small("Use the ID and revision from the teacher queue list.");
                    let previous = operation.clone();
                    egui::ComboBox::from_id_salt(control_id).selected_text(&operation).show_ui(ui, |ui| {
                        for choice in ["pause", "resume", "cancel", "requeue"] {
                            ui.selectable_value(&mut operation, choice.into(), choice);
                        }
                    });
                    if changed || previous != operation { approve = false; }
                    ui.checkbox(&mut approve, "Confirm this queue operation");
                    let valid_id = queue_id.len() == 32 && queue_id.bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
                    let rev = revision.parse::<u64>().ok().filter(|n| *n > 0);
                    if ui.add_enabled(approve && valid_id && rev.is_some(),
                        egui::Button::new("Apply teacher queue control")).clicked() {
                        approve = false;
                        self.submit(ui.ctx(), "Teacher queue control".into(), request("training_teacher_control",
                            json!({"confirmed": true, "queue_id": queue_id, "revision": rev, "operation": operation})));
                    }
                });
                ui.ctx().data_mut(|data| data.insert_temp(control_id, (queue_id, revision, operation, approve)));
                let confirmation_id = egui::Id::new(("training_teacher_confirm", &self.scope_id));
                let mut confirmed = ui.ctx().data(|data| data.get_temp::<bool>(confirmation_id)).unwrap_or(false);
                let task_id = confirmation_id.with("task");
                let mut task = ui.ctx().data(|data| data.get_temp::<String>(task_id))
                    .unwrap_or_else(|| "decision".into());
                let previous = task.clone();
                egui::ComboBox::from_id_salt(task_id).selected_text(&task).show_ui(ui, |ui| {
                    for choice in ["decision", "embedding", "preprocessing"] {
                        ui.selectable_value(&mut task, choice.into(), choice);
                    }
                });
                if task != previous { confirmed = false; }
                ui.checkbox(&mut confirmed, translations::text(self.locale, "I authorize one local teacher example"));
                if ui.add_enabled(confirmed, egui::Button::new(translations::text(self.locale, "Schedule local teacher"))).clicked() {
                    confirmed = false;
                    self.submit(ui.ctx(), "Teacher queue".into(), request("training_teacher_schedule",
                        json!({"confirmed": true, "task": task})));
                }
                ui.ctx().data_mut(|data| data.insert_temp(task_id, task));
                ui.ctx().data_mut(|data| data.insert_temp(confirmation_id, confirmed));
                if let Some(roles) = training["model_lifecycle"].as_object() {
                    for (role, lifecycle) in roles {
                        let status = |key: &str| lifecycle[key].as_str().unwrap_or("not_assessed");
                        ui.label(format!("{role} · artifact={} · qualification={} · benchmark={} · hardware={} · activation={}",
                            status("artifact_status"), status("qualification_status"),
                            status("benchmark_status"), status("hardware_compatibility_status"),
                            status("activation_status")));
                    }
                }
            });
        }
        let resident_view = self.view_cache.iter().rev().find(|(scope, view, cache)| {
            *scope == self.scope_id
                && view == "Resident inventory"
                && cache.snapshot_view == "Resident inventory"
        });
        let overview_resident_snapshot = snapshot
            .and_then(|data| data.get("overview_resident_models"))
            .or_else(|| {
                snapshot.filter(|data| {
                    [
                        "loaded_models",
                        "loaded_model_details",
                        "loaded_models_available",
                        "model_inventory_available",
                    ]
                    .iter()
                    .any(|key| data.get(*key).is_some())
                })
            });
        let cached_resident_snapshot = resident_view
            .filter(|(_, _, cache)| {
                self.service != Some(false) && cache.response_error.is_none()
            })
            .and_then(|(_, _, cache)| cache.snapshot.as_ref());
        let used_last_known_inventory =
            overview_resident_snapshot.is_none() && cached_resident_snapshot.is_some();
        let resident_snapshot = overview_resident_snapshot.or(cached_resident_snapshot);
        let missing_inventory_message = if self.service == Some(false) {
            "Loaded model inventory unavailable or stale."
        } else if resident_view
            .is_some_and(|(_, _, cache)| cache.response_error.is_some())
        {
            "Loaded model inventory could not be retrieved. Refresh to retry."
        } else if snapshot.is_some() {
            "Loaded model inventory is not included in this overview snapshot."
        } else {
            "Loaded model inventory has not been loaded yet."
        };
        if self.service == Some(false) {
            if ui.button(translations::text(self.locale, "Check service health")).clicked() {
                destination = view_destination("Runtime health");
            }
        }
        egui::Frame::new()
            .fill(ui.visuals().faint_bg_color)
            .corner_radius(8)
            .inner_margin(10)
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                let running = observed_model_count(snapshot, "/scheduler/inflight");
                let queued = observed_model_count(snapshot, "/scheduler/pending_jobs_total");
                let active = observed_model_count(snapshot, "/observability/active_request_count");
                let total = running.zip(queued)
                    .map(|(r, q)| r as f64 + q as f64)
                    .filter(|sum| *sum > 0.0);
                let items = [
                    ("Active requests", active, 2),
                    ("Running", running, 0),
                    ("Queued", queued, 1),
                ];
                let columns = if ui.available_width() < 360.0 { 1 } else { 3 };
                for row in items.chunks(columns) {
                    ui.columns(columns, |cells| {
                        for (ui, &(label, count, series)) in cells.iter_mut().zip(row) {
                            let label = translations::text(self.locale, label);
                            let value = count.map_or_else(|| "—".into(), |n| n.to_string());
                            let color = if count.is_some() {
                                theme::series_color(ui, series)
                            } else {
                                theme::muted(ui)
                            };
                            let title = format!("{label}: {value}");
                            ui.add(egui::Label::new(theme::title(&title, 16.0).color(color)).wrap())
                                .on_hover_text(translations::text(self.locale, "Refresh to load runtime activity. A dash means the Hub has not reported this value."));
                            // Active HTTP requests aren't part of the scheduler queue.
                            if series != 2 {
                                if let Some((n, sum)) = count.zip(total) {
                                    let fraction = (n as f64 / sum) as f32;
                                    let hint = format!("{title} · {:.1}%", fraction * 100.0);
                                    theme::progress_track(ui, fraction, ui.available_width(), color)
                                        .on_hover_text(hint);
                                }
                            }
                        }
                    });
                }
                ui.horizontal_wrapped(|ui| {
                    ui.small(if snapshot.is_some() { translations::text(self.locale, "Last observed") } else { translations::text(self.locale, "Not loaded") });
                    ui.small(translations::text(self.locale, "Active request count covers the current Hub process."));
                });
            });
        ui.add_space(12.0);
        if ui.available_width() >= 680.0 {
            ui.columns(2, |columns| {
                model_use_preview(&mut columns[0], self.locale, snapshot, &self.metrics_period);
                loaded_models_preview(
                    &mut columns[1],
                    self.locale,
                    resident_snapshot,
                    used_last_known_inventory,
                    missing_inventory_message,
                );
            });
        } else {
            model_use_preview(ui, self.locale, snapshot, &self.metrics_period);
            loaded_models_preview(
                ui,
                self.locale,
                resident_snapshot,
                used_last_known_inventory,
                missing_inventory_message,
            );
        }
        if let Some((page, view)) = destination {
            self.open_destination(ctx, page, view);
        }
    }

    fn model_workspace(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Models & search" {
            self.model_overview(ui, ctx);
            return;
        }
        if matches!(self.current(), "Model inventory" | "Resident inventory") {
            self.model_library(ui, ctx);
            return;
        }
        if self.current() == "Search workspaces" {
            ui.label(translations::text(
                self.locale,
                "This inventory lists RAG workspaces. Projects also includes registered projects without a RAG index.",
            ));
            if ui
                .add_enabled(
                    self.can_navigate(),
                    egui::Button::new(translations::text(self.locale, "Open Projects")),
                )
                .clicked()
            {
                let (page, view) = view_destination("Projects").expect("Projects view");
                self.open_destination(ctx, page, view);
                return;
            }
            let project_search_disabled_reason = if self.repo.trim().is_empty() {
                Some(translations::text(
                    self.locale,
                    "Select a registered project in the toolbar first.",
                ))
            } else if !self.can_navigate() {
                Some(translations::text(
                    self.locale,
                    "Resolve the open prompt before navigating.",
                ))
            } else {
                None
            };
            let can_search_project = project_search_disabled_reason.is_none();
            let search_project = ui
                .horizontal_wrapped(|ui| {
                    let search_project = ui.add_enabled(
                        can_search_project,
                        egui::Button::new(translations::text(
                            self.locale,
                            "Search project knowledge",
                        )),
                    );
                    if let Some(reason) = project_search_disabled_reason {
                        ui.small(reason).widget_info(|| {
                            egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), reason)
                        });
                        search_project.on_disabled_hover_text(reason)
                    } else {
                        search_project
                    }
                })
                .inner;
            if search_project.clicked() {
                let (page, view) = view_destination("Knowledge").expect("Knowledge view");
                self.open_destination(ctx, page, view);
                return;
            }
            let inventory = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Search workspaces")
                .cloned();
            match workspace_inventory_state(inventory.as_ref()) {
                "not_loaded" => {
                    if self.current_read_is_pending() {
                        ui.horizontal(|ui| {
                            ui.spinner();
                            ui.label(translations::text(self.locale, "Loading index inventory…"));
                        });
                    } else {
                        theme::empty_state(
                            ui,
                            translations::text(self.locale, "Index inventory not loaded"),
                            translations::text(
                                self.locale,
                                "Use Refresh to check the Hub’s index inventory.",
                            ),
                        );
                    }
                }
                "unavailable" => {
                    ui.colored_label(
                        ui.visuals().error_fg_color,
                        translations::text(
                            self.locale,
                            "Workspace inventory is unavailable. Check the Hub, then refresh.",
                        ),
                    );
                }
                "unknown" => {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(
                            self.locale,
                            "The Hub returned no workspace list. Check the Hub connection, then refresh.",
                        ),
                    );
                }
                _ => {
                    let data = inventory.as_ref().unwrap();
                    let workspaces = data["workspaces"].as_array().unwrap();
                    let total = data["total"].as_u64().map(|value| value as usize);
                    let page_offset = data["offset"]
                        .as_u64()
                        .map_or(self.workspace_page_offset, |n| n as usize);
                    let page_offset = if total == Some(0) {
                        self.workspace_page_offset = 0;
                        0
                    } else {
                        page_offset
                    };
                    let mut page_label = String::new();
                    if let Some(total) = total {
                        if total > 0 && page_offset >= total {
                            ui.colored_label(
                                ui.visuals().warn_fg_color,
                                translations::text(self.locale, "This page is beyond the current inventory. Use Previous to return."),
                            );
                        } else if !workspaces.is_empty() {
                            let (first, last) =
                                workspace_page_bounds(page_offset, workspaces.len(), total);
                            let range = if first == last {
                                first.to_string()
                            } else {
                                format!("{first}–{last}")
                            };
                            page_label = format!(
                                "{} {range} {} {total}",
                                translations::text(self.locale, "Workspaces"),
                                translations::text(self.locale, "of")
                            );
                        }
                    } else {
                        page_label = format!(
                            "{} {}; {}",
                            workspaces.len(),
                            translations::text(self.locale, "workspaces on this page"),
                            translations::text(self.locale, "total unknown")
                        );
                    }
                    let mut search_requested = false;
                    ui.horizontal_wrapped(|ui| {
                        let label = translations::text(self.locale, "Search all indexes");
                        let search = ui.add(
                            egui::TextEdit::singleline(&mut self.filter)
                                .desired_width(246.0)
                                .hint_text(label),
                        )
                        .on_hover_text(label);
                        if ui.button(label).clicked()
                            || (search.lost_focus()
                                && ui.input(|input| input.key_pressed(egui::Key::Enter)))
                        {
                            search_requested = true;
                        }
                        egui::ComboBox::from_label(translations::text(
                            self.locale,
                            "Project status",
                        ))
                        .selected_text(workspace_availability_label(
                            self.locale,
                            &self.workspace_availability_filter,
                        ))
                        .show_ui(ui, |ui| {
                            for (value, label) in [
                                ("", "All reported states"),
                                ("available", "Available"),
                                ("missing", "Missing"),
                                ("unverified", "Unverified"),
                                ("unknown", "Unknown"),
                                ("unregistered", "Unregistered"),
                            ] {
                                ui.selectable_value(
                                    &mut self.workspace_availability_filter,
                                    value.into(),
                                    translations::text(self.locale, label),
                                );
                            }
                        });
                        if (!self.filter.is_empty()
                            || !self.workspace_availability_filter.is_empty())
                            && ui
                                .button(translations::text(self.locale, "Clear filters"))
                                .clicked()
                        {
                            self.filter.clear();
                            self.workspace_availability_filter.clear();
                            search_requested = true;
                        }
                        if !workspaces.is_empty()
                            && ui
                                .button(translations::text(self.locale, WORKSPACE_REVIEW_LABEL))
                                .clicked()
                        {
                            self.record_detail = crate::records::workspace_review(data);
                        }
                    });
                    if search_requested {
                        self.workspace_page_offset = 0;
                        self.refresh(ctx);
                        return;
                    }
                    if !workspace_response_matches_query(data, &self.filter) {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            translations::text(
                                self.locale,
                                "Search results do not match the current query. Search all indexes to update them.",
                            ),
                        );
                        return;
                    }
                    let rows: Vec<_> = workspaces
                        .iter()
                        .filter(|item| {
                            workspace_matches(item, &self.workspace_availability_filter)
                        })
                        .collect();
                    let show_verification_column = workspaces
                        .iter()
                        .any(|item| workspace_verification_time(item).is_some());
                    if !show_verification_column && !workspaces.is_empty() {
                        ui.small(translations::text(
                            self.locale,
                            "Verification time is not reported for this page.",
                        ));
                    }
                    let (previous, next) = workspace_offsets(data, page_offset, workspaces.len());
                    let mut page_change = None;
                    let idle = !self.current_read_is_pending();
                    ui.horizontal_wrapped(|ui| {
                        if !page_label.is_empty() {
                            ui.label(page_label);
                        }
                        ui.label(format!(
                            "{}/{} {}",
                            rows.len(),
                            workspaces.len(),
                            translations::text(self.locale, "matching on this page")
                        ));
                        if page_offset > 0 || next.is_some() {
                            if ui
                                .add_enabled(
                                    idle && page_offset > 0,
                                    egui::Button::new(translations::text(self.locale, "Previous")),
                                )
                                .clicked()
                            {
                                page_change = Some(previous);
                            }
                            if ui
                                .add_enabled(
                                    idle && next.is_some(),
                                    egui::Button::new(translations::text(self.locale, "Next")),
                                )
                                .clicked()
                            {
                                page_change = next;
                            }
                        }
                    });
                    if rows.is_empty() {
                        ui.label(if total == Some(0) && !self.filter.trim().is_empty() {
                            translations::text(self.locale, "No RAG indexes match this query.")
                        } else if total == Some(0) && workspaces.is_empty() {
                            translations::text(self.locale, "No RAG workspaces are reported.")
                        } else if workspaces.is_empty() {
                            translations::text(self.locale, "No workspaces are returned on this page. Refresh to update the inventory.")
                        } else {
                            translations::text(self.locale, "No workspaces match these filters.")
                        });
                    } else {
                        let open_project = ui.scope(|ui| {
                            workspace_inventory_rows(
                                ui,
                                self.locale,
                                &rows,
                                show_verification_column,
                            )
                        }).inner;
                        if let Some(root) = open_project {
                            self.open_project_view(ctx, root, "Projects");
                        }
                    }
                    if let Some(offset) = page_change {
                        self.workspace_page_offset = offset;
                        self.refresh(ctx);
                    }
                }
            }
            return;
        }
        if self.current() == "Model configuration" {
            ui.small(translations::text(
                self.locale,
                "Read-only snapshot. Values are redacted; change supported settings in Settings.",
            ));
            ui.small(translations::text(
                self.locale,
                "These are configured settings, not proof of an active route, loaded model, or effective context.",
            ));
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Model configuration")
            {
                let entries = crate::records::model_configuration_entries(snapshot);
                if entries.iter().any(|(key, _)| key.starts_with("llama_cpp.models.")) {
                    ui.small(translations::text(
                        self.locale,
                        "llama.cpp model values show configured intent. They do not prove runner load mode, MoE cache, effective context, or placement.",
                    ));
                }
                if entries.is_empty() {
                    if snapshot["success"] == true && snapshot["config"].is_object() {
                        theme::empty_state(
                            ui,
                            translations::text(self.locale, "No model configuration values reported"),
                            translations::text(self.locale, "The Hub returned configuration, but no displayable model settings were present."),
                        );
                    } else {
                        theme::empty_state(
                            ui,
                            translations::text(self.locale, "Model configuration unavailable"),
                            translations::text(
                                self.locale,
                                "Refresh to try loading the current configuration.",
                            ),
                        );
                    }
                } else {
                    let search_id = egui::Id::unique(("configuration_search", self.scope_id));
                    let mut query = ui.data(|data| data.get_temp::<String>(search_id)).unwrap_or_default();
                    let t = |key| translations::text(self.locale, key);
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(t("Find setting"));
                        let input = ui.add(egui::TextEdit::singleline(&mut query)
                            .desired_width(ui.available_width().min(300.0))
                            .hint_text(t("Model, profile or value…"))).labelled_by(label.id);
                        if self.can_edit_context() && ui.input_mut(|i| i.consume_key(egui::Modifiers::COMMAND, egui::Key::F)) {
                            input.request_focus();
                        }
                        if !query.is_empty() && ui.button(t("Clear filters")).clicked() {
                            query.clear();
                            input.request_focus();
                        }
                    });
                    ui.data_mut(|data| {
                        if data.get_temp::<String>(search_id).as_deref() != Some(query.as_str()) {
                            data.remove::<String>(search_id.with("category"));
                        }
                        data.insert_temp(search_id, query.clone());
                    });
                    let term = query.trim().to_lowercase();
                    let mut groups =
                        std::collections::BTreeMap::<String, Vec<(String, String)>>::new();
                    for (key, value) in entries {
                        let category = key.split('.').next().unwrap_or("Models").to_owned();
                        let label = model_configuration_field(self.locale, &key);
                        if term.is_empty() || [key.as_str(), &value, &label,
                            configuration_display_value(self.locale, &key, &value),
                            model_configuration_category(self.locale, &category)]
                            .iter().any(|part| part.to_lowercase().contains(&term)) {
                            groups.entry(category).or_default().push((key, value));
                        }
                    }
                    if groups.is_empty() {
                        theme::empty_state(ui, t("No matching settings"), t("Try a shorter name or clear the filter."));
                    }
                    let mut ordered = groups.iter().collect::<Vec<_>>();
                    ordered.sort_by_key(|(key, _)| match key.as_str() {
                        "models" => 0,
                        "routing" => 1,
                        "llama_cpp" => 2,
                        "model_execution" => 3,
                        _ => 4,
                    });
                    if ordered.len() > 1 && ordered.iter().map(|(_, rows)| rows.len()).sum::<usize>() > 18 {
                        let tab_id = search_id.with("category");
                        let mut selected = ui.data(|d| d.get_temp::<String>(tab_id)).unwrap_or_default();
                        if !groups.contains_key(&selected) { selected.clear(); }
                        ui.horizontal_wrapped(|ui| {
                            let all = match self.locale {
                                crate::settings::Locale::English => "All",
                                crate::settings::Locale::Czech => "Vše",
                            };
                            if theme::tab(ui, all, selected.is_empty()).clicked() { selected.clear(); }
                            for (category, _) in &ordered {
                                if theme::tab(ui, model_configuration_category(self.locale, category), &selected == *category).clicked() {
                                    selected.clone_from(category);
                                }
                            }
                        });
                        if !selected.is_empty() { ordered.retain(|(category, _)| *category == &selected); }
                        ui.data_mut(|d| d.insert_temp(tab_id, selected));
                    }
                    let columns = if ordered.len() > 1 && ui.available_width() >= 800.0 { 2 } else { 1 };
                    ui.columns(columns, |columns| {
                        for (index, (category, rows)) in ordered.into_iter().enumerate() {
                            let col = index % columns.len();
                            render_model_settings(&mut columns[col], self.locale, category, rows, index);
                        }
                    });
                }
            } else {
                ui.small(translations::text(self.locale, "Configuration has not been loaded for this view. Use Refresh to read the current values."));
            }
            return;
        }
        if self.current() == "Ollama management" {
            self.ollama_management(ui, ctx);
            return;
        }
        if self.current() != "Benchmark" {
            return;
        }
        theme::card(ui).show(ui, |ui| {
        ui.set_width(ui.available_width());
        self.benchmark_operation_chooser(ui);
        ui.separator();
        match self.benchmark_operation.as_str() {
            "Hardware benchmark" => {
                let columns = if ui.available_width() >= 760.0 { 2 } else { 1 };
                ui.columns(columns, |cells| {
                    let ui = &mut cells[0];
                    let label = ui.label(translations::text(self.locale, "Model (empty uses the configured default)"));
                    ui.add(egui::TextEdit::singleline(&mut self.benchmark_model).char_limit(160).desired_width(f32::INFINITY).hint_text(translations::text(self.locale, "Configured default")))
                        .labelled_by(label.id);
                    let label = ui.label(translations::text(self.locale, "Prompt sent to the benchmark model"));
                    ui.add(egui::TextEdit::multiline(&mut self.benchmark_prompt).char_limit(12000).desired_rows(3).desired_width(f32::INFINITY))
                        .labelled_by(label.id);
                    ui.small(translations::text(self.locale, "The prompt is sent to the configured model provider after confirmation."));
                    let ui = &mut cells[columns - 1];
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(translations::text(self.locale, "Output token limit"));
                        ui.add(egui::DragValue::new(&mut self.benchmark_num_tokens).range(1..=1000))
                            .labelled_by(label.id);
                    });
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(translations::text(self.locale, "Requested context tokens"));
                        ui.add(egui::DragValue::new(&mut self.benchmark_context_tokens).range(4096..=32768))
                            .labelled_by(label.id);
                    });
                    ui.horizontal_wrapped(|ui| {
                        for tokens in [4096, 8192, 16384, 32768] {
                            let label = format!("{}k", tokens / 1024);
                            if ui.selectable_label(self.benchmark_context_tokens == tokens, label)
                                .on_hover_text(format!("{tokens} {}", translations::text(self.locale, "tokens")))
                                .clicked()
                            {
                                self.benchmark_context_tokens = tokens;
                            }
                        }
                    });
                    ui.small(translations::text(self.locale, "The Hub checks the requested context against its current memory budget."));
                });
                let empty = self.benchmark_prompt.trim().is_empty();
                let enabled = self.can_edit_context() && !empty;
                let target = match self.benchmark_model.trim() {
                    "" => translations::text(self.locale, "Configured default"),
                    name => name,
                };
                ui.separator();
                let run = ui.horizontal_wrapped(|ui| {
                    let response = ui.add_enabled_ui(enabled, |ui| {
                        theme::primary_button(ui, translations::text(self.locale, "Run hardware benchmark"))
                    }).inner;
                    if empty {
                        ui.small(match self.locale {
                            crate::settings::Locale::English => "Enter a prompt to enable the benchmark.",
                            crate::settings::Locale::Czech => "Pro spuštění benchmarku vyplňte zadání.",
                        });
                    } else {
                        theme::badge(ui, translations::text(self.locale, "One request"), theme::accent(ui));
                        ui.add(egui::Label::new(target).wrap());
                    }
                    response.clicked()
                }).inner;
                ui.small(translations::text(self.locale, "The benchmark stores prompt-free measurements in its own history. Detailed telemetry is not required."));
                if run {
                    self.confirm(
                        translations::text(self.locale, "Run hardware benchmark"),
                        request(
                            "benchmark_run",
                            json!({
                                "model": self.benchmark_model, "prompt": self.benchmark_prompt,
                                "num_tokens": self.benchmark_num_tokens,
                                "context_tokens": self.benchmark_context_tokens, "confirmed": true,
                            }),
                        ),
                    );
                }
            }
            "Evaluation suite" => {
                ui.small(translations::text(self.locale, "Runs the built-in add and is-even completion cases. The result separates expected-text checks, style checks and execution failures."));
                let label = ui.label(translations::text(self.locale, "History label for the built-in evaluation suite"));
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_suite_name).char_limit(64).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Model override (empty uses configured default)"));
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_model).char_limit(160).desired_width(f32::INFINITY).hint_text(translations::text(self.locale, "Configured default")))
                    .labelled_by(label.id);
                let enabled =
                    self.can_edit_context() && !self.benchmark_suite_name.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Run evaluation suite")))
                    .clicked()
                {
                    self.confirm(translations::text(self.locale, "Run evaluation suite"), request("eval_suite", json!({
                        "suite_name": self.benchmark_suite_name, "model": self.benchmark_model,
                        "confirmed": true,
                    })));
                }
            }
            "Prompt evaluation" => {
                let label = ui.label(translations::text(self.locale, "Prompt template"));
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_template).char_limit(12000).desired_rows(5).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                ui.small(translations::text(self.locale, "Use {name} or {{name}} for a variable named name."));
                let label = ui.label(translations::text(self.locale, "Variables (JSON)"));
                ui.add(egui::TextEdit::multiline(&mut self.prompt_eval_variables).desired_rows(4).desired_width(f32::INFINITY).code_editor())
                    .labelled_by(label.id);
                let variables_error = super::benchmark_results::prompt_variables_error(&self.prompt_eval_variables);
                if let Some(error) = variables_error {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(self.locale, error),
                    );
                }
                let enabled = self.can_edit_context()
                    && !self.benchmark_template.trim().is_empty()
                    && variables_error.is_none();
                if ui
                    .add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Preview prompt template")))
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Evaluate prompt template"),
                        request(
                            "prompt_eval",
                            json!({
                                "template": self.benchmark_template,
                                "variables_json": self.prompt_eval_variables, "confirmed": true,
                            }),
                        ),
                    );
                }
            }
            "Evaluation drift" => {
                let label = ui.label(translations::text(self.locale, "History label for the built-in evaluation suite"));
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_suite_name).char_limit(64).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                ui.small(translations::text(self.locale, "Reuse the same label to compare with its previous saved run. The configured default model runs the two built-in cases."));
                let enabled =
                    self.can_edit_context() && !self.benchmark_suite_name.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Run drift evaluation")))
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Run evaluation drift"),
                        request(
                            "eval_drift",
                            json!({
                                "suite_name": self.benchmark_suite_name, "confirmed": true,
                            }),
                        ),
                    );
                }
            }
            "Compare model routes" => {
                ui.small(translations::text(self.locale, "Sends the prompt through the automatic and high-complexity routes (two inference requests)."));
                let label = ui.label(translations::text(self.locale, "Comparison prompt"));
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_compare_prompt).desired_rows(5).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                let enabled = self.can_edit_context() && !self.benchmark_compare_prompt.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Compare model routes")))
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Compare two model routes"),
                        request(
                            "compare",
                            json!({
                                "prompt": self.benchmark_compare_prompt, "confirmed": true,
                            }),
                        ),
                    );
                }
            }
            "Evaluation report" => {
                let label = ui.label(translations::text(self.locale, "Report period (days)"));
                ui.add(egui::DragValue::new(&mut self.evaluation_days).range(1..=365))
                    .labelled_by(label.id);
                ui.small(translations::text(self.locale, "The Hub applies its configured telemetry-retention cap."));
                if ui
                    .add_enabled(
                        self.can_edit_context(),
                        egui::Button::new(translations::text(self.locale, "Load evaluation report")),
                    )
                    .clicked()
                {
                    self.submit(
                        ctx,
                        translations::text(self.locale, "Evaluation report").into(),
                        request("evaluation_report", json!({"days": self.evaluation_days})),
                    );
                }
            }
            "Record evaluation result" => {
                ui.small(translations::text(self.locale, "Use the same task ID for Hub-on and Hub-off outcomes so the report can match them."));
                let label = ui.label(translations::text(self.locale, "Existing task ID"));
                ui.text_edit_singleline(&mut self.evaluation_task_id)
                    .labelled_by(label.id);
                egui::ComboBox::from_label(translations::text(self.locale, "Evaluation cohort"))
                    .selected_text(evaluation_cohort_label(self.locale, &self.evaluation_cohort))
                    .show_ui(ui, |ui| {
                        ui.selectable_value(
                            &mut self.evaluation_cohort,
                            "hub_on".into(),
                            evaluation_cohort_label(self.locale, "hub_on"),
                        );
                        ui.selectable_value(
                            &mut self.evaluation_cohort,
                            "hub_off".into(),
                            evaluation_cohort_label(self.locale, "hub_off"),
                        );
                    });
                evaluation_result_select(ui, self.locale, "Quality result", &mut self.evaluation_quality_pass);
                evaluation_result_select(ui, self.locale, "Test result", &mut self.evaluation_test_pass);
                let label = ui.label(translations::text(self.locale, "Measured duration (ms)"));
                ui.add(
                    egui::DragValue::new(&mut self.evaluation_duration_ms).range(0..=86_400_000),
                )
                .labelled_by(label.id);
                let enabled = self.can_edit_context() && !self.evaluation_task_id.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Record evaluation result")))
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Record evaluation result"),
                        request(
                            "evaluation_record",
                            json!({
                                "task_id": self.evaluation_task_id,
                                "cohort": self.evaluation_cohort,
                                "quality_pass": self.evaluation_quality_pass,
                                "test_pass": self.evaluation_test_pass,
                                "duration_ms": self.evaluation_duration_ms,
                                "confirmed": true,
                            }),
                        ),
                    );
                }
            }
            _ => unreachable!("benchmark operation comes from the fixed selector"),
        }
        });
        if self.snapshot_view == "Benchmark" {
            if let Some(snapshot) = self.snapshot.as_ref() {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Latest stored hardware benchmark"),
                    translations::text(
                        self.locale,
                        "The latest saved measurement; values stay unknown until reported.",
                    ),
                );
                if snapshot["available"] == true {
                    theme::card(ui).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            ui.strong(crate::records::display(&snapshot["model"]));
                            let presentation_color = theme::accent(ui);
                            theme::badge(ui, translations::text(self.locale, "Stored result"), presentation_color);
                        });
                        let metric_columns = if ui.available_width() >= 800.0 {
                            4
                        } else if ui.available_width() >= 480.0 {
                            2
                        } else {
                            1
                        };
                        let (speed_label, speed_value, speed_detail) = super::benchmark_results::output_rate(snapshot, self.locale);
                        ui.columns(metric_columns, |columns| {
                            for (index, (label, key, unit)) in [
                                (translations::text(self.locale, "First token"), "ttft_ms", "ms"),
                                (translations::text(self.locale, "Call latency"), "call_latency_ms", "ms"),
                                (speed_label, "tokens_per_second", ""),
                                (translations::text(self.locale, "Composite speed score"), "hardware_score", ""),
                            ]
                            .into_iter()
                            .enumerate()
                            {
                                let ui = &mut columns[index % metric_columns];
                                let value = if key == "tokens_per_second" {
                                    speed_value.clone()
                                } else {
                                    match snapshot[key].as_f64().filter(|value| value.is_finite() && *value >= 0.0) {
                                        Some(value) => format!("{value:.1} {unit}").trim().to_owned(),
                                        None => translations::text(self.locale, "Not reported").into(),
                                    }
                                };
                                let presentation_color = theme::series_color(ui, [2, 2, 0, 1][index]);
                                let detail = match key {
                                    "ttft_ms" => translations::text(self.locale, "Streamed first-token timing"),
                                    "call_latency_ms" => translations::text(self.locale, "Stored call measurement"),
                                    "tokens_per_second" => speed_detail,
                                    _ => translations::text(self.locale, "Speed index; task quality untested"),
                                };
                                ui.vertical(|ui| {
                                    theme::metric(ui, label, &value, detail, presentation_color);
                                });
                            }
                        });
                        ui.horizontal_wrapped(|ui| {
                            ui.small(format!(
                                "{}: {}",
                                translations::text(self.locale, "Latency basis"),
                                crate::records::display(&snapshot["latency_basis"])
                            ));
                            ui.small(format!(
                                "{}: {}",
                                translations::text(self.locale, "Recorded"),
                                crate::records::display(&snapshot["timestamp"])
                            ));
                        });
                    });
                } else {
                    theme::empty_state(
                        ui,
                        translations::text(self.locale, "No benchmark yet"),
                        translations::text(
                            self.locale,
                            "No stored benchmark summary is available.",
                        ),
                    );
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{
        attempt_time, exact_model_activity, evaluation_cohort_label, model_activity_rows,
        model_attempt_line, model_event_line, ollama_inventory_status, recent_model_activity,
        workspace_availability_label,
        workspace_inventory_state, workspace_matches, workspace_root_label, workspace_status,
        WORKSPACE_REVIEW_LABEL,
    };
    use eframe::egui;
    use serde_json::json;

    #[test]
    fn model_events_require_matching_period_and_positive_count() {
        let mut data = json!({"scope":"window","inference_events":7,
            "by_model":[{"calls":7,"failures":2,"last_used_at":1700000000}]});
        assert!(super::model_activity_rows(&data, "process").is_none());
        let row = &super::model_activity_rows(&data, "window").unwrap()[0];
        let line = super::model_event_line(crate::settings::Locale::Czech, row);
        assert!(line.contains("Události 7") && line.contains("Chyby 2"));
        assert_eq!(super::event_time(row), Some(1700000000.0));
        data["inference_events"] = json!(0);
        assert!(super::model_activity_rows(&data, "window").unwrap().is_empty());
        assert_eq!(super::event_time(&json!({"calls":0,"last_used_at":12})), None);
        assert_eq!(super::event_time(&json!({"calls":2,"last_used_at":0})), None);
    }

    #[test]
    fn model_attempts_are_distinct_from_events_cache_and_exact_name_aliases() {
        use crate::settings::Locale;

        let telemetry = json!({"scope":"window","inference_events":0,"by_model":[
            {"model":"A:tag","calls":8,"failures":0,"last_used_at":1900000000.0,
                "inference_attempts":1,"inference_attempts_status":"observed","last_attempt_at":1800000000.0,"last_attempt_success":false},
            {"model":"B:tag","calls":0,"failures":0,"inference_attempts":1,"inference_attempts_status":"observed",
                "last_attempt_at":1900000000.0,"last_attempt_success":true},
            {"model":"C:tag","calls":3,"failures":1,"last_used_at":1850000000.0,
                "inference_attempts":0,"inference_attempts_status":"observed","last_attempt_success":null},
            {"model":"D:configured","calls":0,"failures":0,"inference_attempts":null,"inference_attempts_status":"unavailable",
                "last_attempt_at":null,"last_attempt_success":null},
            {"model":"E:unknown-time","calls":9,"last_used_at":2000000000.0,
                "inference_attempts":1,"inference_attempts_status":"observed","last_attempt_at":null,"last_attempt_success":null}
        ]});
        let rows = model_activity_rows(&telemetry, "window").expect("attempts survive zero events");
        let ordered = recent_model_activity(rows, Some(0));
        assert_eq!(ordered.iter().map(|row| row["model"].as_str().unwrap()).collect::<Vec<_>>(),
            ["B:tag", "A:tag", "E:unknown-time"]);
        assert_eq!(attempt_time(&ordered[0]), Some(1900000000.0));
        assert_eq!(attempt_time(&ordered[1]), Some(1800000000.0));
        assert_eq!(attempt_time(&ordered[2]), None);
        assert_eq!(exact_model_activity(rows, "C:tag", Some(0)), None);
        assert!(model_attempt_line(Locale::English, ordered[0]).contains("Succeeded"));
        assert!(model_attempt_line(Locale::Czech, ordered[1]).contains("Selhalo"));
        let unknown = json!({"model":"unknown","inference_attempts":2,"inference_attempts_status":"observed",
            "last_attempt_at":1800000000.0,"last_attempt_success":null});
        assert!(model_attempt_line(Locale::English, &unknown).contains("Result unknown"));
        assert!(model_attempt_line(Locale::Czech, &unknown).contains("Výsledek neznámý"));
        assert_eq!(exact_model_activity(rows, "A", Some(0)), None);
        assert_eq!(exact_model_activity(rows, "A:tag", Some(0)).unwrap()["model"], "A:tag");
        assert_eq!(exact_model_activity(rows, "B:tag", Some(0)).unwrap()["model"], "B:tag");
        assert_eq!(exact_model_activity(rows, "E:unknown-time", Some(0)).unwrap()["model"], "E:unknown-time");
        assert_eq!(exact_model_activity(rows, "D:configured", Some(0)), None);

        let events_only_with_missing_time = json!([
            {"model":"C:tag","calls":3,"failures":1,"last_used_at":1850000000.0,
                "inference_attempts":0,"inference_attempts_status":"observed"},
            {"model":"D:event-no-time","calls":4,"failures":0,"last_used_at":null}
        ]);
        let event_rows = recent_model_activity(events_only_with_missing_time.as_array().unwrap(), Some(7));
        assert_eq!(event_rows.iter().map(|row| row["model"].as_str().unwrap()).collect::<Vec<_>>(),
            ["C:tag", "D:event-no-time"]);
        let no_time_line = model_event_line(Locale::English, event_rows[1]);
        assert!(no_time_line.contains("Events 4"));
        assert!(!no_time_line.contains("Last event"));
        assert!(model_activity_rows(&telemetry, "invalid").is_none());
    }

    #[test]
    fn workspace_availability_selection_uses_localized_display_text() {
        use crate::settings::Locale;

        for (value, english, czech) in [
            ("", "All reported states", "Všechny nahlášené stavy"),
            ("available", "Available", "Dostupné"),
            ("missing", "Missing", "Chybí"),
            ("unverified", "Unverified", "Neověřeno"),
            ("unknown", "Unknown", "Neznámé"),
            ("unregistered", "Unregistered", "Neregistrováno"),
        ] {
            assert_eq!(
                workspace_availability_label(Locale::English, value),
                english
            );
            assert_eq!(workspace_availability_label(Locale::Czech, value), czech);
        }
        assert_eq!(
            workspace_availability_label(Locale::Czech, "future-state"),
            "Neznámé"
        );
    }

    #[test]
    fn evaluation_cohort_selected_and_menu_labels_are_localized() {
        use crate::settings::Locale;

        for (key, english, czech) in [
            ("hub_on", "Hub on", "Hub zapnutý"),
            ("hub_off", "Hub off", "Hub vypnutý"),
        ] {
            // The same formatter feeds the closed selection and open options.
            assert_eq!(evaluation_cohort_label(Locale::English, key), english);
            assert_eq!(evaluation_cohort_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            evaluation_cohort_label(Locale::English, "future"),
            "Unknown"
        );
        assert_eq!(evaluation_cohort_label(Locale::Czech, "future"), "Neznámé");
    }

    #[test]
    fn project_knowledge_disabled_reason_is_visible_and_localized() {
        use crate::settings::Locale;

        for (locale, repo, pending, button, expected) in [
            (
                Locale::English,
                "",
                false,
                "Search project knowledge",
                "Select a registered project in the toolbar first.",
            ),
            (
                Locale::Czech,
                "",
                false,
                "Hledat ve znalostech projektu",
                "Nejprve vyberte registrovaný projekt na panelu nástrojů.",
            ),
            (
                Locale::English,
                "C:\\project",
                true,
                "Search project knowledge",
                "Resolve the open prompt before navigating.",
            ),
            (
                Locale::Czech,
                "C:\\project",
                true,
                "Hledat ve znalostech projektu",
                "Před přechodem vyřešte otevřenou výzvu.",
            ),
        ] {
            let mut app = crate::Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = repo.into();
            if pending {
                app.pending = Some(crate::Pending {
                    label: "test prompt".into(),
                    payload: serde_json::Value::Null,
                });
            }
            (app.page, app.view) = crate::view_destination("Search workspaces").unwrap();

            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1100.0, 1800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.model_workspace(ui, &context),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            assert!(
                update
                    .nodes
                    .iter()
                    .any(|(_, node)| { node.label().or_else(|| node.value()) == Some(expected) }),
                "Missing visible disabled reason: {expected}"
            );
            assert!(
                update.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(button)
                        && node.is_disabled()
                }),
                "Search action must remain disabled when its reason is shown"
            );
        }
    }

    #[test]
    fn project_knowledge_action_still_navigates_when_enabled() {
        let mut app = crate::Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "C:\\project".into();
        (app.page, app.view) = crate::view_destination("Search workspaces").unwrap();

        let context = egui::Context::default();
        crate::theme::install(&context);
        context.enable_accesskit();
        let frame = |app: &mut crate::Desktop, events| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1100.0, 1800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.model_workspace(ui, &context),
            )
        };
        let update = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let bounds = update
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Search project knowledge")
                    && !node.is_disabled()
            })
            .and_then(|(_, node)| node.bounds())
            .expect("enabled Search project knowledge button");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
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
            );
        }
        assert_eq!(app.current(), "Knowledge");
    }

    #[test]
    fn evaluation_cohort_selection_and_open_menu_are_localized() {
        use crate::settings::Locale;

        for (locale, selected, options) in [
            (Locale::English, "Hub on", ["Hub on", "Hub off"]),
            (Locale::Czech, "Hub zapnutý", ["Hub zapnutý", "Hub vypnutý"]),
        ] {
            let mut app = crate::Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            app.benchmark_operation = "Record evaluation result".into();
            app.evaluation_cohort = "hub_on".into();
            (app.page, app.view) = crate::view_destination("Benchmark").unwrap();

            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let frame = |app: &mut crate::Desktop, events| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1100.0, 2600.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.model_workspace(ui, &context),
                )
            };

            let tree = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(selected))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing selected evaluation cohort: {selected}"));
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let mut observed_labels = Vec::new();
            for pressed in [true, false] {
                let output = frame(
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
                );
                if let Some(update) = output.platform_output.accesskit_update {
                    observed_labels.extend(update.nodes.iter().filter_map(|(_, node)| {
                        node.label().or_else(|| node.value()).map(str::to_owned)
                    }));
                }
            }
            let output = frame(&mut app, vec![]);
            if let Some(update) = output.platform_output.accesskit_update {
                observed_labels.extend(update.nodes.iter().filter_map(|(_, node)| {
                    node.label().or_else(|| node.value()).map(str::to_owned)
                }));
            }
            for option in options {
                assert!(
                    observed_labels.iter().any(|label| label == option),
                    "Missing open evaluation cohort option: {option}"
                );
            }
            assert!(
                app.operations.is_empty(),
                "Opening a menu must not dispatch"
            );
        }
    }

    #[test]
    fn model_destinations_remain_grouped_and_searchable_after_overview_compaction() {
        use std::collections::BTreeSet;

        let (_, model_views) = crate::navigation::PAGES
            .iter()
            .find(|(page, _)| *page == "Models")
            .expect("Models navigation section");
        let expected_groups = [
            "MODEL LIFECYCLE",
            "HARDWARE & BENCHMARKING",
            "TELEMETRY & ROUTING",
            "LAYA & SEARCH",
        ];
        let mut observed_groups = BTreeSet::new();
        for target in *model_views {
            let group = crate::navigation::view_group(target);
            assert!(
                expected_groups.contains(&group),
                "Unexpected model navigation group for {target}: {group}"
            );
            observed_groups.insert(group);
            assert!(
                crate::view_destination(target).is_some(),
                "Missing model destination {target}"
            );
            let destination = crate::navigation::search_views(target);
            assert!(
                destination.iter().any(|(page, view)| {
                    crate::navigation::PAGES[*page].1[*view] == *target
                }),
                "Model destination is absent from global view search: {target}"
            );
        }
        assert_eq!(observed_groups.len(), expected_groups.len());
    }

    #[test]
    fn model_overview_keeps_one_primary_action_at_compact_and_full_width() {
        use crate::settings::Locale;

        for (width, locale) in [
            (420.0, Locale::English),
            (920.0, Locale::English),
            (420.0, Locale::Czech),
            (920.0, Locale::Czech),
        ] {
            let mut app = crate::Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 1800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.model_overview(ui, &context),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let primary = super::translations::text(locale, "Installed models");
            let primary_buttons: Vec<_> = update
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(primary)
                })
                .collect();
            assert_eq!(
                primary_buttons.len(),
                1,
                "Expected one primary model entry point: {primary}"
            );
            let bounds = primary_buttons[0].1.bounds().unwrap();
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                "Primary model action overflows at {width}: {primary} at {bounds:?}"
            );
            let loaded = super::translations::text(locale, "Loaded models");
            let loaded_buttons: Vec<_> = update
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(loaded)
                })
                .collect();
            assert_eq!(loaded_buttons.len(), 1, "Missing direct loaded-model route");
            let loaded_bounds = loaded_buttons[0].1.bounds().unwrap();
            assert!(
                loaded_bounds.x0 >= 0.0 && loaded_bounds.x1 <= f64::from(width),
                "Loaded-model action overflows at {width}: {loaded} at {loaded_bounds:?}"
            );
            assert!(update.nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value())
                    == Some(super::translations::text(
                        locale,
                        "Loaded model inventory has not been loaded yet.",
                    ))
            }));

            for label in [
                "Model activity",
                "Configured routes",
                "Prepare benchmark",
                "More tools",
            ] {
                let label = super::translations::text(locale, label);
                assert!(!update.nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                }), "Overview should not duplicate grouped navigation action: {label}");
            }
            assert!(!update.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::ComboBox
                    && node.label().is_none_or(|label| label.trim().is_empty())
            }), "Models & search must not expose an unnamed ComboBox");
            assert!(!update.nodes.iter().any(|(_, node)| node.role() == egui::accesskit::Role::Button && node.label() == Some("Manage Ollama")));
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn model_overview_distinguishes_unloaded_from_omitted_inventory() {
        for (snapshot, expected) in [
            (
                None,
                "Loaded model inventory has not been loaded yet.",
            ),
            (
                Some(json!({"success":true})),
                "Loaded model inventory is not included in this overview snapshot.",
            ),
        ] {
            let mut app = crate::Desktop::ready_for_test();
            app.auto_probe = false;
            app.snapshot_view = "Models & search".into();
            app.snapshot = snapshot;
            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(&context, Default::default(), |ui| {
                app.model_overview(ui, &context)
            });
            let update = output.platform_output.accesskit_update.unwrap();
            assert!(update.nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value()) == Some(expected)
            }), "Missing clear loaded-inventory state: {expected}");
            assert!(update.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Loaded models")
            }), "Direct loaded-model route must remain available");
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn moe_configuration_labels_keep_dotted_model_ids_distinct() {
        assert_eq!(
            super::model_configuration_field(
                crate::settings::Locale::English,
                "llama_cpp.models.qwen2.5-coder:14b.served_model",
            ),
            "qwen2.5-coder:14b · Served model"
        );
        assert_eq!(
            super::model_configuration_field(
                crate::settings::Locale::English,
                "llama_cpp.models.qwen2.5-coder:14b.context_length",
            ),
            "qwen2.5-coder:14b · Context length"
        );
        assert_ne!(
            super::model_configuration_field(
                crate::settings::Locale::English,
                "llama_cpp.models.qwen2.5-coder:14b.runtime.context_length",
            ),
            super::model_configuration_field(
                crate::settings::Locale::English,
                "llama_cpp.models.qwen2.5-coder:14b.metadata.context_length",
            ),
            "Nested keys need distinct visible labels; the raw key remains available on hover."
        );
        for (key, expected) in [
            ("llama_cpp.models.gemma26b.load_mode", "gemma26b · Requested load mode"),
            ("llama_cpp.models.gemma26b.no_repack", "gemma26b · Disable model repacking"),
            ("llama_cpp.models.gemma26b.n_cpu_moe", "gemma26b · MoE experts on CPU"),
            ("llama_cpp.models.gemma26b.moe_cache_mib", "gemma26b · MoE cache size"),
            ("llama_cpp.models.gemma26b.cache_type_k", "gemma26b · KV cache K type"),
            ("llama_cpp.models.gemma26b.cache_type_v", "gemma26b · KV cache V type"),
            ("llama_cpp.models.gemma26b.batch_size", "gemma26b · Batch size"),
            ("llama_cpp.models.gemma26b.ubatch_size", "gemma26b · Microbatch size"),
        ] {
            assert_eq!(super::model_configuration_field(crate::settings::Locale::English, key), expected);
        }
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Requested load mode"),
            "Požadovaný režim načítání"
        );
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "MoE cache size"),
            "Velikost MoE cache"
        );
        assert_eq!(
            super::translations::text(
                crate::settings::Locale::Czech,
                "llama.cpp model values show configured intent. They do not prove runner load mode, MoE cache, effective context, or placement."
            ),
            "Hodnoty modelu llama.cpp ukazují nastavený záměr. Nedokládají režim načítání runneru, MoE cache, efektivní kontext ani umístění výpočtu."
        );
    }

    #[test]
    fn moe_runner_inventory_shows_only_reported_context_placement_and_fallback() {
        let fields = super::loaded_model_runtime_fields(
            crate::settings::Locale::English,
            &json!({
                "name":"gemma26b", "served_model":"gemma26b-main", "backend":"llama.cpp-cuda",
                "status":"loaded", "context_length":8192, "placement_observed":true,
                "vram_bytes":6442450944_u64, "cpu_bytes":1073741824_u64,
                "load_mode":"dio", "no_repack":true, "gpu_layers":99, "n_cpu_moe":11,
                "moe_cache_mib":1024, "cache_type_k":"q4_0", "cache_type_v":"q4_0",
                "batch_size":128, "ubatch_size":32, "fallback_reason":"CUDA cache option unavailable"
            }),
        );
        for expected in [
            ("Runner", "llama.cpp-cuda"),
            ("Served model", "gemma26b-main"),
            ("Runtime status", "loaded"),
            ("Effective context", "8192 tokens"),
            ("GPU allocation", "6442450944 bytes"),
            ("CPU allocation", "1073741824 bytes"),
            ("Runner-reported load mode", "dio"),
            ("Runner-reported no-repack", "Yes"),
            ("Runner-reported GPU layers", "99"),
            ("Runner-reported MoE CPU experts", "11"),
            ("Runner-reported MoE cache", "1024"),
            ("Runner-reported KV cache K", "q4_0"),
            ("Runner-reported KV cache V", "q4_0"),
            ("Runner-reported batch size", "128"),
            ("Runner-reported microbatch size", "32"),
            ("Fallback reason", "CUDA cache option unavailable"),
        ] {
            assert!(fields.contains(&(expected.0, expected.1.to_owned())), "Missing {expected:?}");
        }

        let unknown = super::loaded_model_runtime_fields(
            crate::settings::Locale::English,
            &json!({"name":"managed-llama", "backend":"llama.cpp-sycl", "status":"loaded", "context_length":0}),
        );
        assert!(unknown.contains(&("Runner execution settings", "Not reported".into())));
        assert!(!unknown.iter().any(|(label, _)| matches!(*label, "GPU allocation" | "CPU allocation" | "Effective context")));
    }

    #[test]
    fn basalt_native_plan_is_not_current_physical_memory() {
        let fields = super::loaded_model_runtime_fields(crate::settings::Locale::English, &json!({
            "backend":"basalt-cuda", "served_model":"Qwen4-35B-A3B", "status":"loaded",
            "context_length":32768, "placement_observed":false,
            "native_plan_settings":{"kv":"int8","spec":8,"gpu_planned_bytes":12884901888_u64,
                                    "host_expert_planned_bytes":8589934592_u64}
        }));
        for (key, value) in [("Effective context", "32768 tokens"), ("Native plan KV cache", "int8"),
            ("Native plan speculative tokens", "8"), ("Planned GPU memory (estimate)", "12.00 GiB"),
            ("Host expert weights (planned complement)", "8.00 GiB"), ("Current physical memory allocation", "Not reported")] {
            assert!(fields.contains(&(key, value.to_owned())));
        }
        assert!(!fields.iter().any(|(label, _)| matches!(*label, "GPU allocation" | "CPU allocation" | "Runner execution settings")));
    }

    #[test]
    fn model_overview_metrics_preserve_unknown_and_real_zero() {
        let path = "/scheduler/pending_jobs_total";
        assert_eq!(super::model_overview_metric(Some(&json!({"scheduler":{"pending_jobs":[]}})), path), "0");
        assert_eq!(super::model_overview_metric(Some(&json!({"scheduler":{"pending_jobs":[{}],"pending_jobs_truncated":true}})), path), "Not reported");
        assert_eq!(super::model_overview_metric(Some(&json!({"scheduler":{"pending_jobs":[],"has_more":true}})), path), "Not reported");
        assert_eq!(super::model_overview_metric(None, path), "Not reported");
        assert_eq!(
            super::model_overview_metric(Some(&json!({})), path),
            "Not reported"
        );
        assert_eq!(
            super::model_overview_metric(
                Some(&json!({"success":false,"scheduler":{"pending_jobs_total":0}})),
                path
            ),
            "Not reported"
        );
        assert_eq!(
            super::model_overview_metric(
                Some(&json!({"success":true,"scheduler":{"pending_jobs_total":0}})),
                path
            ),
            "0"
        );
        assert_eq!(
            super::model_overview_metric(
                Some(&json!({"success":true,"scheduler":{"queued":7}})), path
            ),
            "7"
        );
        assert_eq!(
            super::model_overview_metric(
                Some(&json!({"success":true,"scheduler":{"queued":7,"pending_jobs_total":0}})), path
            ),
            "0"
        );
        for unavailable in [
            json!({"success":true,"scheduler":{"enabled":false,"pending_jobs_total":0}}),
            json!({"success":true,"scheduler":{"degraded":true,"pending_jobs_total":0}}),
            json!({"success":true,"scheduler":{"success":false,"pending_jobs_total":0}}),
            json!({"success":true,"dependency_status":{"scheduler":{"degraded":true}},"scheduler":{"pending_jobs_total":0}}),
            json!({"success":true,"dependency_status":{"scheduler":{"enabled":false}},"scheduler":{"pending_jobs_total":0}}),
            json!({"success":true,"snapshot_warming":true,"scheduler":{"pending_jobs_total":0}}),
        ] {
            assert_eq!(super::model_overview_metric(Some(&unavailable), path), "Not reported");
        }
        assert_eq!(
            super::model_overview_metric(
                Some(&json!({"success":true,"scheduler":{"queued":7,"pending_jobs_total":null}})), path
            ),
            "7"
        );
        assert_eq!(
            super::model_overview_metric(
                Some(&json!({"success":true,"scheduler":{"queued":7,"pending_jobs_total":"unknown"}})), path
            ),
            "7"
        );
        assert_eq!(
            super::model_overview_metric_for(
                crate::settings::Locale::English,
                Some(&json!({"success":true,"dependency_status":{"telemetry.summary":{"degraded":true}},
                    "observability":{"enabled":true,"active_request_count":0}})),
                "/observability/active_request_count"
            ),
            "Not reported"
        );
        assert_eq!(
            super::model_overview_metric_for(
                crate::settings::Locale::English,
                Some(&json!({"success":true,"observability":{"enabled":false,"active_request_count":0}})),
                "/observability/active_request_count"
            ),
            "Not reported"
        );
        assert_eq!(
            super::model_overview_metric_for(
                crate::settings::Locale::English,
                Some(&json!({"success":true,"observability":{"degraded":true,"active_request_count":0}})),
                "/observability/active_request_count"
            ),
            "Not reported"
        );
        assert_eq!(
            super::model_overview_metric_for(
                crate::settings::Locale::English,
                Some(&json!({"success":true,"observability":{"success":false,"active_request_count":0}})),
                "/observability/active_request_count"
            ),
            "Not reported"
        );
        assert_eq!(
            super::model_overview_metric_for(
                crate::settings::Locale::English,
                Some(&json!({"success":true,"observability":{"enabled":true,"active_request_count":0}})),
                "/observability/active_request_count"
            ),
            "0"
        );
    }

    #[test]
    fn workspace_names_distinguish_same_project_name_by_root_suffix() {
        let alpha = json!({"project":"Shared", "root":"C:/work/alpha/Shared"});
        let beta = json!({"project":"Shared", "root":"C:/work/beta/Shared"});
        let rows = [&alpha, &beta];
        assert_eq!(
            super::workspace_display_names(&rows, crate::settings::Locale::English),
            vec!["Shared · …/alpha/Shared", "Shared · …/beta/Shared"]
        );
    }

    #[test]
    fn verification_time_stays_unknown_until_reported() {
        assert_eq!(super::workspace_verification_time(&json!({})), None);
        assert_eq!(super::workspace_verification_time(&json!({"verified_at":"2026-12-13T10:00:00Z"})), Some("2026-12-13T10:00:00Z".to_owned()));
    }

    #[test]
    fn workspace_preprocessing_status_requires_reported_state() {
        let locale = crate::settings::Locale::English;
        assert_eq!(super::workspace_preprocessing_status(locale, &json!({})), None);
        assert_eq!(super::workspace_preprocessing_status(locale, &json!({"preprocessing":{"status":"waiting"}})),
            Some("Recorded preprocessing · Waiting".to_owned()));
    }

    #[test]
    fn workspace_page_shows_verification_column_only_when_some_row_reports_time() {
        let mut app = crate::Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = crate::view_destination("Search workspaces").unwrap();
        app.snapshot_view = "Search workspaces".into();
        app.snapshot = Some(json!({
            "success":true,"total":2,"limit":100,"offset":0,
            "workspaces":[
                {"project":"Known","root":"/repo/known","verified_at":"2026-12-13T10:00:00Z"},
                {"project":"Unknown","root":"/repo/unknown"}
            ]
        }));
        let context = egui::Context::default();
        crate::theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1000.0, 900.0))),
                ..Default::default()
            },
            |ui| app.model_workspace(ui, &context),
        );
        let labels = output.platform_output.accesskit_update.unwrap().nodes.into_iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect::<Vec<_>>();
        assert!(labels.contains(&"Last verification".to_owned()));
        assert!(labels.contains(&"Not reported".to_owned()));
        assert!(!labels.contains(&"Verification time is not reported for this page.".to_owned()));
    }

    #[test]
    fn model_use_telemetry_rejects_stale_or_unknown_observations() {
        for snapshot in [
            json!({"success":true,"snapshot_warming":true,"observability":{"enabled":true,"by_model":[{"model":"old","calls":9}]}}),
            json!({"success":true,"dependency_status":{"telemetry.summary":{"stale":true}},"observability":{"enabled":true,"by_model":[{"model":"old","calls":9}]}}),
            json!({"success":false,"observability":{"enabled":true,"by_model":[{"model":"old","calls":9}]}}),
            json!({"success":true,"snapshot_stale":true,"observability":{"enabled":true,"data_available":true}}),
            json!({"success":true,"snapshot_cached":true,"observability":{"enabled":true,"data_available":true}}),
            json!({"success":true,"hub_online":false,"observability":{"enabled":true,"data_available":true}}),
            json!({"success":true,"observability":{"enabled":true,"data_available":false}}),
            json!({"success":true,"observability":{"enabled":true,"data_available":true,"summary_cache_stale":true}}),
            json!({"success":true,"dependency_status":{"telemetry.summary":{"degraded":true}},"observability":{"enabled":true,"data_available":true}}),
        ] {
            assert!(super::model_use_telemetry(Some(&snapshot)).is_none());
        }
        let fresh = json!({"success":true,"hub_online":true,
            "dependency_status":{"telemetry.summary":{"degraded":false,"stale":false}},
            "observability":{"enabled":true,"data_available":true,
                "by_model":[{"model":"current","calls":2}]}});
        assert!(super::model_use_telemetry(Some(&fresh)).is_some());
    }

    #[test]
    fn model_overview_uses_scheduler_producer_totals_instead_of_job_row_counts() {
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Active requests"),
            "Aktivní požadavky"
        );
        let mut app = crate::Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = crate::view_destination("Resident inventory").unwrap();
        app.snapshot_view = "Resident inventory".into();
        app.snapshot = Some(json!({"success":true,"loaded_models_available":true,
            "model_inventory_available":true,"loaded_models":["resident-qwen"],
            "loaded_model_details":[{"name":"resident-qwen","served_model":"resident-qwen-main",
                "backend":"llama.cpp-cuda","status":"loaded","context_length":8192,
                "placement_observed":true,"vram_bytes":4096,"cpu_bytes":1024}]}));
        assert!(app.cache_current_view());
        (app.page, app.view) = crate::view_destination("Models & search").unwrap();
        app.snapshot_view = "Models & search".into();
        app.snapshot = Some(json!({"success":true,
            "observability":{"enabled":true,"data_available":true,"scope":"process","active_request_count":2,"inference_events":7,
                "by_model":[{"model":"used-llama","calls":7,"last_used_at":1700000000.0}]},
            "scheduler":{"inflight":7,"inflight_jobs":[{},{},{},{},{},{},{}],
                "queued":11,"pending_jobs_total":11,"pending_jobs":[{}],"pending_jobs_truncated":true}
        }));
        let context = egui::Context::default();
        crate::theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            app.model_overview(ui, &context)
        });
        let update = output.platform_output.accesskit_update.unwrap();
        for label in [
            "Active requests: 2",
            "Running: 7",
            "Queued: 11",
            "used-llama",
            "resident-qwen",
            "llama.cpp-cuda",
            "Effective context",
            "8192 tokens",
            "GPU allocation",
            "4096 bytes",
            "Last known from Loaded models",
            "Events 7",
            "Since restart",
        ] {
            assert!(
                update.nodes.iter().any(|(_, node)| {
                    node.label()
                        .or_else(|| node.value())
                        .is_some_and(|value| value.starts_with(label))
                }),
                "Missing observed scheduler total {label}"
            );
        }
        assert!(app.operations.is_empty());
    }

    #[test]
    fn model_overview_shows_first_entry_confirmed_partial_residency_without_claiming_empty() {
        use crate::settings::Locale;
        let confirmed = json!({"name":"native:35b","backend":"basalt-cuda","status":"loaded","context_length":65536});
        for locale in [Locale::English, Locale::Czech] {
            let t = |label| super::translations::text(locale,label);
            for (inventory, partial, resident, empty, unverified) in [
                (json!({"success":true,"loaded_models_available":false,"loaded_model_inventory_partial":true,
                    "loaded_model_details":[confirmed.clone()]}),true,true,false,false),
                (json!({"success":true,"loaded_models_available":false,"loaded_model_inventory_partial":true,
                    "loaded_model_details":[],"loaded_models":["not-confirmed"]}),true,false,false,false),
                (json!({"success":true,"loaded_models_available":false,"loaded_model_inventory_partial":false,
                    "loaded_model_details":[]}),false,false,false,true),
                (json!({"success":true,"loaded_models_available":false,"loaded_model_inventory_partial":true,
                    "loaded_model_details":[confirmed.clone()],"snapshot_stale":true}),false,false,false,true),
                (json!({"success":true,"loaded_models_available":false,"loaded_model_inventory_partial":true,
                    "loaded_model_details":[confirmed.clone()],"outcome_unknown":true}),false,false,false,true),
                (json!({"success":true,"loaded_models_available":true,"loaded_model_inventory_partial":false,
                    "loaded_model_details":[]}),false,false,true,false),
            ] {
                let mut app = crate::Desktop::ready_for_test();
                app.repo.clear();
                app.locale = locale;
                app.auto_probe = false;
                (app.page,app.view) = crate::view_destination("Models & search").unwrap();
                app.snapshot_view = "Models & search".into();
                app.snapshot = Some(json!({"success":true,"overview_resident_models":inventory}));
                let ctx = egui::Context::default();
                crate::theme::install(&ctx);
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(&ctx,egui::RawInput {
                    screen_rect:Some(egui::Rect::from_min_size(egui::Pos2::ZERO,egui::vec2(1200.0,900.0))),
                    ..Default::default()
                },|ui| app.model_overview(ui,&ctx));
                let tree=output.platform_output.accesskit_update.unwrap();
                let visible=|label:&str| tree.nodes.iter().any(|(_,node)|
                    node.label().or_else(||node.value())==Some(label));
                assert_eq!(visible(t("Some runtimes could not be checked. Showing confirmed loaded models.")),partial);
                assert_eq!(visible("native:35b"),resident);
                assert_eq!(visible("65536 tokens"),resident);
                assert_eq!(visible(t("None loaded")),empty);
                assert_eq!(visible(t("No confirmed loaded models reported.")),partial && !resident);
                assert_eq!(visible(t("Loaded model inventory is unavailable or stale.")),unverified);
                assert!(!visible("not-confirmed"));
                assert!(app.operations.is_empty(), "overview rendering does not start another read");
            }
        }
    }

    #[test]
    fn ollama_inventory_states_do_not_infer_availability_from_configuration() {
        assert!(ollama_inventory_status(None).contains("not been loaded"));
        assert!(ollama_inventory_status(Some(&json!({"success": false}))).contains("unavailable"));
        assert!(
            ollama_inventory_status(Some(&json!({"success": true, "models": []})))
                .contains("No models")
        );
        assert!(ollama_inventory_status(Some(
            &json!({"success": true, "models": [{"name":"qwen"}]})
        ))
        .contains("do not confirm availability"));
        assert!(ollama_inventory_status(Some(&json!({"success": true}))).contains("unknown"));
    }

    #[test]
    fn model_configuration_failed_observation_explains_refresh_recovery() {
        let mut app = crate::Desktop::ready_for_test();
        app.auto_probe = false;
        app.page = 4;
        app.view = 3;
        app.snapshot = Some(json!({"success": false, "error": "unavailable"}));
        app.snapshot_view = "Model configuration".into();

        let context = egui::Context::default();
        crate::theme::install(&context);
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.model_workspace(ui, &context),
        );
        let text = output
            .shapes
            .iter()
            .filter_map(|shape| match &shape.shape {
                egui::Shape::Text(text) => Some(text.galley.text()),
                _ => None,
            })
            .collect::<Vec<_>>()
            .join("\n");

        assert!(
            text.contains("Refresh"),
            "An unavailable configuration needs visible recovery guidance: {text}"
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn model_route_groups_keep_exact_aliases_and_exclude_configuration_switches() {
        let entries = vec![
            ("models.primary".into(), "Example:9B".into()),
            ("models.general".into(), "Example:9B".into()),
            ("models.fast_code".into(), "example:9B".into()),
            ("models.opencode".into(), "Example:9B".into()),
            ("models.allow_hf_downloads".into(), "true".into()),
        ];
        assert_eq!(super::assignment_groups(&entries), vec![
            ("Example:9B", vec!["models.primary", "models.general", "models.opencode"]),
            ("example:9B", vec!["models.fast_code"]),
        ]);
        let cz = crate::settings::Locale::Czech;
        assert_eq!(super::configuration_display_value(cz, "models.allow_hf_downloads", "true"), "Ano");
        assert_eq!(super::configuration_display_value(cz, "models.general", "true"), "true");
        assert_eq!(super::configuration_display_value(cz, "models.general", "not configured"), "Nenastaveno");
        assert_eq!(super::model_configuration_field(cz, "models.reasoning"), "Uvažování");
    }

    #[test]
    fn model_configuration_labels_all_new_declared_roles_in_both_locales() {
        use crate::settings::Locale;
        for (locale, category, primary, optional, generic, vision) in [
            (Locale::English, "Optional routing", "Primary model (foreground default)", "Optional Fast plain-text model", "Generic", "Vision"),
            (Locale::Czech, "Volitelné směrování", "Primární model (výchozí pro popředí)", "Volitelný model Fast pro prostý text", "Obecný", "Vize"),
        ] {
            assert_eq!(super::model_configuration_category(locale, "routing"), category);
            assert_eq!(super::model_configuration_field(locale, "models.primary"), primary);
            assert_eq!(super::model_configuration_field(locale, "routing.fast_plain_text_model"), optional);
            let field = super::translations::text(locale, "Context tokens");
            assert_eq!(super::model_configuration_field(locale, "model_execution.generic.context_tokens"), format!("{generic} · {field}"));
            assert_eq!(super::model_configuration_field(locale, "model_execution.vision.context_tokens"), format!("{vision} · {field}"));
            assert_eq!(super::configuration_display_value(locale, "routing.fast_plain_text_model", "basalt:minicpm5-15b-nvfp4-dspark-pr3129"), "basalt:minicpm5-15b-nvfp4-dspark-pr3129");
        }
        assert_eq!(super::configuration_display_value(Locale::Czech, "routing.fast_plain_text_model", "not configured"), "Nenastaveno");
        let routes = vec![("routing.fast_plain_text_model".to_owned(), "not configured".to_owned())];
        assert_eq!(super::assignment_groups(&routes), vec![("not configured", vec!["routing.fast_plain_text_model"])]);
    }

    #[test]
    fn model_configuration_uses_compact_redacted_rows_in_both_locales() {
        use crate::settings::Locale;

        for (width, locale) in [
            (420.0, Locale::English),
            (1200.0, Locale::English),
            (420.0, Locale::Czech),
            (1200.0, Locale::Czech),
        ] {
            let mut app = crate::Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            (app.page, app.view) = crate::view_destination("Model configuration").unwrap();
            app.snapshot_view = "Model configuration".into();
            app.snapshot = Some(json!({"success":true,"config":{
                "models":{"general":"local-qwen","embedding":"local-embed"},
                "ollama":{"enabled":true,"api_key":"never-display"},
                "model_execution":{"smart":{"context_tokens":32768}},
                "llama_cpp":{"models":{"qwen2.5-coder:14b":{
                    "served_model":"served-qwen","context_length":16384
                }}}
            }}));
            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 760.0),
                    )),
                    ..Default::default()
                },
                |ui| app.model_workspace(ui, &context),
            );
            let painted = output
                .shapes
                .iter()
                .filter_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) => Some(text.galley.text()),
                    _ => None,
                })
                .collect::<Vec<_>>();
            for expected in ["local-qwen", "served-qwen", "qwen2.5-coder:14b"] {
                assert!(
                    painted.iter().any(|text| text.contains(expected)),
                    "Missing {expected} at {width}px"
                );
            }
            let category = super::translations::text(locale, "Model routes");
            assert!(painted.contains(&category), "Missing {category} at {width}px");
            assert!(!painted.iter().any(|text| text.contains("never-display")));
            assert!(!painted.contains(&"Configured values"));
            assert!(!painted.contains(&"Routing & configuration"));
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn rag_workspace_query_results_keep_server_matches_and_filter_availability() {
        let item = json!({"root":"/repo/alpha", "status":"indexed", "chunks":12});
        assert_eq!(workspace_status(&item), "unverified");
        assert!(workspace_matches(&item, "unverified"));
        assert!(!workspace_matches(&item, "missing"));
        assert_eq!(workspace_status(&json!({})), "unknown");
        let unregistered = json!({"workspace":"private-id", "registration_status":"unregistered"});
        assert_eq!(workspace_status(&unregistered), "unregistered");
        assert_eq!(
            workspace_root_label(&unregistered),
            "Unregistered project (RAG index only)"
        );
        assert!(workspace_matches(&unregistered, "unregistered"));
        assert!(workspace_matches(
            &json!({"project":"Scan2CAD", "root":"/repo/scan2cad"}), "",
        ));
        let unknown = json!({"registration_status":"unknown"});
        assert_eq!(workspace_root_label(&unknown), "Project root unknown");
        let retired = json!({"repository_root":"/retired", "path":"/obsolete"});
        assert_eq!(workspace_root_label(&retired), "Root not reported");
        assert!(workspace_matches(&retired, ""));
        let registered = json!({
            "workspace":"project-abcdef123456",
            "root":"/repo/project",
            "registration_status":"registered"
        });
        assert_eq!(workspace_root_label(&registered), "/repo/project");
        assert!(!workspace_root_label(&registered).contains("abcdef123456"));
    }

    #[test]
    fn unregistered_rag_workspace_is_presented_as_index_only_without_project_identity() {
        for (locale, width) in [
            (crate::settings::Locale::English, 800.0),
            (crate::settings::Locale::Czech, 1200.0),
        ] {
            let mut app = crate::Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            (app.page, app.view) = crate::view_destination("Search workspaces").unwrap();
            app.snapshot_view = "Search workspaces".into();
            app.snapshot = Some(json!({
                "success":true,
                "total":25,
                "limit":100,
                "offset":0,
                "workspaces":[{
                    "workspace":"private-index-id",
                    "registration_status":"unregistered",
                    "files":869,
                    "chunks":3236,
                    "status":"indexed"
                }]
            }));

            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 1000.0),
                    )),
                    ..Default::default()
                },
                |ui| app.model_workspace(ui, &context),
            );
            let labels = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>();
            assert!(labels.contains(
                &super::translations::text(locale, "Unregistered project (RAG index only)")
                    .to_owned()
            ));
            assert!(labels.contains(&super::translations::text(locale, "Unregistered").to_owned()));
            assert!(labels.iter().any(|label| label.contains("869")));
            assert!(labels.iter().any(|label| label.contains("3236")));
            assert!(labels.contains(&format!(
                "1/1 {}",
                super::translations::text(locale, "matching on this page")
            )));
            assert!(labels.contains(
                &super::translations::text(locale, "Verification time is not reported for this page.")
                    .to_owned()
            ));
            assert!(!labels.contains(&super::translations::text(locale, "Last verification").to_owned()));
            assert!(!labels.contains(&super::translations::text(locale, "Not reported").to_owned()));
            assert!(!labels
                .iter()
                .any(|label| label.contains("private-index-id")));
        }
    }

    #[test]
    fn workspace_index_navigation_requires_available_root() {
        assert_eq!(super::workspace_project_index_root(&json!({"root":"/repo","root_available":true})), Some("/repo"));
        assert_eq!(super::workspace_project_index_root(&json!({"root":"/repo","root_available":false})), None);
        assert_eq!(super::workspace_project_index_root(&json!({"root_available":true})), None);
    }

    #[test]
    fn workspace_path_preview_keeps_only_the_two_rightmost_components() {
        assert_eq!(super::workspace_path_preview(r"C:\Users\ExampleUser\repo\project"), r"…\repo\project");
        assert_eq!(super::workspace_path_preview("/repo/project"), "…/repo/project");
        assert_eq!(super::workspace_path_preview("project"), "…\\project");
    }

    #[test]
    fn workspace_rows_show_reported_root_and_hide_missing_root_at_all_widths() {
        for (locale, width) in [
            (crate::settings::Locale::English, 1000.0),
            (crate::settings::Locale::Czech, 390.0),
        ] {
            let mut app = crate::Desktop::ready_for_test();
            app.auto_probe = false;
            app.locale = locale;
            (app.page, app.view) = crate::view_destination("Search workspaces").unwrap();
            app.snapshot_view = "Search workspaces".into();
            app.snapshot = Some(json!({
                "success":true,
                "total":2,
                "limit":100,
                "offset":0,
                "workspaces":[
                    {"project":"Registered", "root":"/repo/registered", "registration_status":"registered", "root_available":true, "status":"ready", "files":4, "chunks":12},
                    {"workspace":"unregistered-index", "registration_status":"unregistered", "status":"indexed", "files":2, "chunks":5}
                ]
            }));

            let context = egui::Context::default();
            crate::theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.model_workspace(ui, &context),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
                .collect::<Vec<_>>();

            assert!(labels.iter().any(|label| label.contains("/repo/registered")));
            assert!(labels.iter().any(|label| label.contains("Registered")));
            let title = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label()
                        .or_else(|| node.value())
                        .is_some_and(|label| label.starts_with("Registered"))
                })
                .expect("Registered workspace title must remain visible");
            let title_bounds = title.1.bounds().unwrap();
            let details = update
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node
                            .label()
                            .or_else(|| node.value())
                            == Some(super::translations::text(locale, "Details"))
                        && node.bounds().is_some_and(|bounds| {
                            bounds.y0 < title_bounds.y1 && title_bounds.y0 < bounds.y1
                        })
                })
                .expect("Registered workspace Details control must share its title row");
            let details_bounds = details.1.bounds().unwrap();
            assert!(details_bounds.y0 < title_bounds.y1 && title_bounds.y0 < details_bounds.y1);
            if width >= 590.0 {
                for value in ["Available", "Ready", "4", "12"] {
                    assert!(
                        update.nodes.iter().any(|(_, node)| {
                            node.label().or_else(|| node.value()) == Some(value)
                                && node.bounds().is_some_and(|bounds| {
                                    bounds.y0 < title_bounds.y1
                                        && title_bounds.y0 < bounds.y1
                                })
                        }),
                        "Workspace value {value} should share the single table row at width {width}"
                    );
                }
            }
            assert!(!labels.iter().any(|label| label.contains("unregistered-index")));
            assert!(labels.iter().any(|label| label.contains(
                super::translations::text(locale, "Unregistered project (RAG index only)")
            )));
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn workspace_pages_use_server_limit_and_actual_returned_count() {
        let data = json!({"limit":10,"total":25});
        for (offset, count, previous, next) in [
            (0, 10, 0, Some(10)),
            (10, 10, 0, Some(20)),
            (20, 5, 10, None),
            (30, 0, 20, None),
        ] {
            assert_eq!(
                super::workspace_offsets(&data, offset, count),
                (previous, next)
            );
        }
        assert_eq!(super::workspace_page_bounds(10, 10, 25), (11, 20));
        assert_eq!(super::workspace_page_bounds(20, 5, 25), (21, 25));
        assert_eq!(super::workspace_offsets(&data, 10, 0), (0, None));
    }

    #[test]
    fn workspace_search_uses_server_matches_and_exact_global_count() {
        let mut app = crate::Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = crate::view_destination("Search workspaces").unwrap();
        app.snapshot_view = "Search workspaces".into();
        app.filter = "alpha".into();
        app.workspace_page_offset = 0;
        let rows: Vec<_> = [12, 15]
            .into_iter()
            .map(|n| json!({"project":format!("Alpha project {n}"), "root":format!("/repo/{n}"),
                   "registration_status":"registered", "root_available":true,
                   "status":"ready", "files":4, "chunks":12}))
            .collect();
        app.snapshot = Some(json!({
            "success":true,
            "query":"alpha",
            "total":2,
            "limit":10,
            "offset":0,
            "workspaces":rows
        }));
        let context = egui::Context::default();
        crate::theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 800.0),
                )),
                ..Default::default()
            },
            |ui| app.model_workspace(ui, &context),
        );
        let labels = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect::<Vec<_>>();
        assert!(labels.contains(&"2/2 matching on this page".to_owned()));
        assert!(labels.contains(&"Workspaces 1–2 of 2".to_owned()));
        assert!(labels.contains(&"Clear filters".to_owned()));
        assert!(labels.contains(&"Alpha project 12".to_owned()));
        assert!(labels.contains(&"Alpha project 15".to_owned()));
        assert!(!labels.iter().any(|label| label.contains("Beta project")));
        assert!(labels.contains(&"Verification time is not reported for this page.".to_owned()));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn rag_workspace_page_requires_the_canonical_success_wrapper() {
        assert_eq!(workspace_inventory_state(None), "not_loaded");
        assert_eq!(
            workspace_inventory_state(Some(&json!({"success": false}))),
            "unavailable"
        );
        assert_eq!(
            workspace_inventory_state(Some(&json!({"success": true, "workspaces": []}))),
            "loaded"
        );
        assert_eq!(
            workspace_inventory_state(Some(&json!({"workspaces": []}))),
            "unknown"
        );
    }

    #[test]
    fn rag_workspace_review_label_discloses_page_scope() {
        assert_eq!(WORKSPACE_REVIEW_LABEL, "Review this page");
    }
}

#[cfg(test)]
#[path = "models_paging_tests.rs"]
mod paging_tests;
