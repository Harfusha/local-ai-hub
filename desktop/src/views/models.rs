use super::super::*;

#[path = "i18n/models.rs"]
mod translations;

#[path = "model_library.rs"]
mod model_library;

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

fn ollama_inventory_status_for(
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
) -> &'static str {
    match snapshot {
        None => translations::text(
            locale,
            "Model inventory has not been loaded. Refresh to check installed models.",
        ),
        Some(data) if data["snapshot_stale"] == true => translations::text(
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

fn workspace_matches(item: &Value, query: &str, availability: &str) -> bool {
    (availability.trim().is_empty() || workspace_status(item) == availability)
        && (query.trim().is_empty()
            || ["root", "status", "state", "model", "embedding_model"]
                .iter()
                .filter_map(|key| item[*key].as_str())
                .any(|value| value.to_lowercase().contains(&query.trim().to_lowercase())))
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

type ModelWorkspace = (
    &'static str,
    &'static str,
    &'static [(&'static str, &'static str)],
);

const MODEL_WORKSPACES: &[ModelWorkspace] = &[
    (
        "Models",
        "Inspect installed and loaded models alongside the configured routes.",
        &[
            ("Installed models", "Model inventory"),
            ("Resident models", "Resident inventory"),
            ("Manage Ollama", "Ollama management"),
            ("Configured routes", "Model configuration"),
        ],
    ),
    (
        "Search & retrieval",
        "Inspect repository indexes and the cache layers supporting search.",
        &[
            ("Index inventory", "Search workspaces"),
            ("Search runtimes", "Search runtimes"),
            ("Cache layers", "Cache layers"),
        ],
    ),
    (
        "Performance",
        "Measure model speed, compare quality and review recorded execution.",
        &[
            ("Run a benchmark", "Benchmark"),
            ("Model activity", "Model statistics"),
            ("Execution profiles", "Execution profiles"),
            ("Execution routes", "Execution routes"),
            ("Optimization", "Optimization"),
        ],
    ),
    (
        "Machine capacity",
        "See reported CPU, memory and accelerator capacity.",
        &[("Hardware", "Hardware"), ("GPU & reservations", "GPU")],
    ),
    (
        "Agent runtime",
        "Inspect agent activity and the local decision model.",
        &[
            ("Agent statistics", "Agent statistics"),
            ("Laya runtime", "Laya"),
            ("Laya capture", "Laya capture"),
        ],
    ),
    (
        "Usage & efficiency",
        "Understand reported token usage and API activity.",
        &[
            ("Token efficiency", "Telemetry report"),
            ("Endpoint analytics", "Endpoint analytics"),
        ],
    ),
];

#[cfg(test)]
fn model_overview_metric(snapshot: Option<&Value>, path: &str) -> String {
    model_overview_metric_for(crate::settings::Locale::English, snapshot, path)
}

fn model_overview_metric_for(
    locale: crate::settings::Locale,
    snapshot: Option<&Value>,
    path: &str,
) -> String {
    snapshot
        .filter(|snapshot| snapshot["success"] != false)
        .and_then(|snapshot| snapshot.pointer(path))
        .and_then(Value::as_u64)
        .map_or_else(
            || translations::text(locale, "Not reported").into(),
            |value| value.to_string(),
        )
}

fn model_workspace_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    group: &ModelWorkspace,
    icon: usize,
) -> Option<&'static str> {
    let (title, description, links) = group;
    let mut destination = None;
    theme::card(ui).inner_margin(14).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal(|ui| {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(22.0, 22.0), egui::Sense::hover());
            theme::icon(ui.painter(), rect.shrink(2.0), icon, theme::accent(ui));
            ui.label(theme::title(
                translations::text(
                    locale,
                    if *title == "Models" {
                        "Model library"
                    } else {
                        title
                    },
                ),
                16.0,
            ))
            .on_hover_text(translations::text(locale, description));
        });
        ui.add_space(3.0);
        for (label, target) in *links {
            // The library is the page's single primary action, directly above.
            if *target == "Model inventory" {
                continue;
            }
            ui.horizontal(|ui| {
                if theme::quiet_button(ui, translations::text(locale, label))
                    .on_hover_text(localized_view_description(locale, target))
                    .clicked()
                {
                    destination = Some(*target);
                }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(egui::RichText::new("›").size(16.0).color(theme::muted(ui)));
                });
            });
        }
    });
    destination
}

