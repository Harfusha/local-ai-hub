use super::super::*;

#[path = "i18n/requests.rs"]
mod translations;

fn request_action_counts(snapshot: &Value) -> (usize, BTreeMap<String, usize>) {
    let Some(table) = records::records("Requests", snapshot) else {
        return (0, BTreeMap::new());
    };
    let total = table.values.len();
    let counts = table
        .values
        .into_iter()
        .filter_map(|row| row.get("action").and_then(Value::as_str))
        .filter(|action| !action.is_empty())
        .fold(BTreeMap::new(), |mut counts, action| {
            *counts.entry(action.to_owned()).or_default() += 1;
            counts
        });
    (total, counts)
}

fn request_action_label(locale: crate::settings::Locale, action: &str) -> String {
    translations::request_action_label(locale, action)
}

const TRACE_SEARCH_SCOPE_NOTICE: &str = "Trace search filters the full retained set before paging. Results still honor the selected request ID and other filters.";

fn trace_content_label(field: &str, locale: crate::settings::Locale) -> &'static str {
    match field {
        "request" => translations::text(locale, "Request input"),
        "effective_payload" => translations::text(locale, "Effective input"),
        "output" => translations::text(locale, "Operation output"),
        "response" => translations::text(locale, "Response output"),
        _ if field.starts_with("event:") => translations::text(locale, "Event payload"),
        _ => translations::text(locale, "Unknown field"),
    }
}

fn endpoint_latency_ms(locale: crate::settings::Locale, value: &Value) -> String {
    value
        .as_f64()
        .filter(|value| value.is_finite() && *value >= 0.0)
        .map(|value| format!("{value:.1} ms"))
        .unwrap_or_else(|| translations::text(locale, "unknown").into())
}

