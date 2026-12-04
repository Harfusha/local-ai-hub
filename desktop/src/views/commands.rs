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

fn command_recent_rows(snapshot: &Value, locale: crate::settings::Locale) -> Option<Vec<String>> {
    let recent = snapshot.get("commands")?.get("recent")?.as_array()?;
    Some(
        recent
            .iter()
            .take(24)
            .map(|entry| {
                let class: String = entry
                    .get("class")
                    .and_then(Value::as_str)
                    .unwrap_or(translations::text(locale, "command"))
                    .chars()
                    .take(40)
                    .collect();
                let outcome = match entry.get("outcome").and_then(Value::as_str) {
                    Some("succeeded") => "succeeded",
                    Some("failed") => "failed",
                    Some("cancelled") => "cancelled",
                    Some("timed_out") => "timed out",
                    _ => "unknown",
                };
                let duration = entry
                    .get("duration_ms")
                    .and_then(Value::as_u64)
                    .map(|ms| format!("{ms} ms"))
                    .unwrap_or_else(|| translations::text(locale, "duration unavailable").into());
                let age = entry
                    .get("age_ms")
                    .and_then(Value::as_u64)
                    .map(|ms| {
                        if locale == crate::settings::Locale::Czech {
                            format!("před {ms} ms")
                        } else {
                            format!("{ms} ms ago")
                        }
                    })
                    .unwrap_or_else(|| translations::text(locale, "age unavailable").into());
                format!("{class} · {outcome} · {duration} · {age}")
            })
            .collect(),
    )
}

fn path_picker_label(kind: &str, locale: crate::settings::Locale) -> Option<&'static str> {
    match kind {
        "file" => Some(translations::text(locale, "Choose file…")),
        "directory" => Some(translations::text(locale, "Choose folder…")),
        _ => None,
    }
}

fn command_feed(
    ui: &mut egui::Ui,
    title: &str,
    subtitle: &str,
    rows: Option<Vec<String>>,
    empty: &str,
    unavailable: &str,
    locale: crate::settings::Locale,
) {
    theme::card(ui).show(ui, |ui| {
        ui.set_width(ui.available_width());
        theme::section_heading(ui, title, subtitle);
        match rows {
            Some(rows) if rows.is_empty() => {
                ui.small(empty);
            }
            Some(rows) => {
                for (index, row) in rows.iter().enumerate() {
                    if index > 0 {
                        ui.separator();
                    }
                    let parts: Vec<_> = row.split(" · ").collect();
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(parts.first().copied().unwrap_or(row));
                        if let Some(status) = parts.get(1) {
                            let color = match *status {
                                "succeeded" => theme::status_color(ui, Some(true)),
                                "failed" | "timed out" => ui.visuals().error_fg_color,
                                "running" => theme::accent(ui),
                                _ => theme::muted(ui),
                            };
                            let label = match *status {
                                "succeeded" => translations::text(locale, "succeeded"),
                                "failed" => translations::text(locale, "failed"),
                                "cancelled" => translations::text(locale, "cancelled"),
                                "timed out" => translations::text(locale, "timed out"),
                                "running" => translations::text(locale, "running"),
                                _ => *status,
                            };
                            theme::badge(ui, label, color);
                        }
                        for detail in parts.iter().skip(2) {
                            ui.small(*detail);
                        }
                    });
                }
            }
            None => {
                ui.small(unavailable);
            }
        }
    });
}

