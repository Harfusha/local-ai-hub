use super::super::*;

#[path = "model_library.rs"]
mod model_library;

const WORKSPACE_REVIEW_LABEL: &str = "Review this page";

fn ollama_inventory_status(snapshot: Option<&Value>) -> &'static str {
    match snapshot {
        None => "Model inventory has not been loaded. Refresh to check installed models.",
        Some(data) if data["snapshot_stale"] == true => {
            "Ollama inventory needs a refresh. The last observation is out of date."
        }
        Some(data) if data["success"] != true => {
            "Model inventory is unavailable. Check the Hub and Ollama connection, then refresh."
        }
        Some(data) => match data["models"].as_array() {
            Some(models) if models.is_empty() => "No models are installed in Ollama.",
            Some(_) => {
                "Installed-model inventory loaded. Configured routes do not confirm availability."
            }
            None => "Installed-model inventory is unknown. Refresh to retrieve model data.",
        },
    }
}

fn evaluation_result_select(ui: &mut egui::Ui, label: &str, value: &mut Option<bool>) {
    egui::ComboBox::from_label(label)
        .selected_text(match *value {
            None => "Not reported",
            Some(true) => "Passed",
            Some(false) => "Failed",
        })
        .show_ui(ui, |ui| {
            ui.selectable_value(value, None, "Not reported");
            ui.selectable_value(value, Some(true), "Passed");
            ui.selectable_value(value, Some(false), "Failed");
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

fn workspace_root_label(item: &Value) -> &str {
    item["root"]
        .as_str()
        .unwrap_or(match item["registration_status"].as_str() {
            Some("unregistered") => "Unregistered project (RAG index only)",
            Some("unknown") => "Project root unknown",
            _ => "Root not reported",
        })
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
            ("Search workspaces", "Search workspaces"),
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

fn model_overview_metric(snapshot: Option<&Value>, path: &str) -> String {
    snapshot
        .filter(|snapshot| snapshot["success"] != false)
        .and_then(|snapshot| snapshot.pointer(path))
        .and_then(Value::as_u64)
        .map_or_else(|| "Not reported".into(), |value| value.to_string())
}

fn model_workspace_card(
    ui: &mut egui::Ui,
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
                if *title == "Models" {
                    "Model library"
                } else {
                    title
                },
                16.0,
            ))
            .on_hover_text(*description);
        });
        ui.add_space(3.0);
        for (label, target) in *links {
            // The library is the page's single primary action, directly above.
            if *target == "Model inventory" {
                continue;
            }
            ui.horizontal(|ui| {
                if theme::quiet_button(ui, label)
                    .on_hover_text(view_description(target))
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
            if theme::primary_button(ui, "Installed models").clicked() {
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
                            Some(true) => "Hub online",
                            Some(false) => "Hub offline",
                            None => "Connection not checked",
                        },
                        color,
                    );
                    for (label, path) in [
                        ("Active", "/observability/active_request_count"),
                        ("Queued", "/scheduler/pending_jobs_total"),
                        ("Running", "/scheduler/inflight"),
                    ] {
                        let value = model_overview_metric(snapshot, path);
                        let compact = if value == "Not reported" { "—" } else { &value };
                        ui.label(egui::RichText::new(format!("{label}: {compact}")).size(12.0))
                            .on_hover_text(format!("{label}: {value} · last loaded Hub observation"));
                    }
                    ui.small(if snapshot.is_some() { "Last observed" } else { "Not loaded" })
                        .on_hover_text("Refresh to load runtime activity. A dash means the Hub has not reported this value.");
                });
            });
        ui.add_space(12.0);
        let count = if ui.available_width() >= 620.0 { 2 } else { 1 };
        ui.columns(count, |columns| {
            for (index, group) in MODEL_WORKSPACES.iter().enumerate() {
                let ui = &mut columns[index % count];
                if let Some(target) = model_workspace_card(ui, group, [4, 3, 1, 5, 2, 0][index]) {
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
                            ui.label("Loading search indexes…");
                        });
                    } else {
                        theme::empty_state(
                            ui,
                            "Search indexes not loaded",
                            "Use Refresh to check the Hub’s index inventory.",
                        );
                    }
                }
                "unavailable" => {
                    ui.colored_label(
                        ui.visuals().error_fg_color,
                        "Workspace inventory is unavailable. Check the Hub, then refresh.",
                    );
                }
                "unknown" => {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        "Workspace inventory is unknown; the Hub returned no workspace list.",
                    );
                }
                _ => {
                    let data = inventory.as_ref().unwrap();
                    let workspaces = data["workspaces"].as_array().unwrap();
                    let total = data["total"].as_u64().map(|value| value as usize);
                    if let Some(total) = total {
                        if total > 0 && self.workspace_page_offset >= total {
                            ui.colored_label(
                                ui.visuals().warn_fg_color,
                                "This page is beyond the current inventory. Use Previous to return.",
                            );
                        } else {
                            let (first, last) = workspace_page_bounds(
                                self.workspace_page_offset,
                                workspaces.len(),
                                total,
                            );
                            ui.label(format!("Showing {first}–{last} of {total} workspaces"));
                        }
                    } else {
                        ui.label(format!(
                            "{} workspaces on this page; total unknown",
                            workspaces.len()
                        ));
                    }
                    ui.horizontal_wrapped(|ui| {
                        let label = ui.label("Search this page");
                        ui.text_edit_singleline(&mut self.filter)
                            .labelled_by(label.id);
                        egui::ComboBox::from_label("Project status")
                            .selected_text(if self.workspace_availability_filter.is_empty() {
                                "All reported states"
                            } else {
                                &self.workspace_availability_filter
                            })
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
                                        label,
                                    );
                                }
                            });
                        if ui.button(WORKSPACE_REVIEW_LABEL).clicked() {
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
                        ui.label(if workspaces.is_empty() && total == Some(0) {
                            "No RAG workspaces are reported."
                        } else if workspaces.is_empty() {
                            "No workspaces are returned on this page. Refresh to update the inventory."
                        } else {
                            "No workspaces match these filters."
                        });
                    } else {
                        for item in &rows {
                            theme::card(ui).show(ui, |ui| {
                                ui.set_width(ui.available_width());
                                let path = workspace_root_label(item);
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
                                    theme::badge(ui, status, color);
                                    let presentation_color = theme::accent(ui);
                                    theme::badge(
                                        ui,
                                        item["status"]
                                            .as_str()
                                            .or_else(|| item["state"].as_str())
                                            .unwrap_or("Unknown"),
                                        presentation_color,
                                    );
                                });
                                ui.horizontal_wrapped(|ui| {
                                    ui.strong(crate::records::display(
                                        item.get("files").unwrap_or(&item["documents"]),
                                    ));
                                    ui.small("Files");
                                    ui.add_space(10.0);
                                    ui.strong(crate::records::display(&item["chunks"]));
                                    ui.small("Chunks");
                                });
                                ui.horizontal_wrapped(|ui| {
                                    ui.small("Embedding model");
                                    ui.add(
                                        egui::Label::new(
                                            egui::RichText::new(
                                                item["embedding_model"]
                                                    .as_str()
                                                    .or_else(|| item["model"].as_str())
                                                    .unwrap_or("Unknown"),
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
                            .add_enabled(page_offset > 0, egui::Button::new("Previous"))
                            .clicked()
                        {
                            page_change = Some(page_offset.saturating_sub(100));
                        }
                        if ui
                            .add_enabled(can_next, egui::Button::new("Next"))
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
                "Configured model routes and providers",
                "Review which models and providers serve each kind of work.",
            );
            ui.small("These are redacted configuration values and model defaults. Hardware selection can change the active route; installed and resident models are shown separately.");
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
                            "No model configuration values reported",
                            "The Hub returned configuration, but no displayable model settings were present.",
                        );
                    } else {
                        theme::empty_state(
                            ui,
                            "Model configuration unavailable",
                            "Refresh to try loading the current configuration.",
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
                                    &crate::records::column_label(category),
                                    "Configured values",
                                );
                                for (index, (key, value)) in entries.iter().enumerate() {
                                    if index > 0 {
                                        ui.separator();
                                    }
                                    ui.add(
                                        egui::Label::new(
                                            egui::RichText::new(crate::records::column_label(
                                                key.split_once('.')
                                                    .map_or(key.as_str(), |(_, field)| field),
                                            ))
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
                ui.small("Configuration has not been loaded for this view. Use Refresh to read the current values.");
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
        theme::section_heading(
            ui,
            "Benchmarks and evaluations",
            "Measure speed, inspect quality and compare your model routes.",
        );
        self.benchmark_operation_chooser(ui);
        theme::card(ui).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.label(egui::RichText::new(super::benchmark_results::operation_title(&self.benchmark_operation)).size(18.0).strong());
        ui.add_space(6.0);
        match self.benchmark_operation.as_str() {
            "Hardware benchmark" => {
                ui.small("The prompt is sent to the configured model provider after confirmation.");
                let label = ui.label("Model (empty uses the configured default)");
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_model).char_limit(160).desired_width(f32::INFINITY).hint_text("Configured default"))
                    .labelled_by(label.id);
                let label = ui.label("Prompt sent to the benchmark model");
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_prompt).char_limit(12000).desired_rows(5).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                ui.horizontal_wrapped(|ui| {
                    ui.label("Output token limit");
                    ui.add(egui::DragValue::new(&mut self.benchmark_num_tokens).range(1..=1000));
                    ui.label("Requested context tokens");
                    ui.add(
                        egui::DragValue::new(&mut self.benchmark_context_tokens)
                            .range(4096..=32768),
                    );
                });
                ui.small("The Hub checks the requested context against its current memory budget.");
                let enabled = self.can_edit_context() && !self.benchmark_prompt.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new("Run hardware benchmark"))
                    .clicked()
                {
                    self.confirm(
                        "Run hardware benchmark",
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
                ui.small("Runs the built-in add and is-even completion cases. The result separates expected-text checks, style checks and execution failures.");
                let label = ui.label("History label for the built-in evaluation suite");
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_suite_name).char_limit(64).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                let label = ui.label("Model override (empty uses configured default)");
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_model).char_limit(160).desired_width(f32::INFINITY).hint_text("Configured default"))
                    .labelled_by(label.id);
                let enabled =
                    self.can_edit_context() && !self.benchmark_suite_name.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new("Run evaluation suite"))
                    .clicked()
                {
                    self.confirm("Run evaluation suite", request("eval_suite", json!({
                        "suite_name": self.benchmark_suite_name, "model": self.benchmark_model,
                        "confirmed": true,
                    })));
                }
            }
            "Prompt evaluation" => {
                let label = ui.label("Prompt template");
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_prompt).char_limit(12000).desired_rows(5).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                ui.small("Use {name} or {{name}} for a variable named name.");
                let label = ui.label("Variables (JSON)");
                ui.add(egui::TextEdit::multiline(&mut self.prompt_eval_variables).desired_rows(4).desired_width(f32::INFINITY).code_editor())
                    .labelled_by(label.id);
                let variables_error = super::benchmark_results::prompt_variables_error(&self.prompt_eval_variables);
                if let Some(error) = variables_error {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        error,
                    );
                }
                let enabled = self.can_edit_context()
                    && !self.benchmark_prompt.trim().is_empty()
                    && variables_error.is_none();
                if ui
                    .add_enabled(enabled, egui::Button::new("Preview prompt template"))
                    .clicked()
                {
                    self.confirm(
                        "Evaluate prompt template",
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
                let label = ui.label("History label for the built-in evaluation suite");
                ui.add(egui::TextEdit::singleline(&mut self.benchmark_suite_name).char_limit(64).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                ui.small("Reuse the same label to compare with its previous saved run. The configured default model runs the two built-in cases.");
                let enabled =
                    self.can_edit_context() && !self.benchmark_suite_name.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new("Run drift evaluation"))
                    .clicked()
                {
                    self.confirm(
                        "Run evaluation drift",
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
                ui.small("Sends the prompt through the automatic and high-complexity routes (two inference requests).");
                let label = ui.label("Comparison prompt");
                ui.add(egui::TextEdit::multiline(&mut self.benchmark_prompt).desired_rows(5).desired_width(f32::INFINITY))
                    .labelled_by(label.id);
                let enabled = self.can_edit_context() && !self.benchmark_prompt.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new("Compare model routes"))
                    .clicked()
                {
                    self.confirm(
                        "Compare two model routes",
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
                ui.label("Report period (days)");
                ui.add(egui::DragValue::new(&mut self.evaluation_days).range(1..=365));
                ui.small("The Hub applies its configured telemetry-retention cap.");
                if ui
                    .add_enabled(
                        self.can_edit_context(),
                        egui::Button::new("Load evaluation report"),
                    )
                    .clicked()
                {
                    self.submit(
                        ctx,
                        "Evaluation report".into(),
                        request("evaluation_report", json!({"days": self.evaluation_days})),
                    );
                }
            }
            "Record evaluation result" => {
                ui.small("Use the same task ID for Hub-on and Hub-off outcomes so the report can match them.");
                let label = ui.label("Existing task ID");
                ui.text_edit_singleline(&mut self.evaluation_task_id)
                    .labelled_by(label.id);
                egui::ComboBox::from_label("Evaluation cohort")
                    .selected_text(&self.evaluation_cohort)
                    .show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.evaluation_cohort, "hub_on".into(), "Hub on");
                        ui.selectable_value(
                            &mut self.evaluation_cohort,
                            "hub_off".into(),
                            "Hub off",
                        );
                    });
                evaluation_result_select(ui, "Quality result", &mut self.evaluation_quality_pass);
                evaluation_result_select(ui, "Test result", &mut self.evaluation_test_pass);
                ui.label("Measured duration (ms)");
                ui.add(
                    egui::DragValue::new(&mut self.evaluation_duration_ms).range(0..=86_400_000),
                );
                let enabled = self.can_edit_context() && !self.evaluation_task_id.trim().is_empty();
                if ui
                    .add_enabled(enabled, egui::Button::new("Record evaluation result"))
                    .clicked()
                {
                    self.confirm(
                        "Record evaluation result",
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
                    "Latest stored hardware benchmark",
                    "The latest saved measurement; values stay unknown until reported.",
                );
                if snapshot["available"] == true {
                    theme::card(ui).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            ui.strong(crate::records::display(&snapshot["model"]));
                            let presentation_color = theme::accent(ui);
                            theme::badge(ui, "Stored result", presentation_color);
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
                                ("First token", "ttft_ms", "ms"),
                                ("Call latency", "call_latency_ms", "ms"),
                                ("Reported output rate", "tokens_per_second", "units/s"),
                                ("Composite speed score", "hardware_score", ""),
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
                                    None => "Not reported".into(),
                                };
                                let presentation_color = theme::accent(ui);
                                let detail = match key {
                                    "ttft_ms" => "Streamed first-token timing",
                                    "call_latency_ms" => "Stored call measurement",
                                    "tokens_per_second" => "Counting basis unavailable",
                                    _ => "Speed index; task quality untested",
                                };
                                theme::metric(ui, label, &value, detail, presentation_color);
                            }
                        });
                        ui.horizontal_wrapped(|ui| {
                            ui.small(format!(
                                "Latency basis: {}",
                                crate::records::display(&snapshot["latency_basis"])
                            ));
                            ui.small(format!(
                                "Recorded: {}",
                                crate::records::display(&snapshot["timestamp"])
                            ));
                        });
                        ui.small("This saved summary does not contain its token-count basis. A fresh measurement distinguishes backend token counts from estimates.");
                    });
                } else {
                    theme::empty_state(
                        ui,
                        "No benchmark yet",
                        "No stored benchmark summary is available.",
                    );
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{
        ollama_inventory_status, workspace_inventory_state, workspace_matches,
        workspace_root_label, workspace_status, WORKSPACE_REVIEW_LABEL,
    };
    use eframe::egui;
    use serde_json::json;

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
        for width in [420.0, 920.0] {
            let mut app = crate::Desktop::new();
            app.auto_probe = false;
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
                for (label, _) in *links {
                    let buttons: Vec<_> = update
                        .nodes
                        .iter()
                        .filter(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(*label)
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