fn work_order_status_label(locale: crate::settings::Locale, status: &str) -> &'static str {
    let label = match status {
        "" => "All states",
        "queued" => "Queued",
        "planning" => "Planning",
        "executing" => "In progress",
        "integrating" => "Integrating",
        "verifying" => "Verifying",
        "needs_agent" => "Needs an agent",
        "partial" => "Partial",
        "complete" => "Completed",
        "failed" => "Failed",
        "cancelled" => "Cancelled",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

fn endpoint_scope_label(locale: crate::settings::Locale, scope: &str) -> &str {
    match scope {
        "all" => translations::text(locale, "All"),
        "active" if locale == crate::settings::Locale::Czech => "Aktivní",
        "unused" if locale == crate::settings::Locale::Czech => "Nepoužívané",
        "active" => "Active",
        "unused" => "Unused",
        _ => translations::text(locale, "Unknown"),
    }
}

fn endpoint_sort_label(locale: crate::settings::Locale, key: &str) -> String {
    if matches!(
        key,
        "name" | "type" | "calls" | "success_rate" | "p50_ms" | "p95_ms" | "p99_ms"
    ) {
        records::localized_column_label(locale, key)
    } else {
        translations::text(locale, "Unknown").into()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum EndpointSummaryAction {
    All,
    Unused,
    Slow,
    Failing,
}

fn endpoint_count(snapshot: &Value, key: &str) -> Option<u64> {
    if snapshot["success"] == false || snapshot["available"] == false {
        return None;
    }
    snapshot[key].as_u64()
}

fn render_endpoint_summary(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
    all_projects: bool,
    enabled: bool,
) -> Option<EndpointSummaryAction> {
    theme::section_heading(
        ui,
        translations::text(locale, "Endpoint totals"),
        translations::text(
            locale,
            "Counts since reset; slow and failing groups can overlap.",
        ),
    );
    let Some(snapshot) = snapshot else {
        ui.weak(translations::text(locale, "Endpoint totals are loading."));
        return None;
    };
    if snapshot["success"] == false {
        ui.weak(translations::text(
            locale,
            "Endpoint totals could not be loaded.",
        ));
        return None;
    }
    if snapshot["available"] == false {
        ui.weak(translations::text(
            locale,
            "Endpoint totals are unavailable.",
        ));
        return None;
    }
    ui.horizontal_wrapped(|ui| {
        ui.strong(translations::text(
            locale,
            if all_projects {
                "All projects"
            } else {
                "Current repository"
            },
        ));
        ui.label(translations::text(
            locale,
            if snapshot["window"] == "stored_since_reset" {
                "Stored since reset"
            } else {
                "Count window unavailable"
            },
        ));
    });

    let card_width = ((ui.available_width() - 12.0) / 2.0).clamp(150.0, 260.0);
    let mut selected = None;
    ui.horizontal_wrapped(|ui| {
        for (action, key, label) in [
            (EndpointSummaryAction::All, "total_items", "Tracked items"),
            (EndpointSummaryAction::Unused, "unused_count", "Unused"),
            (EndpointSummaryAction::Slow, "slow_count", "Slow"),
            (EndpointSummaryAction::Failing, "failing_count", "Failing"),
        ] {
            let count = endpoint_count(snapshot, key).map_or_else(
                || translations::text(locale, "Unavailable").to_owned(),
                |count| count.to_string(),
            );
            if ui
                .add_enabled(
                    enabled && endpoint_count(snapshot, key).is_some(),
                    egui::Button::new(format!("{} · {count}", translations::text(locale, label)))
                        .min_size(egui::vec2(card_width, 44.0)),
                )
                .clicked()
            {
                selected = Some(action);
            }
        }
    });
    selected
}

fn apply_endpoint_summary_action(
    action: EndpointSummaryAction,
    scope: &mut String,
    sort: &mut String,
    descending: &mut bool,
) {
    match action {
        EndpointSummaryAction::All => {
            *scope = "all".into();
            *sort = "calls".into();
            *descending = true;
        }
        EndpointSummaryAction::Unused => {
            *scope = "unused".into();
            *sort = "calls".into();
            *descending = true;
        }
        EndpointSummaryAction::Slow => {
            *scope = "active".into();
            *sort = "p95_ms".into();
            *descending = true;
        }
        EndpointSummaryAction::Failing => {
            *scope = "active".into();
            *sort = "success_rate".into();
            *descending = false;
        }
    }
}

fn request_state_color(ui: &egui::Ui, state: &str) -> egui::Color32 {
    match state {
        "done" | "complete" | "completed" | "Succeeded" => theme::status_color(ui, Some(true)),
        "running" | "executing" | "integrating" | "verifying" | "planning" => theme::accent(ui),
        "failed" | "Failed" | "Error" => ui.visuals().error_fg_color,
        "cancelled" | "expired" | "outcome_unknown" | "Outcome unknown" | "needs_agent" => {
            ui.visuals().warn_fg_color
        }
        _ => theme::muted(ui),
    }
}

fn retained_result_outcome(result: &Result<Value, String>) -> &'static str {
    match result {
        result if result_outcome_unknown(result) => "Outcome unknown",
        Ok(value) if value["success"] == true => "Succeeded",
        Ok(value) if value["success"] == false => "Failed",
        Ok(_) => "Response received",
        Err(_) => "Error",
    }
}

#[cfg(test)]
fn retained_result_summary(result: &Result<Value, String>) -> String {
    retained_result_summary_locale(result, crate::settings::Locale::English)
}

fn retained_result_summary_locale(
    result: &Result<Value, String>,
    locale: crate::settings::Locale,
) -> String {
    match result {
        result if result_outcome_unknown(result) => translations::text(
            locale,
            "The operation outcome could not be confirmed. Refresh to verify its current state.",
        )
        .into(),
        Err(_) => translations::text(
            locale,
            "The operation failed. Refresh to retry or verify its current state.",
        )
        .into(),
        Ok(value) if value["success"] == false => translations::text(
            locale,
            "The service reported a failure. Refresh to inspect the current state.",
        )
        .into(),
        Ok(value) => {
            for key in ["total", "count", "created", "updated"] {
                if let Some(count) = value.get(key).and_then(Value::as_u64) {
                    return format!("{key}: {count}");
                }
            }
            translations::text(
                locale,
                "Response received. No additional safe summary is available.",
            )
            .into()
        }
    }
}

impl Desktop {
    pub(crate) fn request_action_title(&self, action: &str) -> String {
        translations::known_request_action_label(self.locale, action)
            .unwrap_or_else(|| {
                let fallback = if action.trim().is_empty() {
                    "Request"
                } else {
                    "Other action"
                };
                translations::text(self.locale, fallback)
            })
            .to_owned()
    }

    fn render_retained_results(&self, ui: &mut egui::Ui) {
        if self.background_results.is_empty() {
            return;
        }
        theme::section_heading(
            ui,
            &translations::text(self.locale, "Retained background results ({})")
                .replace("{}", &self.background_results.len().to_string()),
            translations::text(
                self.locale,
                "Showing up to eight recent results. Open Operations in the status bar to review more.",
            ),
        );
        egui::ScrollArea::vertical()
            .id_salt("request_retained_results")
            .max_height(180.0)
            .show(ui, |ui| {
                for result in self.background_results.values().rev().take(8) {
                    let outcome = retained_result_outcome(&result.result);
                    let scope = if result.scope_id != self.scope_id {
                        translations::text(self.locale, "previous repository scope")
                    } else if result.view_id == self.view_id {
                        translations::text(self.locale, "current view")
                    } else {
                        translations::text(self.locale, "previous view")
                    };
                    theme::card(ui).inner_margin(12).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            ui.strong(&result.label);
                            theme::badge(
                                ui,
                                translations::text(self.locale, outcome),
                                request_state_color(ui, outcome),
                            );
                            ui.small(scope);
                        });
                        ui.add(
                            egui::Label::new(retained_result_summary_locale(
                                &result.result,
                                self.locale,
                            ))
                            .wrap(),
                        );
                    });
                }
                let remaining = self.background_results.len().saturating_sub(8);
                if remaining > 0 {
                    ui.small(
                        translations::text(
                            self.locale,
                            "{} older results omitted from this panel.",
                        )
                        .replace("{}", &remaining.to_string()),
                    );
                }
            });
        ui.add_space(12.0);
    }

    fn render_endpoint_benchmarks(&self, ui: &mut egui::Ui) {
        let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Endpoint analytics")
        else {
            return;
        };
        let latency = records::endpoint_latency_rows(snapshot, &self.endpoint_type);
        let traffic = records::endpoint_traffic_rows(snapshot, &self.endpoint_type);
        ui.separator();
        for (latency_table, heading, empty, rows) in [
            (
                true,
                "Latency · highest p95",
                "No active endpoints with measured p95 latency.",
                latency,
            ),
            (
                false,
                "Traffic · most calls",
                "No active endpoints with measured calls.",
                traffic,
            ),
        ] {
            ui.heading(translations::text(self.locale, heading));
            if rows.is_empty() {
                ui.weak(translations::text(self.locale, empty));
                continue;
            }
            if latency_table {
                ui.small(translations::text(
                    self.locale,
                    "p95 is the time within which 95% of requests finished.",
                ));
            }
            let width = ui.available_width();
            let wide = width >= 500.0;
            let name_width = if wide { width * 0.42 } else { width };
            let values_width = if wide {
                width - name_width - 12.0
            } else {
                width
            };
            egui::Grid::new(("endpoint_benchmarks", latency_table))
                .num_columns(if wide { 2 } else { 1 })
                .spacing([12.0, 4.0])
                .striped(wide)
                .show(ui, |ui| {
                    for item in rows {
                        let kind = match item["type"].as_str() {
                            Some("endpoint") => "HTTP",
                            Some("mcp") => "MCP",
                            _ => translations::text(self.locale, "Unknown type"),
                        };
                        let name = item["name"]
                            .as_str()
                            .unwrap_or_else(|| translations::text(self.locale, "Unnamed endpoint"));
                        let name = format!("{kind} · {name}");
                        let label =
                            egui::Label::new(egui::RichText::new(&name).strong()).truncate();
                        ui.add_sized([name_width, 0.0], label).on_hover_text(&name);
                        if !wide {
                            ui.end_row();
                        }
                        let values = if latency_table {
                            format!(
                                "p50 {} · p95 {} · p99 {}",
                                endpoint_latency_ms(self.locale, &item["p50_ms"]),
                                endpoint_latency_ms(self.locale, &item["p95_ms"]),
                                endpoint_latency_ms(self.locale, &item["p99_ms"]),
                            )
                        } else {
                            let calls = item["calls"].as_u64().unwrap_or_default();
                            let success = item["success_rate"]
                                .as_f64()
                                .filter(|value| value.is_finite() && (0.0..=100.0).contains(value));
                            let success_text = success.map_or_else(
                                || translations::text(self.locale, "success unknown").into(),
                                |value| {
                                    format!(
                                        "{} {value:.1}%",
                                        translations::text(self.locale, "success")
                                    )
                                },
                            );
                            format!(
                                "{calls} {} · {success_text}",
                                translations::text(self.locale, "calls")
                            )
                        };
                        ui.add_sized([values_width, 0.0], egui::Label::new(values).wrap());
                        ui.end_row();
                    }
                });
            ui.add_space(6.0);
        }
    }

    pub(super) fn requests(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.render_retained_results(ui);
        if self.current() == "Recovery journal" {
            ui.small(translations::text(
                self.locale,
                "Retained request metadata. Request payloads and response bodies are never listed.",
            ));
            let previous_state = self.recovery_journal_state.clone();
            let previous_action = self.recovery_journal_action.clone();
            let previous_period = self.recovery_journal_since_seconds;
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(
                    self.locale,
                    "Recovery journal state",
                ))
                .selected_text(if self.recovery_journal_state.is_empty() {
                    translations::text(self.locale, "All states")
                } else {
                    &self.recovery_journal_state
                })
                .show_ui(ui, |ui| {
                    for state in ["", "running", "done", "failed", "abandoned"] {
                        ui.selectable_value(
                            &mut self.recovery_journal_state,
                            state.into(),
                            if state.is_empty() {
                                translations::text(self.locale, "All states")
                            } else {
                                state
                            },
                        );
                    }
                });
                let label = ui.label(translations::text(self.locale, "Exact action"));
                ui.add(
                    egui::TextEdit::singleline(&mut self.recovery_journal_action)
                        .char_limit(128)
                        .hint_text(translations::text(self.locale, "Exact action")),
                )
                .labelled_by(label.id);
                egui::ComboBox::from_label(translations::text(
                    self.locale,
                    "Recovery journal period",
                ))
                .selected_text(match self.recovery_journal_since_seconds {
                    3600 => translations::text(self.locale, "Last hour"),
                    86400 => translations::text(self.locale, "Last 24 hours"),
                    604800 => translations::text(self.locale, "Last 7 days"),
                    2592000 => translations::text(self.locale, "Last 30 days"),
                    _ => translations::text(self.locale, "All time"),
                })
                .show_ui(ui, |ui| {
                    for (seconds, label) in [
                        (0, translations::text(self.locale, "All time")),
                        (3600, translations::text(self.locale, "Last hour")),
                        (86400, translations::text(self.locale, "Last 24 hours")),
                        (604800, translations::text(self.locale, "Last 7 days")),
                        (2592000, translations::text(self.locale, "Last 30 days")),
                    ] {
                        ui.selectable_value(
                            &mut self.recovery_journal_since_seconds,
                            seconds,
                            label,
                        );
                    }
                });
            });
            ui.horizontal_wrapped(|ui| {
                let next = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Recovery journal")
                    .and_then(|snapshot| snapshot["next_offset"].as_i64());
                let newer = ui
                    .add_enabled(
                        self.recovery_journal_offset > 0,
                        egui::Button::new(translations::text(self.locale, "Newer requests")),
                    )
                    .clicked();
                let older = ui
                    .add_enabled(
                        next.is_some(),
                        egui::Button::new(translations::text(self.locale, "Older requests")),
                    )
                    .clicked();
                if previous_state != self.recovery_journal_state
                    || previous_action != self.recovery_journal_action
                    || previous_period != self.recovery_journal_since_seconds
                {
                    self.recovery_journal_offset = 0;
                    self.clear_response();
                    self.refresh(ctx);
                } else if newer {
                    self.recovery_journal_offset =
                        (self.recovery_journal_offset - self.recovery_journal_limit).max(0);
                    self.clear_response();
                    self.refresh(ctx);
                } else if older {
                    self.recovery_journal_offset = next.expect("enabled only with next offset");
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
        }
        if self.current() == "Requests" {
            if self.snapshot_view == "Requests"
                && self
                    .snapshot
                    .as_ref()
                    .is_some_and(|snapshot| snapshot["enabled"] == false)
            {
                let mut open_settings = false;
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "Request history is off."));
                    open_settings = theme::quiet_button(
                        ui,
                        translations::text(self.locale, "Open telemetry settings"),
                    )
                    .clicked();
                });
                if open_settings {
                    self.open_telemetry_settings(ctx);
                    return;
                }
            } else {
                ui.small(translations::text(
                    self.locale,
                    "Search and filters apply to the requests loaded on this page.",
                ));
            }
            ui.horizontal_wrapped(|ui| {
                let previous = self.telemetry_limit;
                egui::ComboBox::from_label(translations::text(self.locale, "Request page size"))
                    .selected_text(format!(
                        "{} {}",
                        self.telemetry_limit,
                        translations::text(self.locale, "rows")
                    ))
                    .show_ui(ui, |ui| {
                        for limit in [50, 100, 250] {
                            ui.selectable_value(
                                &mut self.telemetry_limit,
                                limit,
                                format!("{} {}", limit, translations::text(self.locale, "rows")),
                            );
                        }
                    });
                let next = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Requests")
                    .filter(|v| v["has_more"] == true)
                    .and_then(|v| v["next_cursor"].as_i64())
                    .filter(|next| {
                        *next > 0 && (self.telemetry_before == 0 || *next < self.telemetry_before)
                    });
                let newest = ui
                    .add_enabled(
                        self.telemetry_before != 0,
                        egui::Button::new(translations::text(self.locale, "Newest requests")),
                    )
                    .clicked();
                let newer = ui
                    .add_enabled(
                        !self.telemetry_page_back.is_empty(),
                        egui::Button::new(translations::text(self.locale, "Newer requests")),
                    )
                    .clicked();
                let older = ui
                    .add_enabled(
                        next.is_some(),
                        egui::Button::new(translations::text(self.locale, "Older requests")),
                    )
                    .clicked();
                if newest || previous != self.telemetry_limit {
                    self.reset_telemetry_paging();
                    self.clear_response();
                    self.refresh(ctx);
                } else if newer {
                    if self.telemetry_page_newer() {
                        self.clear_response();
                        self.refresh(ctx);
                    }
                } else if older {
                    self.telemetry_page_older(next.expect("enabled only with cursor"));
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
        }
        if self.current() == "Telemetry history" {
            ui.small(translations::text(self.locale, "Installation-wide retained diagnostic events. The search applies to the loaded page only."));
            ui.horizontal_wrapped(|ui| {
                let previous = self.telemetry_limit;
                egui::ComboBox::from_label(translations::text(self.locale, "Telemetry page size"))
                    .selected_text(format!(
                        "{} {}",
                        self.telemetry_limit,
                        translations::text(self.locale, "rows")
                    ))
                    .show_ui(ui, |ui| {
                        for limit in [50, 100, 250] {
                            ui.selectable_value(
                                &mut self.telemetry_limit,
                                limit,
                                format!("{} {}", limit, translations::text(self.locale, "rows")),
                            );
                        }
                    });
                let next = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Telemetry history")
                    .filter(|v| v["has_more"] == true)
                    .and_then(|v| v["next_cursor"].as_i64())
                    .filter(|next| {
                        *next > 0 && (self.telemetry_before == 0 || *next < self.telemetry_before)
                    });
                let newest = ui
                    .button(translations::text(self.locale, "Newest page"))
                    .clicked();
                let newer = ui
                    .add_enabled(
                        !self.telemetry_page_back.is_empty(),
                        egui::Button::new(translations::text(self.locale, "Newer page")),
                    )
                    .clicked();
                let older = ui
                    .add_enabled(
                        next.is_some(),
                        egui::Button::new(translations::text(self.locale, "Older page")),
                    )
                    .clicked();
                if newest || previous != self.telemetry_limit {
                    self.reset_telemetry_paging();
                    self.clear_response();
                    self.refresh(ctx);
                } else if newer {
                    if self.telemetry_page_newer() {
                        self.clear_response();
                        self.refresh(ctx);
                    }
                } else if older {
                    self.telemetry_page_older(next.expect("enabled only with cursor"));
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
            return;
        }
        if matches!(self.current(), "Async jobs" | "Work orders") {
            let async_job = self.current() == "Async jobs";
            let op = if async_job { "async_job" } else { "work_order" };
            if async_job {
                ui.small(format!(
                    "{}: {}",
                    translations::text(
                        self.locale,
                        "Inventory is limited to the selected repository"
                    ),
                    self.repo
                ));
                let previous_state = self.async_job_state.clone();
                let previous_action = self.async_job_action.clone();
                let previous_period = self.async_job_since_seconds;
                let previous_limit = self.async_job_limit;
                let previous_sort = self.async_job_sort.clone();
                let previous_descending = self.async_job_descending;
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_label(translations::text(self.locale, "Async job state"))
                        .selected_text(if self.async_job_state.is_empty() {
                            translations::text(self.locale, "All states").to_owned()
                        } else {
                            translations::async_job_state_label(self.locale, &self.async_job_state)
                        })
                        .show_ui(ui, |ui| {
                            for state in [
                                "",
                                "queued",
                                "running",
                                "done",
                                "failed",
                                "cancelled",
                                "expired",
                                "outcome_unknown",
                            ] {
                                ui.selectable_value(
                                    &mut self.async_job_state,
                                    state.into(),
                                    if state.is_empty() {
                                        translations::text(self.locale, "All states").to_owned()
                                    } else {
                                        translations::async_job_state_label(self.locale, state)
                                    },
                                );
                            }
                        });
                    egui::ComboBox::from_label(translations::text(self.locale, "Async job action"))
                        .selected_text(if self.async_job_action.is_empty() {
                            translations::text(self.locale, "All actions").to_owned()
                        } else {
                            translations::async_job_action_label(
                                self.locale,
                                &self.async_job_action,
                            )
                        })
                        .show_ui(ui, |ui| {
                            for action in [
                                "",
                                "delegate",
                                "reason",
                                "review",
                                "review_diff",
                                "second_opinion",
                                "compress",
                                "route",
                                "batch",
                                "speculative_lint",
                                "rag_index",
                            ] {
                                ui.selectable_value(
                                    &mut self.async_job_action,
                                    action.into(),
                                    if action.is_empty() {
                                        translations::text(self.locale, "All actions").to_owned()
                                    } else {
                                        translations::async_job_action_label(self.locale, action)
                                    },
                                );
                            }
                        });
                    egui::ComboBox::from_label(translations::text(self.locale, "Async job period"))
                        .selected_text(match self.async_job_since_seconds {
                            3600 => translations::text(self.locale, "Last hour"),
                            86400 => translations::text(self.locale, "Last 24 hours"),
                            604800 => translations::text(self.locale, "Last 7 days"),
                            2592000 => translations::text(self.locale, "Last 30 days"),
                            _ => translations::text(self.locale, "All time"),
                        })
                        .show_ui(ui, |ui| {
                            for (seconds, label) in [
                                (0, translations::text(self.locale, "All time")),
                                (3600, translations::text(self.locale, "Last hour")),
                                (86400, translations::text(self.locale, "Last 24 hours")),
                                (604800, translations::text(self.locale, "Last 7 days")),
                                (2592000, translations::text(self.locale, "Last 30 days")),
                            ] {
                                ui.selectable_value(
                                    &mut self.async_job_since_seconds,
                                    seconds,
                                    label,
                                );
                            }
                        });
                    egui::ComboBox::from_label(translations::text(
                        self.locale,
                        "Async job page size",
                    ))
                    .selected_text(format!(
                        "{} {}",
                        self.async_job_limit,
                        translations::text(self.locale, "rows")
                    ))
                    .show_ui(ui, |ui| {
                        for limit in [25, 50, 100] {
                            ui.selectable_value(
                                &mut self.async_job_limit,
                                limit,
                                format!("{} {}", limit, translations::text(self.locale, "rows")),
                            );
                        }
                    });
                    egui::ComboBox::from_label(translations::text(self.locale, "Async job sort"))
                        .selected_text(match self.async_job_sort.as_str() {
                            "updated_at" => translations::text(self.locale, "Last updated"),
                            "state" => translations::text(self.locale, "State"),
                            "action" => translations::text(self.locale, "Action"),
                            _ => translations::text(self.locale, "Created"),
                        })
                        .show_ui(ui, |ui| {
                            for (sort, label) in [
                                ("created_at", translations::text(self.locale, "Created")),
                                (
                                    "updated_at",
                                    translations::text(self.locale, "Last updated"),
                                ),
                                ("state", translations::text(self.locale, "State")),
                                ("action", translations::text(self.locale, "Action")),
                            ] {
                                ui.selectable_value(&mut self.async_job_sort, sort.into(), label);
                            }
                        });
                    ui.checkbox(
                        &mut self.async_job_descending,
                        translations::text(self.locale, "Descending"),
                    );
                    let next_offset = self
                        .snapshot
                        .as_ref()
                        .filter(|_| self.snapshot_view == "Async jobs")
                        .filter(|snapshot| snapshot["has_more"] == true)
                        .and_then(|snapshot| snapshot["next_offset"].as_i64());
                    let first = ui
                        .button(translations::text(self.locale, "First page"))
                        .clicked();
                    let newer = ui
                        .add_enabled(
                            self.async_job_offset > 0,
                            egui::Button::new(translations::text(self.locale, "Newer jobs")),
                        )
                        .clicked();
                    let older = ui
                        .add_enabled(
                            next_offset.is_some(),
                            egui::Button::new(translations::text(self.locale, "Older jobs")),
                        )
                        .clicked();
                    let reset = ui
                        .button(translations::text(self.locale, "Reset filters"))
                        .clicked();
                    if reset {
                        self.reset_async_job_filters();
                        self.clear_response();
                        self.refresh(ctx);
                    } else if first
                        || previous_state != self.async_job_state
                        || previous_action != self.async_job_action
                        || previous_period != self.async_job_since_seconds
                        || previous_limit != self.async_job_limit
                        || previous_sort != self.async_job_sort
                        || previous_descending != self.async_job_descending
                    {
                        self.async_job_offset = 0;
                        self.clear_response();
                        self.refresh(ctx);
                    } else if newer {
                        self.async_job_offset =
                            (self.async_job_offset - self.async_job_limit).max(0);
                        self.clear_response();
                        self.refresh(ctx);
                    } else if older {
                        self.async_job_offset = next_offset.expect("enabled only with next offset");
                        self.clear_response();
                        self.refresh(ctx);
                    }
                });
                let jobs = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Async jobs")
                    .and_then(|snapshot| snapshot["async_jobs"].as_array())
                    .cloned()
                    .unwrap_or_default();
                let mut linked_task = None;
                let mut retry_job = None;
                if jobs.is_empty() {
                    theme::empty_state(
                        ui,
                        translations::text(self.locale, "No jobs on this page"),
                        translations::text(
                            self.locale,
                            "Adjust the state or action filter, or return to the newest jobs.",
                        ),
                    );
                }
                for job in jobs {
                    let job_id = job["job_id"].as_str().unwrap_or("").to_owned();
                    let task_id = job["task_id"].as_str().unwrap_or("").to_owned();
                    ui.push_id(&job_id, |ui| {
                        theme::card(ui).inner_margin(12).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(
                                    job["action"].as_str().unwrap_or(translations::text(
                                        self.locale,
                                        "Unknown action",
                                    )),
                                );
                                let state = job["state"].as_str().unwrap_or("Unknown state");
                                theme::badge(ui, state, request_state_color(ui, state));
                                ui.small(format!(
                                    "{} {}",
                                    translations::text(self.locale, "Attempt"),
                                    records::display(&job["attempts"])
                                ));
                            });
                            ui.horizontal_wrapped(|ui| {
                                ui.small(format!(
                                    "{} {}",
                                    translations::text(self.locale, "Created"),
                                    records::display(&job["created_at"])
                                ));
                                ui.small(format!(
                                    "{} {}",
                                    translations::text(self.locale, "Updated"),
                                    records::display(&job["updated_at"])
                                ));
                            });
                            if job["progress_available"] == true {
                                if let Some(progress) =
                                    job["progress_percent"].as_f64().filter(|value| {
                                        value.is_finite() && (0.0..=100.0).contains(value)
                                    })
                                {
                                    ui.add(
                                        egui::ProgressBar::new(progress as f32 / 100.0)
                                            .fill(theme::accent(ui))
                                            .desired_height(8.0)
                                            .text(format!("{progress:.0}%")),
                                    );
                                } else {
                                    ui.small(translations::text(
                                        self.locale,
                                        "Progress unavailable",
                                    ));
                                }
                            } else {
                                ui.small(translations::text(self.locale, "Progress unavailable"));
                            }
                            ui.horizontal_wrapped(|ui| {
                                if job["cancel_requested"] == true {
                                    theme::badge(
                                        ui,
                                        translations::text(self.locale, "Cancellation requested"),
                                        ui.visuals().warn_fg_color,
                                    );
                                }
                                if job["error_available"] == true {
                                    theme::badge(
                                        ui,
                                        translations::text(self.locale, "Error recorded"),
                                        ui.visuals().error_fg_color,
                                    );
                                }
                                if records::can_retry_async_job(&job)
                                    && ui
                                        .add_enabled(
                                            self.can_edit_context(),
                                            egui::Button::new(translations::text(
                                                self.locale,
                                                "Retry safe review",
                                            )),
                                        )
                                        .clicked()
                                {
                                    retry_job = Some(job_id.clone());
                                }
                                if ui
                                    .button(translations::text(self.locale, "Select"))
                                    .clicked()
                                {
                                    self.entity = job_id.clone();
                                }
                                if !task_id.is_empty()
                                    && ui
                                        .button(translations::text(self.locale, "Open task"))
                                        .clicked()
                                {
                                    linked_task =
                                        Some((self.repo.clone(), self.scope_id, task_id.clone()));
                                }
                            });
                            ui.add(
                                egui::Label::new(egui::RichText::new(&job_id).small().weak())
                                    .truncate(),
                            )
                            .on_hover_text(&job_id);
                        })
                    });
                }
                if let Some((root, scope_id, task_id)) = linked_task {
                    self.open_linked_task(ctx, &root, scope_id, &task_id);
                    return;
                }
                if let Some(job_id) = retry_job {
                    self.confirm(
                        translations::text(self.locale, "Retry safe review"),
                        request(
                            "async_job",
                            json!({"action":"retry","id":job_id,"root":self.repo,"confirmed":true}),
                        ),
                    );
                }
            }
            if !async_job {
                ui.small(format!(
                    "{}: {}",
                    translations::text(
                        self.locale,
                        "Inventory is limited to the selected repository"
                    ),
                    self.repo
                ));
                let previous_status = self.work_order_status.clone();
                let previous_limit = self.work_order_limit;
                let previous_sort = self.work_order_sort.clone();
                let previous_descending = self.work_order_descending;
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_label(translations::text(
                        self.locale,
                        "Work order status",
                    ))
                    .selected_text(work_order_status_label(
                        self.locale,
                        &self.work_order_status,
                    ))
                    .show_ui(ui, |ui| {
                        for status in [
                            "",
                            "queued",
                            "planning",
                            "executing",
                            "integrating",
                            "verifying",
                            "needs_agent",
                            "partial",
                            "complete",
                            "failed",
                            "cancelled",
                        ] {
                            ui.selectable_value(
                                &mut self.work_order_status,
                                status.into(),
                                work_order_status_label(self.locale, status),
                            );
                        }
                    });
                    egui::ComboBox::from_label(translations::text(
                        self.locale,
                        "Work order page size",
                    ))
                    .selected_text(format!(
                        "{} {}",
                        self.work_order_limit,
                        translations::text(self.locale, "rows")
                    ))
                    .show_ui(ui, |ui| {
                        for limit in [25, 50, 100] {
                            ui.selectable_value(
                                &mut self.work_order_limit,
                                limit,
                                format!("{} {}", limit, translations::text(self.locale, "rows")),
                            );
                        }
                    });
                    egui::ComboBox::from_label(translations::text(self.locale, "Work order sort"))
                        .selected_text(match self.work_order_sort.as_str() {
                            "updated_at" => translations::text(self.locale, "Last updated"),
                            "state" => translations::text(self.locale, "State"),
                            _ => translations::text(self.locale, "Created"),
                        })
                        .show_ui(ui, |ui| {
                            ui.selectable_value(
                                &mut self.work_order_sort,
                                "created_at".into(),
                                translations::text(self.locale, "Created"),
                            );
                            ui.selectable_value(
                                &mut self.work_order_sort,
                                "updated_at".into(),
                                translations::text(self.locale, "Last updated"),
                            );
                            ui.selectable_value(
                                &mut self.work_order_sort,
                                "state".into(),
                                translations::text(self.locale, "State"),
                            );
                        });
                    ui.checkbox(
                        &mut self.work_order_descending,
                        translations::text(self.locale, "Descending"),
                    );
                    let next_offset = self
                        .snapshot
                        .as_ref()
                        .filter(|_| self.snapshot_view == "Work orders")
                        .filter(|snapshot| snapshot["has_more"] == true)
                        .and_then(|snapshot| snapshot["next_offset"].as_i64());
                    let newest = ui
                        .button(translations::text(self.locale, "Newest work orders"))
                        .clicked();
                    let newer = ui
                        .add_enabled(
                            self.work_order_offset > 0,
                            egui::Button::new(translations::text(self.locale, "Newer work orders")),
                        )
                        .clicked();
                    let older = ui
                        .add_enabled(
                            next_offset.is_some(),
                            egui::Button::new(translations::text(self.locale, "Older work orders")),
                        )
                        .clicked();
                    let reset = ui
                        .button(translations::text(self.locale, "Reset filters"))
                        .clicked();
                    if reset {
                        self.reset_work_order_filters();
                        self.clear_response();
                        self.refresh(ctx);
                    } else if newest
                        || previous_limit != self.work_order_limit
                        || previous_status != self.work_order_status
                        || previous_sort != self.work_order_sort
                        || previous_descending != self.work_order_descending
                    {
                        self.work_order_offset = 0;
                        self.clear_response();
                        self.refresh(ctx);
                    } else if newer {
                        self.work_order_offset =
                            (self.work_order_offset - self.work_order_limit).max(0);
                        self.clear_response();
                        self.refresh(ctx);
                    } else if older {
                        self.work_order_offset =
                            next_offset.expect("enabled only with next offset");
                        self.clear_response();
                        self.refresh(ctx);
                    }
                });
                let orders = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Work orders")
                    .and_then(|snapshot| snapshot["work_orders"].as_array())
                    .cloned()
                    .unwrap_or_default();
                let mut linked_task = None;
                if orders.is_empty() {
                    theme::empty_state(
                        ui,
                        translations::text(self.locale, "No work orders on this page"),
                        translations::text(
                            self.locale,
                            "Adjust the status filter or return to the newest work orders.",
                        ),
                    );
                }
                for order in orders {
                    let work_id = order["work_id"].as_str().unwrap_or("").to_owned();
                    let task_id = order["task_id"].as_str().unwrap_or("").to_owned();
                    ui.push_id(&work_id, |ui| {
                        theme::card(ui).inner_margin(12).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.horizontal_wrapped(|ui| {
                                ui.strong(
                                    order["goal"]
                                        .as_str()
                                        .or_else(|| order["title"].as_str())
                                        .unwrap_or(translations::text(self.locale, "Work order")),
                                );
                                let state = order["state"].as_str().unwrap_or("Unknown state");
                                theme::badge(ui, state, request_state_color(ui, state));
                                ui.small(format!(
                                    "{} {}",
                                    translations::text(self.locale, "Updated"),
                                    order["updated_at"]
                                ));
                            });
                            ui.horizontal_wrapped(|ui| {
                                if ui
                                    .button(translations::text(self.locale, "Select"))
                                    .clicked()
                                {
                                    self.entity = work_id.clone();
                                }
                                if !async_job
                                    && !task_id.is_empty()
                                    && ui
                                        .button(translations::text(self.locale, "Open task"))
                                        .clicked()
                                {
                                    linked_task =
                                        Some((self.repo.clone(), self.scope_id, task_id.clone()));
                                }
                            });
                            ui.add(
                                egui::Label::new(egui::RichText::new(&work_id).small().weak())
                                    .truncate(),
                            )
                            .on_hover_text(&work_id);
                        })
                    });
                }
                if let Some((root, scope_id, task_id)) = linked_task {
                    self.open_linked_task(ctx, &root, scope_id, &task_id);
                    return;
                }
            }
            let label = ui.label(if async_job {
                translations::text(self.locale, "Async job ID")
            } else {
                translations::text(self.locale, "Work order ID")
            });
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            if !async_job {
                let label = ui.label(translations::text(self.locale, "Answer for continuation"));
                ui.text_edit_multiline(&mut self.reason)
                    .labelled_by(label.id);
            }
            ui.horizontal_wrapped(|ui| {
                let actions: &[(&str, &str)] = if async_job { &[("Status", "status"), ("Result", "result"), ("Cancel", "cancel")] }
                    else { &[("Status", "status"), ("Result", "get"), ("Cancel", "cancel"), ("Continue", "continue")] };
                for (title, action) in actions {
                    if ui.add_enabled(!self.entity.trim().is_empty(), egui::Button::new(*title)).clicked() {
                        let data = request(op, json!({"id": self.entity, "action": action, "answer": self.reason, "confirmed": true}));
                        if matches!(*action, "cancel" | "continue") { self.confirm(title, data); }
                        else { self.submit(ctx, (*title).into(), data); }
                    }
                }
            });
            return;
        }
        if self.current() == "Requests" {
            ui.small(translations::text(self.locale, "HTTP request history is global retained telemetry; the selected repository does not filter these rows."));
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "Request status"))
                    .selected_text(match self.request_status.as_str() {
                        "all" => translations::text(self.locale, "All"),
                        "failed" => translations::text(self.locale, "Failed"),
                        "outcome_unknown" => translations::text(self.locale, "Outcome unknown"),
                        status => status,
                    })
                    .show_ui(ui, |ui| {
                        for status in ["all", "failed", "outcome_unknown", "2xx", "4xx", "5xx"] {
                            ui.selectable_value(
                                &mut self.request_status,
                                status.into(),
                                match status {
                                    "all" => translations::text(self.locale, "All"),
                                    "failed" => translations::text(self.locale, "Failed"),
                                    "outcome_unknown" => {
                                        translations::text(self.locale, "Outcome unknown")
                                    }
                                    _ => status,
                                },
                            );
                        }
                    });
                let label = ui.label(translations::text(self.locale, "Exact action"));
                ui.text_edit_singleline(&mut self.request_action)
                    .labelled_by(label.id);
                let (request_count, action_counts) = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Requests")
                    .map(request_action_counts)
                    .unwrap_or_default();
                egui::ComboBox::from_label(translations::text(self.locale, "Actions on this page"))
                    .selected_text(if self.request_action.is_empty() {
                        format!(
                            "{} ({request_count})",
                            translations::text(self.locale, "All actions")
                        )
                    } else {
                        request_action_label(self.locale, &self.request_action)
                    })
                    .show_ui(ui, |ui| {
                        ui.selectable_value(
                            &mut self.request_action,
                            String::new(),
                            format!(
                                "{} ({request_count})",
                                translations::text(self.locale, "All actions")
                            ),
                        );
                        for (action, count) in &action_counts {
                            ui.selectable_value(
                                &mut self.request_action,
                                action.clone(),
                                format!("{} ({count})", request_action_label(self.locale, action)),
                            );
                        }
                    });
            });
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "Time period"))
                    .selected_text(translations::text(
                        self.locale,
                        records::request_period_label(&self.request_period),
                    ))
                    .show_ui(ui, |ui| {
                        for (period, label) in records::REQUEST_PERIODS {
                            ui.selectable_value(
                                &mut self.request_period,
                                period.into(),
                                translations::text(self.locale, label),
                            );
                        }
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Request sort"))
                    .selected_text(records::localized_column_label(
                        self.locale,
                        &self.request_sort,
                    ))
                    .show_ui(ui, |ui| {
                        for key in ["created_at", "duration_ms", "status_code", "action"] {
                            ui.selectable_value(
                                &mut self.request_sort,
                                key.into(),
                                records::localized_column_label(self.locale, key),
                            );
                        }
                    });
                ui.checkbox(
                    &mut self.request_desc,
                    translations::text(self.locale, "Descending"),
                );
                if ui
                    .button(translations::text(self.locale, "Reset filters"))
                    .clicked()
                {
                    self.reset_request_filters();
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(
                    self.locale,
                    "Selected request (click a row or enter its ID)",
                ));
                ui.text_edit_singleline(&mut self.entity)
                    .labelled_by(label.id);
                if ui
                    .add_enabled(
                        !self.entity.trim().is_empty(),
                        egui::Button::new(translations::text(self.locale, "Find linked traces")),
                    )
                    .clicked()
                {
                    self.open_request_trace_search(ctx, self.entity.clone());
                }
            });
        }
        if self.current() == "Endpoint analytics" {
            let summary_action = render_endpoint_summary(
                ui,
                self.locale,
                self.snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Endpoint analytics"),
                self.repo.trim().is_empty(),
                true,
            );
            if let Some(action) = summary_action {
                apply_endpoint_summary_action(
                    action,
                    &mut self.endpoint_scope,
                    &mut self.endpoint_sort,
                    &mut self.endpoint_desc,
                );
            }
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "Endpoint type"))
                    .selected_text(match self.endpoint_type.as_str() {
                        "endpoint" => translations::text(self.locale, "HTTP endpoints"),
                        "mcp" => translations::text(self.locale, "MCP tools"),
                        _ => translations::text(self.locale, "All types"),
                    })
                    .show_ui(ui, |ui| {
                        ui.selectable_value(
                            &mut self.endpoint_type,
                            "all".into(),
                            translations::text(self.locale, "All types"),
                        );
                        ui.selectable_value(
                            &mut self.endpoint_type,
                            "endpoint".into(),
                            translations::text(self.locale, "HTTP endpoints"),
                        );
                        ui.selectable_value(
                            &mut self.endpoint_type,
                            "mcp".into(),
                            translations::text(self.locale, "MCP tools"),
                        );
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Endpoint scope"))
                    .selected_text(endpoint_scope_label(self.locale, &self.endpoint_scope))
                    .show_ui(ui, |ui| {
                        for scope in ["all", "active", "unused"] {
                            ui.selectable_value(
                                &mut self.endpoint_scope,
                                scope.into(),
                                endpoint_scope_label(self.locale, scope),
                            );
                        }
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Endpoint sort"))
                    .selected_text(endpoint_sort_label(self.locale, &self.endpoint_sort))
                    .show_ui(ui, |ui| {
                        for key in [
                            "name",
                            "type",
                            "calls",
                            "success_rate",
                            "p50_ms",
                            "p95_ms",
                            "p99_ms",
                        ] {
                            ui.selectable_value(
                                &mut self.endpoint_sort,
                                key.into(),
                                endpoint_sort_label(self.locale, key),
                            );
                        }
                    });
                ui.checkbox(
                    &mut self.endpoint_desc,
                    translations::text(self.locale, "Descending"),
                );
                if ui
                    .button(translations::text(self.locale, "Reset selected statistics"))
                    .clicked()
                {
                    let global = self.repo.trim().is_empty();
                    let label = if global {
                        translations::text(
                            self.locale,
                            "Reset ALL project statistics and retained telemetry",
                        )
                    } else {
                        translations::text(self.locale, "Reset statistics for selected repository")
                    };
                    self.confirm(
                        label,
                        request(
                            "endpoint_reset",
                            json!({"root": self.repo, "global": global, "confirmed": true}),
                        ),
                    );
                }
            });
            if self.endpoint_scope != "unused" {
                self.render_endpoint_benchmarks(ui);
            }
        }
        if self.current() == "Trace index" {
            ui.horizontal_wrapped(|ui| {
                for (state, label) in [
                    ("", "All traces"),
                    ("running", "Running"),
                    ("failed", "Failed"),
                ] {
                    if theme::tab(ui, label, self.trace_state == state).clicked() {
                        self.trace_state = state.into();
                        self.trace_offset = 0;
                        self.clear_response();
                        self.refresh(ctx);
                    }
                }
                ui.label(
                    egui::RichText::new(translations::text(
                        self.locale,
                        "Open a trace to follow output, thinking and tools.",
                    ))
                    .small()
                    .weak(),
                );
            });
            ui.small(translations::text(self.locale, TRACE_SEARCH_SCOPE_NOTICE));
            let mut telemetry_settings = false;
            ui.horizontal_wrapped(|ui| {
                ui.small(translations::text(self.locale, "Input, output and thinking depend on telemetry recording."))
                    .on_hover_text(translations::text(self.locale, "Full inputs and outputs are captured only when detailed telemetry is enabled. Stored details appear as recorded; local access only; separate local retention policy."));
                telemetry_settings = theme::quiet_button(ui, translations::text(self.locale, "Telemetry settings")).clicked();
            });
            if telemetry_settings {
                self.open_telemetry_settings(ctx);
                return;
            }
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Kind"));
                egui::ComboBox::from_label(translations::text(self.locale, "Trace kind"))
                    .selected_text(if self.trace_kind.is_empty() {
                        translations::text(self.locale, "All").to_owned()
                    } else {
                        translations::trace_kind_label(self.locale, &self.trace_kind)
                    })
                    .show_ui(ui, |ui| {
                        for kind in ["", "api_request", "async_job"] {
                            ui.selectable_value(
                                &mut self.trace_kind,
                                kind.into(),
                                if kind.is_empty() {
                                    translations::text(self.locale, "All").to_owned()
                                } else {
                                    translations::trace_kind_label(self.locale, kind)
                                },
                            );
                        }
                    });
                ui.label(translations::text(self.locale, "State"));
                egui::ComboBox::from_label(translations::text(self.locale, "Trace state"))
                    .selected_text(if self.trace_state.is_empty() {
                        translations::text(self.locale, "All").to_owned()
                    } else {
                        translations::trace_state_label(self.locale, &self.trace_state)
                    })
                    .show_ui(ui, |ui| {
                        for state in [
                            "",
                            "running",
                            "queued",
                            "completed",
                            "failed",
                            "interrupted",
                        ] {
                            ui.selectable_value(
                                &mut self.trace_state,
                                state.into(),
                                if state.is_empty() {
                                    translations::text(self.locale, "All").to_owned()
                                } else {
                                    translations::trace_state_label(self.locale, state)
                                },
                            );
                        }
                    });
                let label = ui.label(translations::text(self.locale, "Action"));
                ui.text_edit_singleline(&mut self.trace_action)
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Request ID"));
                ui.text_edit_singleline(&mut self.trace_request_id)
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Minimum ms"));
                ui.add(egui::DragValue::new(&mut self.trace_min_ms).range(0..=86400000))
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Search"));
                ui.add(egui::TextEdit::singleline(&mut self.trace_query).char_limit(160))
                    .labelled_by(label.id);
                egui::ComboBox::from_label(translations::text(self.locale, "Trace sort"))
                    .selected_text(match self.trace_sort.as_str() {
                        "oldest" => translations::text(self.locale, "Oldest first"),
                        "action" => translations::text(self.locale, "Action A–Z"),
                        "duration" => translations::text(self.locale, "Longest run"),
                        "state" => translations::text(self.locale, "State"),
                        _ => translations::text(self.locale, "Newest first"),
                    })
                    .show_ui(ui, |ui| {
                        for (key, label) in [
                            ("newest", translations::text(self.locale, "Newest first")),
                            ("oldest", translations::text(self.locale, "Oldest first")),
                            ("action", translations::text(self.locale, "Action A–Z")),
                            ("duration", translations::text(self.locale, "Longest run")),
                            ("state", translations::text(self.locale, "State")),
                        ] {
                            ui.selectable_value(&mut self.trace_sort, key.into(), label);
                        }
                    });
                if ui
                    .button(translations::text(self.locale, "Apply trace filters"))
                    .clicked()
                {
                    self.trace_offset = 0;
                    self.refresh(ctx);
                }
                if ui
                    .button(translations::text(self.locale, "Reset"))
                    .clicked()
                {
                    self.trace_kind.clear();
                    self.trace_state.clear();
                    self.trace_query.clear();
                    self.trace_sort = "newest".into();
                    self.trace_action.clear();
                    self.trace_request_id.clear();
                    self.trace_min_ms = 0;
                    self.trace_offset = 0;
                    self.refresh(ctx);
                }
            });
            ui.horizontal_wrapped(|ui| {
                let total = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Trace index")
                    .and_then(|v| v["total"].as_i64());
                if ui
                    .add_enabled(
                        self.trace_offset > 0,
                        egui::Button::new(translations::text(self.locale, "Previous trace page")),
                    )
                    .clicked()
                {
                    self.trace_offset = (self.trace_offset - 100).max(0);
                    self.refresh(ctx);
                }
                if ui
                    .add_enabled(
                        total.is_some_and(|n| self.trace_offset + 100 < n),
                        egui::Button::new(translations::text(self.locale, "Next trace page")),
                    )
                    .clicked()
                {
                    self.trace_offset += 100;
                    self.refresh(ctx);
                }
                ui.label(format!(
                    "Offset {} / {}",
                    self.trace_offset,
                    total
                        .map(|n| n.to_string())
                        .unwrap_or_else(|| "unknown".into())
                ));
            });
            if !self.shell.expanded_actions {
                ui.horizontal_wrapped(|ui| {
                    let label = ui.label(translations::text(self.locale, "Trace ID"));
                    ui.add(
                        egui::TextEdit::singleline(&mut self.entity)
                            .desired_width(240.0)
                            .hint_text(translations::text(self.locale, "Or choose a trace below…")),
                    )
                    .labelled_by(label.id);
                    if ui
                        .add_enabled(
                            !self.entity.trim().is_empty(),
                            egui::Button::new(translations::text(self.locale, "Open trace")),
                        )
                        .clicked()
                    {
                        self.open_linked_trace(ctx, self.entity.trim().to_owned());
                    }
                    if theme::quiet_button(ui, translations::text(self.locale, "Trace tools"))
                        .on_hover_text(translations::text(
                            self.locale,
                            "Event cursors, stored content pages, metrics and export",
                        ))
                        .clicked()
                    {
                        self.shell.expanded_actions = true;
                    }
                });
                return;
            }
            ui.add_space(12.0);
            theme::section_heading(
                ui,
                translations::text(self.locale, "Trace tools"),
                translations::text(
                    self.locale,
                    "Inspect retained event pages, read stored content or export this trace.",
                ),
            );
            ui.small(translations::text(self.locale, "Recorded content is available when detailed telemetry was enabled for the request."));
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Selected trace (click a row or enter its ID)"));
                if ui.text_edit_singleline(&mut self.entity).labelled_by(label.id).changed() {
                    self.trace_cursor = 0;
                    self.trace_before = 0;
                    self.trace_content_offset = 0;
                    if self.snapshot_view != "Trace index" { self.clear_response(); }
                }
                let label = ui.label(translations::text(self.locale, "After sequence"));
                ui.add(egui::DragValue::new(&mut self.trace_cursor).range(0..=i64::MAX))
                    .labelled_by(label.id);
                let label =
                    ui.label(translations::text(self.locale, "Before sequence (0 = unset)"));
                ui.add(egui::DragValue::new(&mut self.trace_before).range(0..=i64::MAX))
                    .labelled_by(label.id);
                if ui.add_enabled(!self.entity.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Load trace events"))).clicked() {
                    self.submit(ctx, "Trace detail".into(), request("trace_detail",
                        json!({"id": self.entity, "after": self.trace_cursor, "before": self.trace_before})));
                }
            });
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(!self.entity.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Trace metrics"))).clicked() {
                    self.submit(ctx, "Trace metrics".into(), request("trace_metrics", json!({"id": self.entity})));
                }
                let previous_field = self.trace_content_field.clone();
                egui::ComboBox::from_label(translations::text(self.locale, "Stored content"))
                    .selected_text(trace_content_label(&self.trace_content_field, self.locale))
                    .show_ui(ui, |ui| {
                        for field in ["request", "effective_payload", "output", "response"] {
                            ui.selectable_value(&mut self.trace_content_field, field.into(), trace_content_label(field, self.locale));
                        }
                        if ui.selectable_label(self.trace_content_field.starts_with("event:"), translations::text(self.locale, "Event payload")).clicked()
                            && !self.trace_content_field.starts_with("event:") {
                            self.trace_content_field = "event:0".into();
                        }
                    });
                if self.trace_content_field.starts_with("event:") {
                    let mut sequence = self.trace_content_field[6..].to_owned();
                    let label = ui.label(translations::text(self.locale, "Event sequence"));
                    if ui.text_edit_singleline(&mut sequence).labelled_by(label.id).changed() {
                        self.trace_content_field = format!("event:{sequence}");
                    }
                }
                if self.trace_content_field != previous_field { self.trace_content_offset = 0; }
                let label = ui.label(translations::text(self.locale, "Offset"));
                ui.add(egui::DragValue::new(&mut self.trace_content_offset).range(0..=i64::MAX))
                    .labelled_by(label.id);
                if ui.add_enabled(!self.entity.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Read stored content page"))).clicked() {
                    self.confirm(translations::text(self.locale, "Read sensitive locally retained content"), request("trace_content",
                        json!({"id": self.entity, "field": self.trace_content_field, "offset": self.trace_content_offset, "confirmed": true})));
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Redacted export file"));
                ui.text_edit_singleline(&mut self.archive_path).labelled_by(label.id);
                if ui.add_enabled(!self.entity.trim().is_empty() && !self.archive_path.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Export redacted trace page"))).clicked() {
                    self.confirm(translations::text(self.locale, "Export server-redacted trace page to a new file"), request("trace_export",
                        json!({"id": self.entity, "after": self.trace_cursor, "file": self.archive_path, "confirmed": true})));
                }
            });
        }
    }
}