fn command_active_feed(
    ui: &mut egui::Ui,
    snapshot: Option<&Value>,
    locale: crate::settings::Locale,
) {
    theme::card(ui).show(ui, |ui| {
        ui.set_width(ui.available_width());
        theme::section_heading(
            ui,
            translations::text(locale, "Running commands"),
            translations::text(locale, "Commands currently executing"),
        );
        match snapshot
            .and_then(|snapshot| snapshot.get("commands")?.get("active")?.as_array())
        {
            Some(commands) if commands.is_empty() => {
                ui.small(translations::text(locale, "No commands running."));
            }
            Some(commands) => {
                for (index, command) in commands.iter().enumerate() {
                    let class: String = command
                        .get("class")
                        .and_then(Value::as_str)
                        .unwrap_or(translations::text(locale, "command"))
                        .chars()
                        .take(40)
                        .collect();
                    let age = command
                        .get("age_ms")
                        .and_then(Value::as_u64)
                        .map(|age| format!("{age} ms"))
                        .unwrap_or_else(|| translations::text(locale, "age unavailable").into());
                    let timeout = command
                        .get("timeout_seconds")
                        .and_then(Value::as_u64)
                        .map(|seconds| format!("{seconds} s"))
                        .or_else(|| {
                            command
                                .get("timeout_ms")
                                .and_then(Value::as_u64)
                                .map(|milliseconds| format!("{milliseconds} ms"))
                        })
                        .unwrap_or_else(|| translations::text(locale, "Not reported").into());
                    if index > 0 {
                        ui.separator();
                    }
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(&class);
                        let accent = theme::accent(ui);
                        theme::badge(
                            ui,
                            translations::text(locale, "running"),
                            accent,
                        );
                        ui.small(&age);
                    });
                    egui::CollapsingHeader::new(translations::text(locale, "Details"))
                        .id_salt(("active_command_details", index))
                        .show(ui, |ui| {
                            for (label, value) in [
                                ("Execution class", class.as_str()),
                                ("Status", translations::text(locale, "running")),
                                ("Age", age.as_str()),
                                ("Timeout", timeout.as_str()),
                            ] {
                                ui.label(format!(
                                    "{}: {value}",
                                    translations::text(locale, label)
                                ));
                            }
                            ui.small(translations::text(
                                locale,
                                "Command text and working directory are hidden because they may contain secrets.",
                            ));
                        });
                }
            }
            None => {
                ui.small(translations::text(
                    locale,
                    "Running command details unavailable in the current snapshot.",
                ));
            }
        }
    });
}