impl Desktop {
    pub(super) fn models(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.model_workspace(ui, ctx);
    }

    fn model_overview(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let mut destination = None;
        ui.horizontal_wrapped(|ui| {
            if theme::primary_button(ui, translations::text(self.locale, "Installed models"))
                .clicked()
            {
                destination = view_destination("Model inventory");
            }
        });
        ui.add_space(10.0);
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Models & search");
        egui::Frame::new()
            .fill(ui.visuals().faint_bg_color)
            .corner_radius(8)
            .inner_margin(10)
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    let color = theme::status_color(ui, self.service);
                    theme::badge(
                        ui,
                        match self.service {
                            Some(true) => translations::text(self.locale, "Hub online"),
                            Some(false) => translations::text(self.locale, "Hub offline"),
                            None => translations::text(self.locale, "Connection not checked"),
                        },
                        color,
                    );
                    for (label, path) in [
                        ("Active", "/observability/active_request_count"),
                        ("Queued", "/scheduler/pending_jobs_total"),
                        ("Running", "/scheduler/inflight"),
                    ] {
                        let label = translations::text(self.locale, label);
                        let value = model_overview_metric_for(self.locale, snapshot, path);
                        let compact = if value == translations::text(self.locale, "Not reported") { "—" } else { &value };
                        ui.label(egui::RichText::new(format!("{label}: {compact}")).size(12.0))
                            .on_hover_text(format!("{label}: {value} · last loaded Hub observation"));
                    }
                    ui.small(if snapshot.is_some() { translations::text(self.locale, "Last observed") } else { translations::text(self.locale, "Not loaded") })
                        .on_hover_text(translations::text(self.locale, "Refresh to load runtime activity. A dash means the Hub has not reported this value."));
                });
                ui.small(translations::text(self.locale, "Active request count covers the current Hub process."));
            });
        ui.add_space(12.0);
        let count = if ui.available_width() >= 620.0 { 2 } else { 1 };
        ui.columns(count, |columns| {
            for (index, group) in MODEL_WORKSPACES.iter().enumerate() {
                let ui = &mut columns[index % count];
                if let Some(target) =
                    model_workspace_card(ui, self.locale, group, [4, 3, 1, 5, 2, 0][index])
                {
                    destination = view_destination(target);
                }
                ui.add_space(10.0);
            }
        });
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
            let search_project = ui.add_enabled(
                can_search_project,
                egui::Button::new(translations::text(self.locale, "Search project knowledge")),
            );
            let search_project = if let Some(reason) = project_search_disabled_reason {
                ui.small(reason).widget_info(|| {
                    egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), reason)
                });
                search_project.on_disabled_hover_text(reason)
            } else {
                search_project
            };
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
                    if total == Some(0) && workspaces.is_empty() {
                        self.workspace_page_offset = 0;
                        ui.label(translations::text(
                            self.locale,
                            "No RAG workspaces are reported.",
                        ));
                        return;
                    }
                    if let Some(total) = total {
                        if total > 0 && self.workspace_page_offset >= total {
                            ui.colored_label(
                                ui.visuals().warn_fg_color,
                                translations::text(self.locale, "This page is beyond the current inventory. Use Previous to return."),
                            );
                        } else if !workspaces.is_empty() {
                            let (first, last) = workspace_page_bounds(
                                self.workspace_page_offset,
                                workspaces.len(),
                                total,
                            );
                            let range = if first == last {
                                first.to_string()
                            } else {
                                format!("{first}–{last}")
                            };
                            ui.label(format!(
                                "{} {range} {} {total}",
                                translations::text(self.locale, "Workspaces"),
                                translations::text(self.locale, "of")
                            ));
                        }
                    } else {
                        ui.label(format!(
                            "{} {}; {}",
                            workspaces.len(),
                            translations::text(self.locale, "workspaces on this page"),
                            translations::text(self.locale, "total unknown")
                        ));
                    }
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label(translations::text(
                            self.locale,
                            "Filter indexes on this page",
                        ));
                        ui.text_edit_singleline(&mut self.filter)
                            .labelled_by(label.id);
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
                        if ui
                            .button(translations::text(self.locale, WORKSPACE_REVIEW_LABEL))
                            .clicked()
                        {
                            self.record_detail = crate::records::workspace_review(data);
                        }
                    });
                    let query = self.filter.clone();
                    let rows: Vec<_> = workspaces
                        .iter()
                        .filter(|item| {
                            workspace_matches(item, &query, &self.workspace_availability_filter)
                        })
                        .collect();
                    if rows.is_empty() {
                        ui.label(if workspaces.is_empty() {
                            translations::text(self.locale, "No workspaces are returned on this page. Refresh to update the inventory.")
                        } else {
                            translations::text(self.locale, "No workspaces match these filters.")
                        });
                    } else {
                        for item in &rows {
                            theme::card(ui).show(ui, |ui| {
                                ui.set_width(ui.available_width());
                                let path = workspace_root_label_for(self.locale, item);
                                let path = path.as_ref();
                                ui.strong(
                                    item["project"]
                                        .as_str()
                                        .filter(|name| !name.trim().is_empty())
                                        .unwrap_or(path),
                                );
                                if item["project"].as_str().is_some_and(|name| name != path) {
                                    ui.small(path);
                                }
                                ui.horizontal_wrapped(|ui| {
                                    let status = workspace_status(item);
                                    let color = match status {
                                        "available" => theme::status_color(ui, Some(true)),
                                        "missing" => ui.visuals().error_fg_color,
                                        _ => theme::muted(ui),
                                    };
                                    let status_label = translations::text(
                                        self.locale,
                                        match status {
                                            "available" => "Available",
                                            "missing" => "Missing",
                                            "unverified" => "Unverified",
                                            "unknown" => "Unknown",
                                            "unregistered" => "Unregistered",
                                            _ => "Unknown",
                                        },
                                    );
                                    theme::badge(ui, status_label, color);
                                    let presentation_color = theme::accent(ui);
                                    theme::badge(
                                        ui,
                                        item["status"]
                                            .as_str()
                                            .or_else(|| item["state"].as_str())
                                            .unwrap_or(translations::text(self.locale, "Unknown")),
                                        presentation_color,
                                    );
                                });
                                ui.horizontal_wrapped(|ui| {
                                    ui.strong(crate::records::display(
                                        item.get("files").unwrap_or(&item["documents"]),
                                    ));
                                    ui.small(translations::text(self.locale, "Files"));
                                    ui.add_space(10.0);
                                    ui.strong(crate::records::display(&item["chunks"]));
                                    ui.small(translations::text(self.locale, "Chunks"));
                                });
                                ui.horizontal_wrapped(|ui| {
                                    ui.small(translations::text(self.locale, "Embedding model"));
                                    ui.add(
                                        egui::Label::new(
                                            egui::RichText::new(
                                                item["embedding_model"]
                                                    .as_str()
                                                    .or_else(|| item["model"].as_str())
                                                    .unwrap_or(translations::text(
                                                        self.locale,
                                                        "Unknown",
                                                    )),
                                            )
                                            .monospace(),
                                        )
                                        .wrap(),
                                    );
                                });
                            });
                        }
                    }
                    let page_offset = self.workspace_page_offset;
                    let can_next =
                        total.is_some_and(|total| page_offset + workspaces.len() < total);
                    let mut page_change = None;
                    ui.horizontal(|ui| {
                        if ui
                            .add_enabled(
                                page_offset > 0,
                                egui::Button::new(translations::text(self.locale, "Previous")),
                            )
                            .clicked()
                        {
                            page_change = Some(page_offset.saturating_sub(100));
                        }
                        if ui
                            .add_enabled(
                                can_next,
                                egui::Button::new(translations::text(self.locale, "Next")),
                            )
                            .clicked()
                        {
                            page_change = Some(page_offset + 100);
                        }
                    });
                    if let Some(offset) = page_change {
                        self.workspace_page_offset = offset;
                        self.refresh(ctx);
                    }
                }
            }
            return;
        }
        if self.current() == "Model configuration" {
            theme::section_heading(
                ui,
                translations::text(self.locale, "Configured model routes and providers"),
                translations::text(
                    self.locale,
                    "Review which models and providers serve each kind of work.",
                ),
            );
            ui.small(translations::text(self.locale, "Read-only configuration snapshot. Change supported operator settings in Settings; model and provider internals are not editable here. Values are redacted, and installed and resident models are shown separately."));
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Model configuration")
            {
                let entries = crate::records::model_configuration_entries(snapshot);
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
                    let mut groups =
                        std::collections::BTreeMap::<String, Vec<(String, String)>>::new();
                    for (key, value) in entries {
                        let category = key.split('.').next().unwrap_or("Models").to_owned();
                        groups.entry(category).or_default().push((key, value));
                    }
                    let columns = if ui.available_width() >= 850.0 { 2 } else { 1 };
                    ui.columns(columns, |columns| {
                        let column_count = columns.len();
                        for (index, (category, entries)) in groups.iter().enumerate() {
                            let ui = &mut columns[index % column_count];
                            theme::card(ui).show(ui, |ui| {
                                ui.set_width(ui.available_width());
                                theme::section_heading(
                                    ui,
                                    &crate::records::localized_column_label(self.locale, category),
                                    translations::text(self.locale, "Configured values"),
                                );
                                for (index, (key, value)) in entries.iter().enumerate() {
                                    if index > 0 {
                                        ui.separator();
                                    }
                                    ui.add(
                                        egui::Label::new(
                                            egui::RichText::new(
                                                crate::records::localized_column_label(
                                                    self.locale,
                                                    key.split_once('.')
                                                        .map_or(key.as_str(), |(_, field)| field),
                                                ),
                                            )
                                            .small(),
                                        )
                                        .wrap(),
                                    )
                                    .on_hover_text(key);
                                    ui.add(
                                        egui::Label::new(egui::RichText::new(value).monospace())
                                            .wrap(),
                                    );
                                }
                            });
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
                ui.small(translations::text(self.locale, "The prompt is sent to the configured model provider after confirmation."));
                let label = ui.label(translations::text(self.locale, "Model (empty uses the configured default)"));
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_model).char_limit(160).desired_width(f32::INFINITY).hint_text(translations::text(self.locale, "Configured default")))
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Prompt sent to the benchmark model"));
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_prompt).char_limit(12000).desired_rows(3).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                let enabled = self.can_edit_context() && !self.benchmark_prompt.trim().is_empty();
                let run = ui.horizontal_wrapped(|ui| {
                    let label = ui.label(translations::text(self.locale, "Output token limit"));
                    ui.add(egui::DragValue::new(&mut self.benchmark_num_tokens).range(1..=1000))
                        .labelled_by(label.id);
                    let label = ui.label(translations::text(self.locale, "Requested context tokens"));
                    ui.add(
                        egui::DragValue::new(&mut self.benchmark_context_tokens)
                            .range(4096..=32768),
                    )
                    .labelled_by(label.id);
                    ui.add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Run hardware benchmark"))).clicked()
                }).inner;
                ui.small(translations::text(self.locale, "The Hub checks the requested context against its current memory budget."));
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
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_prompt).char_limit(12000).desired_rows(5).desired_width(f32::INFINITY))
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
                    && !self.benchmark_prompt.trim().is_empty()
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
                                "template": self.benchmark_prompt,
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
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_prompt).desired_rows(5).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                let enabled = self.can_edit_context() && !self.benchmark_prompt.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Compare model routes")))
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Compare two model routes"),
                        request(
                            "compare",
                            json!({
                                "prompt": self.benchmark_prompt, "confirmed": true,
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
                        ui.columns(metric_columns, |columns| {
                            for (index, (label, key, unit)) in [
                                (translations::text(self.locale, "First token"), "ttft_ms", "ms"),
                                (translations::text(self.locale, "Call latency"), "call_latency_ms", "ms"),
                                (translations::text(self.locale, "Reported output rate"), "tokens_per_second", "units/s"),
                                (translations::text(self.locale, "Composite speed score"), "hardware_score", ""),
                            ]
                            .into_iter()
                            .enumerate()
                            {
                                let ui = &mut columns[index % metric_columns];
                                let value = match snapshot[key]
                                    .as_f64()
                                    .filter(|value| value.is_finite() && *value >= 0.0)
                                {
                                    Some(value) => format!("{value:.1} {unit}").trim().to_owned(),
                                    None => translations::text(self.locale, "Not reported").into(),
                                };
                                let presentation_color = theme::accent(ui);
                                let detail = match key {
                                    "ttft_ms" => translations::text(self.locale, "Streamed first-token timing"),
                                    "call_latency_ms" => translations::text(self.locale, "Stored call measurement"),
                                    "tokens_per_second" => translations::text(self.locale, "Counting basis unavailable"),
                                    _ => translations::text(self.locale, "Speed index; task quality untested"),
                                };
                                theme::metric(ui, label, &value, detail, presentation_color);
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
                        ui.small(translations::text(self.locale, "This saved summary does not contain its token-count basis. A fresh measurement distinguishes backend token counts from estimates."));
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
        evaluation_cohort_label, ollama_inventory_status, workspace_availability_label,
        workspace_inventory_state, workspace_matches, workspace_root_label, workspace_status,
        WORKSPACE_REVIEW_LABEL,
    };
    use eframe::egui;
    use serde_json::json;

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
            let mut app = crate::Desktop::new();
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
        let mut app = crate::Desktop::new();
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
            let mut app = crate::Desktop::new();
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
    fn model_overview_links_keep_all_operational_destinations_reachable() {
        for (_, _, links) in super::MODEL_WORKSPACES {
            for (_, target) in *links {
                assert!(
                    crate::view_destination(target).is_some(),
                    "Missing model workspace {target}"
                );
            }
        }
    }

    #[test]
    fn model_overview_exposes_every_destination_once_at_compact_and_full_width() {
        use crate::settings::Locale;

        for (width, locale) in [
            (420.0, Locale::English),
            (920.0, Locale::English),
            (420.0, Locale::Czech),
            (920.0, Locale::Czech),
        ] {
            let mut app = crate::Desktop::new();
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
            for (_, _, links) in super::MODEL_WORKSPACES {
                for (label, target) in *links {
                    let label = if locale == Locale::Czech && *target == "Search workspaces" {
                        "Přehled indexů"
                    } else {
                        super::translations::text(locale, label)
                    };
                    let buttons: Vec<_> = update
                        .nodes
                        .iter()
                        .filter(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(label)
                        })
                        .collect();
                    assert_eq!(
                        buttons.len(),
                        1,
                        "Each model destination needs exactly one visible action: {label}"
                    );
                    let bounds = buttons[0].1.bounds().unwrap();
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "Model navigation overflows at {width}: {label} at {bounds:?}"
                    );
                }
            }
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn model_overview_metrics_preserve_unknown_and_real_zero() {
        let path = "/scheduler/pending_jobs_total";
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
    }

    #[test]
    fn model_overview_uses_scheduler_producer_totals_instead_of_job_row_counts() {
        let mut app = crate::Desktop::new();
        app.auto_probe = false;
        app.snapshot_view = "Models & search".into();
        app.snapshot = Some(json!({"success":true,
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
        for label in ["Running: 7", "Queued: 11"] {
            assert!(
                update
                    .nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some(label)),
                "Missing observed scheduler total {label}"
            );
        }
        assert!(app.operations.is_empty());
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
        let mut app = crate::Desktop::new();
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
    fn rag_workspace_search_keeps_unknown_status_and_filters_reported_fields() {
        let item = json!({"root":"/repo/alpha", "status":"indexed", "chunks":12});
        assert_eq!(workspace_status(&item), "unverified");
        assert!(workspace_matches(&item, "alpha", "unverified"));
        assert!(!workspace_matches(&item, "beta", "unverified"));
        assert!(!workspace_matches(&item, "alpha", "missing"));
        assert_eq!(workspace_status(&json!({})), "unknown");
        let unregistered = json!({"workspace":"private-id", "registration_status":"unregistered"});
        assert_eq!(workspace_status(&unregistered), "unregistered");
        assert_eq!(
            workspace_root_label(&unregistered),
            "Unregistered project (RAG index only)"
        );
        assert!(!workspace_matches(&unregistered, "private-id", ""));
        let unknown = json!({"registration_status":"unknown"});
        assert_eq!(workspace_root_label(&unknown), "Project root unknown");
        let retired = json!({"repository_root":"/retired", "path":"/obsolete"});
        assert_eq!(workspace_root_label(&retired), "Root not reported");
        assert!(!workspace_matches(&retired, "retired", ""));
        assert!(!workspace_matches(&retired, "obsolete", ""));
        let registered = json!({
            "workspace":"project-abcdef123456",
            "root":"/repo/project",
            "registration_status":"registered"
        });
        assert_eq!(workspace_root_label(&registered), "/repo/project");
        assert!(!workspace_root_label(&registered).contains("abcdef123456"));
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