#[cfg(test)]
#[path = "requests_search_tests.rs"]
mod search_tests;

#[cfg(test)]
mod task_link_tests {
    use super::super::super::*;

    fn source_app(source: &str, dirty: bool) -> Desktop {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.install.root = PathBuf::from("/nonexistent-task-link-test-installation");
        let (page, view) = view_destination("Tasks").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "task_already_selected".into();
        app.task_status = "completed".into();
        app.task_query = "previous list query".into();
        app.task_offset = 50;
        if dirty {
            app.goal = "Do not replace this unsaved task goal".into();
            app.criteria = "Keep my criterion".into();
        }
        let (page, view) = view_destination(source).unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = source.into();
        app.snapshot = Some(if source == "Async jobs" {
            json!({"success":true,"async_jobs":[{"job_id":"job_exact","task_id":"task_linked",
                "action":"review","state":"running","attempts":1,"created_at":10,"updated_at":12}]})
        } else {
            json!({"success":true,"work_orders":[{"work_id":"work_exact","task_id":"task_linked",
                "state":"executing","updated_at":12}]})
        });
        app
    }

    fn click_open_task(app: &mut Desktop) {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.requests(ui, &ctx),
            )
        };
        let _ = frame(app, vec![]);
        let output = frame(app, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some("Open task")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Recorded task link must be rendered");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                app,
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
    }

    #[test]
    fn recorded_job_and_order_links_open_exact_tasks_despite_saved_status_filter() {
        for source in ["Async jobs", "Work orders"] {
            let mut app = source_app(source, false);
            click_open_task(&mut app);
            assert_eq!(app.current(), "Tasks", "{source}");
            assert_eq!(app.entity, "task_linked");
            assert_eq!(
                app.task_status, "completed",
                "Returning to the list can keep its saved filters"
            );
            assert_eq!(app.task_query, "previous list query");
            assert_eq!(app.snapshot_view, "Inspect task contract");
            assert_eq!(app.operations.len(), 1);
            assert_eq!(app.operations[0].label, "Inspect task contract");
            assert_eq!(
                app.operations[0].key,
                format!(
                    "task:{}",
                    json!({"action":"get","id":"task_linked","root":"/repo"})
                ),
                "The link must read the exact task, not search through a filtered list"
            );
            assert!(!app.operations[0].mutating);
        }
    }

    #[test]
    fn recorded_job_and_order_links_preserve_a_different_unsaved_task() {
        for source in ["Async jobs", "Work orders"] {
            let mut app = source_app(source, true);
            click_open_task(&mut app);
            assert_eq!(app.current(), "Tasks", "{source}");
            assert_eq!(app.entity, "task_already_selected");
            assert_eq!(app.goal, "Do not replace this unsaved task goal");
            assert_eq!(app.criteria, "Keep my criterion");
            assert!(app.task_form_dirty());
            assert!(app.shell.open_plan_editor);
            assert!(app.operations.is_empty());
            assert!(app.status.contains("Save or discard"));
        }
    }
}