impl Desktop {
    pub(super) fn commands(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Commands" {
            theme::section_heading(
                ui,
                translations::text(self.locale, "Command broker activity"),
                translations::text(
                    self.locale,
                    "Running work, execution history and the reasons commands were blocked.",
                ),
            );
            if catalog_has_operation(&self.operator_catalog, "Supervisor status")
                && ui
                    .button(translations::text(self.locale, "Read supervisor status"))
                    .clicked()
            {
                self.run_operator_operation(
                    ctx,
                    "Supervisor status",
                    Value::Object(Default::default()),
                );
            }
            let snapshot = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Commands");
            let metrics = snapshot.map(command_metrics).unwrap_or_default();
            if metrics.is_empty() {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "Waiting for command counters"),
                    translations::text(
                        self.locale,
                        "Command counters unavailable in the current snapshot.",
                    ),
                );
            } else {
                let metric_columns = if ui.available_width() >= 600.0 {
                    metrics.len()
                } else {
                    1
                };
                ui.columns(metric_columns, |columns| {
                    for (index, (label, count)) in metrics.into_iter().enumerate() {
                        let ui = &mut columns[index % metric_columns];
                        let color = if label == "Blocked" {
                            ui.visuals().warn_fg_color
                        } else {
                            theme::accent(ui)
                        };
                        theme::metric(
                            ui,
                            translations::text(self.locale, label),
                            &count,
                            translations::text(self.locale, "Reported by the command broker"),
                            color,
                        );
                    }
                });
            }
            command_active_feed(ui, snapshot, self.locale);
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Blocked command reasons"),
                    translations::text(
                        self.locale,
                        "Share of the reported blocked commands, grouped by reason.",
                    ),
                );
                match snapshot.and_then(command_blocked_reasons) {
                    Some(rows) if rows.is_empty() => {
                        ui.small(translations::text(
                            self.locale,
                            "No blocked commands reported.",
                        ));
                    }
                    Some(rows) => {
                        let counts: Vec<_> = rows
                            .iter()
                            .filter_map(|row| {
                                row.rsplit_once(": ").and_then(|(reason, count)| {
                                    count.parse::<u64>().ok().map(|count| (reason, count))
                                })
                            })
                            .collect();
                        let total: f64 = counts.iter().map(|(_, count)| *count as f64).sum();
                        for (reason, count) in counts {
                            ui.horizontal_wrapped(|ui| {
                                ui.label(reason);
                                let presentation_color = ui.visuals().warn_fg_color;
                                theme::badge(ui, &count.to_string(), presentation_color);
                            });
                            let fraction = if total > 0.0 {
                                count as f64 / total
                            } else {
                                0.0
                            };
                            ui.add(
                                egui::ProgressBar::new(fraction as f32)
                                    .desired_width(ui.available_width())
                                    .desired_height(7.0)
                                    .fill(ui.visuals().warn_fg_color),
                            );
                        }
                    }
                    None => {
                        ui.small(translations::text(
                            self.locale,
                            "Blocked command reasons unavailable in the current snapshot.",
                        ));
                    }
                }
            });
            command_feed(
                ui,
                translations::text(self.locale, "Recent executions"),
                translations::text(self.locale, "Latest retained command results"),
                snapshot.and_then(|snapshot| command_recent_rows(snapshot, self.locale)),
                translations::text(self.locale, "No recent command executions."),
                translations::text(
                    self.locale,
                    "Command execution history unavailable in the current snapshot.",
                ),
                self.locale,
            );
        }
        if self.current() == "Worktrees" {
            self.worktrees(ui);
        }
        if self.current() == "Approved actions" {
            self.approved_actions(ui, ctx);
        }
    }

    fn approved_actions(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            theme::section_heading(
                ui,
                translations::text(self.locale, "Run an action"),
                translations::text(
                    self.locale,
                    "Choose an operation, fill its inputs and review the result.",
                ),
            );
            self.approved_action_form(ui, ctx);
        });
    }

    fn approved_action_form(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.small(translations::text(self.locale, "Run named local operator actions from the fixed catalog. No shell or executable input."));
        if self.operator_catalog.is_empty() {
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
            if ui.button(button).clicked() {
                self.refresh(ctx);
            }
            return;
        }

        let operations = self.operator_catalog.clone();
        if !operations
            .iter()
            .any(|operation| operation["name"].as_str() == Some(&self.operator_operation))
        {
            self.operator_operation = operations
                .first()
                .and_then(|operation| operation["name"].as_str())
                .unwrap_or_default()
                .to_owned();
        }
        let previous_operation = self.operator_operation.clone();
        egui::ComboBox::from_label(translations::text(self.locale, "Approved operation"))
            .selected_text(&self.operator_operation)
            .show_ui(ui, |ui| {
                for operation in &operations {
                    if let Some(name) = operation["name"].as_str() {
                        ui.selectable_value(&mut self.operator_operation, name.to_owned(), name);
                    }
                }
            });
        if self.operator_operation != previous_operation {
            self.operator_values.clear();
        }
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
            let label = field["label"].as_str().unwrap_or(name);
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
                            .selected_text(&value)
                            .show_ui(ui, |ui| {
                                for choice in &choices {
                                    if let Some(choice) = choice.as_str() {
                                        ui.selectable_value(&mut value, choice.to_owned(), choice);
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
        if ui
            .add_enabled(
                enabled,
                egui::Button::new(translations::text(self.locale, "Run approved action")),
            )
            .clicked()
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
        command_active_rows, command_blocked_reasons, command_metrics, command_recent_rows,
        path_picker_label, view_destination, Desktop,
    };
    use eframe::egui;
    use serde_json::json;
    use std::collections::BTreeMap;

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
            let mut app = Desktop::new();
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
    fn approved_actions_distinguish_unloaded_from_loaded_empty_catalog() {
        let mut app = Desktop::new();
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
    fn active_command_details_are_reachable_and_redact_command_and_path() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Commands").unwrap();
        app.snapshot_view = "Commands".into();
        app.snapshot = Some(json!({"commands": {"active": [{
            "class": "write", "age_ms": 1200, "timeout_ms": 30000,
            "command": "secret --token value", "args": ["--password", "private-arg-7d"],
            "cwd": "C:/private/worktree"
        }]}}));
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
        let details = update
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::DisclosureTriangle
                    && node.label() == Some("Details")
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| {
                panic!("running command has no accessible Details control: {tree:?}")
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
        for expected in ["write", "running", "Execution class:", "Age:", "Timeout:"] {
            assert!(
                labels.iter().any(|label| label.contains(expected)),
                "missing safe detail {expected}: {labels:?}"
            );
        }
        for secret in [
            "secret --token value",
            "--password",
            "private-arg-7d",
            "C:/private/worktree",
        ] {
            assert!(
                !labels.iter().any(|label| label.contains(secret)),
                "leaked {secret}"
            );
        }
    }

    #[test]
    fn command_snapshot_displays_redacted_recent_execution_history() {
        let snapshot = json!({"commands": {"recent": [{
            "class": "validation", "outcome": "succeeded", "execution_id": "1234567890abcdef",
            "duration_ms": 83, "age_ms": 2300, "command": "secret --token value"
        }]}});
        assert_eq!(
            command_recent_rows(&snapshot, crate::settings::Locale::English),
            Some(vec![
                "validation · succeeded · 83 ms · 2300 ms ago".to_owned()
            ])
        );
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