#[cfg(test)]
mod endpoint_filter_label_tests {
    use super::{
        apply_endpoint_summary_action, egui, endpoint_scope_label, endpoint_sort_label, json,
        render_endpoint_summary, request_action_label, work_order_status_label, Desktop,
        EndpointSummaryAction,
    };
    use crate::settings::Locale;

    #[test]
    fn endpoint_benchmarks_localize_missing_measurements() {
        for (locale, latency, traffic) in [
            (
                Locale::English,
                "p50 unknown · p95 5.0 ms · p99 unknown",
                "2 calls · success unknown",
            ),
            (
                Locale::Czech,
                "p50 neznámé · p95 5.0 ms · p99 neznámé",
                "2 volání · úspěšnost neznámá",
            ),
        ] {
            let mut app = Desktop::new();
            app.locale = locale;
            app.snapshot_view = "Endpoint analytics".into();
            app.snapshot = Some(json!({"items": [
                {"name": "mcp.example", "type": "mcp", "calls": 2, "p95_ms": 5.0}
            ]}));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 650.0),
                )),
                ..Default::default()
            };
            let output = crate::run_ui_frame(&ctx, input, |ui| {
                app.render_endpoint_benchmarks(ui);
            });
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for expected in [latency, traffic] {
                assert!(
                    nodes.iter().any(|(_, node)| {
                        node.label()
                            .or_else(|| node.value())
                            .is_some_and(|text| text.contains(expected))
                    }),
                    "Missing benchmark text {expected:?} for {locale:?}"
                );
            }
        }
    }

    #[test]
    fn endpoint_summary_shows_measured_counts_and_fail_closed_states_in_en_and_cz() {
        for (locale, expected) in [
            (
                Locale::English,
                [
                    "Endpoint totals",
                    "All projects",
                    "Stored since reset",
                    "Tracked items · 12",
                    "Unused · 4",
                    "Slow · 3",
                    "Failing · 2",
                ],
            ),
            (
                Locale::Czech,
                [
                    "Souhrn endpointů",
                    "Všechny projekty",
                    "Uloženo od resetu",
                    "Sledované položky · 12",
                    "Nepoužívané · 4",
                    "Pomalé · 3",
                    "Chybující · 2",
                ],
            ),
        ] {
            let context = egui::Context::default();
            context.enable_accesskit();
            let snapshot = json!({
                "success": true,
                "available": true,
                "window": "stored_since_reset",
                "total_items": 12,
                "unused_count": 4,
                "slow_count": 3,
                "failing_count": 2
            });
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(390.0, 650.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    render_endpoint_summary(ui, locale, Some(&snapshot), true, true);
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
            for value in expected {
                assert!(
                    labels.iter().any(|label| label.contains(value)),
                    "Missing endpoint summary label {value:?} for {locale:?}: {labels:?}"
                );
            }
        }

        let context = egui::Context::default();
        context.enable_accesskit();
        let unavailable = json!({"success": false, "total_items": 0});
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 650.0),
                )),
                ..Default::default()
            },
            |ui| {
                render_endpoint_summary(ui, Locale::English, Some(&unavailable), true, true);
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
        assert!(labels
            .iter()
            .any(|label| label.contains("could not be loaded")));
        assert!(!labels.iter().any(|label| label.contains("· 0")));
    }

    #[test]
    fn endpoint_summary_actions_set_scope_and_useful_table_sort() {
        for (action, expected_scope, expected_sort, expected_descending) in [
            (EndpointSummaryAction::All, "all", "calls", true),
            (EndpointSummaryAction::Unused, "unused", "calls", true),
            (EndpointSummaryAction::Slow, "active", "p95_ms", true),
            (
                EndpointSummaryAction::Failing,
                "active",
                "success_rate",
                false,
            ),
        ] {
            let (mut scope, mut sort, mut descending) = ("old".to_owned(), "name".to_owned(), true);
            apply_endpoint_summary_action(action, &mut scope, &mut sort, &mut descending);
            assert_eq!(scope, expected_scope);
            assert_eq!(sort, expected_sort);
            assert_eq!(descending, expected_descending);
        }
    }

    #[test]
    fn request_titles_keep_unknown_keys_in_details() {
        for (locale, knowledge, unknown, missing) in [
            (
                Locale::English,
                "Knowledge search",
                "Other action",
                "Request",
            ),
            (Locale::Czech, "Hledání znalostí", "Jiná akce", "Požadavek"),
        ] {
            let mut app = Desktop::new();
            app.locale = locale;
            assert_eq!(app.request_action_title("local_ai_rag"), knowledge);
            assert_eq!(app.request_action_title("future_action"), unknown);
            assert_eq!(app.request_action_title(" "), missing);
            assert!(request_action_label(locale, "future_action").contains("future_action"));
        }
    }

    #[test]
    fn endpoint_filter_labels_localize_without_changing_internal_keys() {
        for (key, czech_label, english_label) in [
            ("all", "Vše", "All"),
            ("active", "Aktivní", "Active"),
            ("unused", "Nepoužívané", "Unused"),
        ] {
            assert_eq!(endpoint_scope_label(Locale::Czech, key), czech_label);
            assert_eq!(endpoint_scope_label(Locale::English, key), english_label);
        }
        assert_eq!(
            endpoint_scope_label(Locale::Czech, "future_scope"),
            "Neznámé"
        );
        assert_eq!(
            endpoint_scope_label(Locale::English, "future_scope"),
            "Unknown"
        );

        assert_eq!(
            endpoint_sort_label(Locale::Czech, "success_rate"),
            "Míra úspěšnosti"
        );
        assert_eq!(
            endpoint_sort_label(Locale::English, "success_rate"),
            "Success rate"
        );
        assert_eq!(endpoint_sort_label(Locale::Czech, "p50_ms"), "Medián (ms)");
        assert_eq!(
            endpoint_sort_label(Locale::English, "future_sort"),
            "Unknown"
        );
        assert_eq!(endpoint_sort_label(Locale::Czech, "future_sort"), "Neznámé");
    }

    #[test]
    fn work_order_status_labels_localize_without_changing_internal_keys() {
        assert_eq!(work_order_status_label(Locale::English, ""), "All states");
        assert_eq!(work_order_status_label(Locale::Czech, ""), "Všechny stavy");
        for (key, english, czech) in [
            ("queued", "Queued", "Ve frontě"),
            ("planning", "Planning", "Plánuje se"),
            ("executing", "In progress", "Probíhá"),
            ("integrating", "Integrating", "Integruje se"),
            ("verifying", "Verifying", "Ověřuje se"),
            ("needs_agent", "Needs an agent", "Vyžaduje agenta"),
            ("partial", "Partial", "Částečně dokončeno"),
            ("complete", "Completed", "Dokončeno"),
            ("failed", "Failed", "Selhalo"),
            ("cancelled", "Cancelled", "Zrušeno"),
        ] {
            assert_eq!(work_order_status_label(Locale::English, key), english);
            assert_eq!(work_order_status_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            work_order_status_label(Locale::English, "future"),
            "Unknown"
        );
        assert_eq!(work_order_status_label(Locale::Czech, "future"), "Neznámé");
    }

    #[test]
    fn request_action_labels_keep_dynamic_keys_visible_and_readable() {
        assert_eq!(
            request_action_label(Locale::English, "local_ai_status"),
            "Hub status"
        );
        assert_eq!(
            request_action_label(Locale::Czech, "local_ai_status"),
            "Stav Hubu"
        );
        assert_eq!(
            request_action_label(Locale::English, "future_action"),
            "Other action · future_action"
        );
        assert_eq!(
            request_action_label(Locale::Czech, "future_action"),
            "Jiná akce · future_action"
        );
        assert_eq!(
            super::translations::async_job_action_label(Locale::Czech, "future_action"),
            "Neznámá akce · future_action"
        );
    }

    #[test]
    fn fixed_request_filters_localize_and_keep_their_keys() {
        for (key, english, czech) in [
            ("queued", "Queued", "Ve frontě"),
            ("running", "Running", "Běží"),
            ("done", "Completed", "Dokončeno"),
            ("failed", "Failed", "Selhalo"),
            ("cancelled", "Cancelled", "Zrušeno"),
            ("expired", "Expired", "Vypršelo"),
            ("outcome_unknown", "Outcome unknown", "Výsledek neznámý"),
        ] {
            assert_eq!(
                super::translations::async_job_state_label(Locale::English, key),
                english
            );
            assert_eq!(
                super::translations::async_job_state_label(Locale::Czech, key),
                czech
            );
        }
        assert_eq!(
            super::translations::async_job_state_label(Locale::Czech, "future_state"),
            "Neznámý stav · future_state"
        );

        for (key, english, czech) in [
            ("delegate", "Delegate", "Delegovat"),
            ("reason", "Reason", "Odůvodnit"),
            ("review", "Review", "Zkontrolovat"),
            ("review_diff", "Review changes", "Zkontrolovat změny"),
            ("second_opinion", "Second opinion", "Druhý názor"),
            ("compress", "Compress", "Zkrátit"),
            ("route", "Route", "Směrovat"),
            ("batch", "Batch", "Dávka"),
            ("speculative_lint", "Speculative lint", "Předběžná kontrola"),
            ("rag_index", "RAG index", "Index RAG"),
        ] {
            assert_eq!(
                super::translations::async_job_action_label(Locale::English, key),
                english
            );
            assert_eq!(
                super::translations::async_job_action_label(Locale::Czech, key),
                czech
            );
        }
        for (key, english, czech) in [
            ("api_request", "API request", "Požadavek API"),
            ("async_job", "Async job", "Asynchronní úloha"),
        ] {
            assert_eq!(
                super::translations::trace_kind_label(Locale::English, key),
                english
            );
            assert_eq!(
                super::translations::trace_kind_label(Locale::Czech, key),
                czech
            );
        }
        assert_eq!(
            super::translations::trace_kind_label(Locale::Czech, "future_kind"),
            "Neznámý typ stopy · future_kind"
        );
    }
}

#[cfg(test)]
mod endpoint_filter_combo_accessibility_tests {
    use crate::{settings::Locale, Desktop};
    use eframe::egui;

    fn assert_combo(
        locale: Locale,
        label: &str,
        selected_key: &str,
        selected_text: &str,
        options: &[&str],
        is_scope: bool,
    ) {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = locale;
        app.endpoint_scope = if is_scope { selected_key } else { "active" }.into();
        app.endpoint_sort = if is_scope { "name" } else { selected_key }.into();
        let (page, view) = crate::view_destination("Endpoint analytics").unwrap();
        assert!(app.navigate(page, view));

        let context = egui::Context::default();
        context.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 1800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.requests(ui, &context),
            )
        };

        let tree = frame(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::ComboBox && node.value() == Some(selected_text)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing selected {label} text: {selected_text}"));

        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        let mut opened = None;
        for pressed in [true, false] {
            opened = Some(frame(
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
            ));
        }
        let opened_tree = opened.unwrap().platform_output.accesskit_update;
        let settled_tree = frame(&mut app, vec![]).platform_output.accesskit_update;
        let tree = settled_tree
            .or(opened_tree)
            .expect("AccessKit tree after opening a filter");
        let accessible_labels = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect::<Vec<_>>()
            .join(" | ");
        for option in options {
            assert!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some(option)),
                "Missing open {label} option: {option}; accessible labels: {accessible_labels}"
            );
        }
        if is_scope {
            assert_eq!(app.endpoint_scope, selected_key);
        } else {
            assert_eq!(app.endpoint_sort, selected_key);
        }
        assert!(
            app.operations.is_empty(),
            "Opening a filter must not dispatch"
        );
    }

    #[test]
    fn endpoint_scope_and_sort_selected_and_open_labels_are_localized() {
        for (locale, scope_selected, scope_options, sort_selected, sort_options) in [
            (
                Locale::English,
                "Active",
                ["Active", "Unused"],
                "Success rate",
                [
                    "Name",
                    "Type",
                    "Calls",
                    "Success rate",
                    "Median (ms)",
                    "95th percentile (ms)",
                    "99th percentile (ms)",
                ],
            ),
            (
                Locale::Czech,
                "Aktivní",
                ["Aktivní", "Nepoužívané"],
                "Míra úspěšnosti",
                [
                    "Název",
                    "Typ",
                    "Volání",
                    "Míra úspěšnosti",
                    "Medián (ms)",
                    "95. percentil (ms)",
                    "99. percentil (ms)",
                ],
            ),
        ] {
            assert_combo(
                locale,
                "Endpoint scope",
                "active",
                scope_selected,
                &scope_options,
                true,
            );
            assert_combo(
                locale,
                "Endpoint sort",
                "success_rate",
                sort_selected,
                &sort_options,
                false,
            );
        }
    }
}

#[cfg(test)]
mod retained_result_tests {
    use super::{retained_result_outcome, retained_result_summary};
    use serde_json::json;

    #[test]
    fn retained_result_summary_omits_request_identity_and_keeps_failure_state() {
        let result = Ok(json!({
            "success": false,
            "request_id": "internal-123",
            "error": "permission denied"
        }));
        assert_eq!(retained_result_outcome(&result), "Failed");
        let summary = retained_result_summary(&result);
        assert_eq!(
            summary,
            "The service reported a failure. Refresh to inspect the current state."
        );
        assert!(!summary.contains("internal-123"));
    }

    #[test]
    fn retained_result_summary_marks_unknown_outcomes() {
        for result in [
            Err("outcome unknown: worker disconnected".to_owned()),
            Err("OUTCOME UNKNOWN after connection loss".to_owned()),
            Ok(json!({"success":false,"outcome_unknown":true})),
            Ok(json!({"success":false,"error_type":"outcome_unknown"})),
        ] {
            assert_eq!(retained_result_outcome(&result), "Outcome unknown");
            assert_eq!(
                retained_result_summary(&result),
                "The operation outcome could not be confirmed. Refresh to verify its current state."
            );
        }
    }

    #[test]
    fn retained_result_error_details_do_not_render_arbitrary_text() {
        let result = Err("x".repeat(2_100));
        let detail = retained_result_summary(&result);
        assert_eq!(
            detail,
            "The operation failed. Refresh to retry or verify its current state."
        );
    }

    #[test]
    fn retained_result_success_summary_uses_only_safe_counts() {
        let result = Ok(json!({
            "success": true,
            "count": 3,
            "summary": "{\"request_id\":\"internal-123\"}"
        }));
        assert_eq!(retained_result_summary(&result), "count: 3");
    }

    #[test]
    fn retained_result_details_never_expose_serialized_errors_or_request_ids() {
        let transport_error = Err(r#"{"error":"failed","request_id":"internal-123"}"#.to_owned());
        let response_error = Ok(json!({
            "success": false,
            "error": "request_id=internal-123 {\"payload\":\"secret\"}"
        }));

        for result in [&transport_error, &response_error] {
            let detail = retained_result_summary(result);
            assert!(!detail.contains("internal-123"));
            assert!(!detail.contains("request_id"));
            assert!(!detail.contains("payload"));
        }
    }
}
