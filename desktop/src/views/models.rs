use super::super::*;

fn ollama_inventory_status(snapshot: Option<&Value>) -> &'static str {
    match snapshot {
        None => "Model inventory has not been loaded. Refresh to check installed models.",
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

impl Desktop {
    pub(super) fn models(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Model configuration" {
            ui.heading("Configured model routes and providers");
            ui.small("These are redacted configuration values and model defaults. Hardware selection can change the active route; installed and resident models are shown separately.");
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Model configuration")
            {
                let entries = crate::records::model_configuration_entries(snapshot);
                if entries.is_empty() {
                    ui.label("Model configuration is unavailable.");
                } else {
                    egui::Grid::new("model-configuration")
                        .striped(true)
                        .show(ui, |ui| {
                            ui.strong("Setting");
                            ui.strong("Configured value");
                            ui.end_row();
                            for (key, value) in entries {
                                ui.add(egui::Label::new(key).wrap_mode(egui::TextWrapMode::Wrap));
                                ui.add(
                                    egui::Label::new(egui::RichText::new(value).monospace())
                                        .wrap_mode(egui::TextWrapMode::Wrap),
                                );
                                ui.end_row();
                            }
                        });
                }
            } else {
                ui.small("Configuration has not been loaded for this view. Use Refresh to read the current values.");
            }
            return;
        }
        if self.current() == "Ollama management" {
            ui.heading("Ollama model management");
            ui.small("Pull downloads a model through the configured backend and can take several minutes. Delete requires an exact installed model with verified non-resident status.");
            let inventory = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Ollama management");
            ui.label(ollama_inventory_status(inventory));
            if inventory.is_some_and(|data| data["success"] == true) {
                ui.label(
                    if inventory.is_some_and(|data| data["running_status_available"] == true) {
                        "Resident status is available."
                    } else {
                        "Resident status is unknown; deletion stays disabled."
                    },
                );
            }
            let label = ui.label("Exact model name (including tag)");
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            let ready = !self.entity.trim().is_empty();
            let deletable = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Ollama management")
                .is_some_and(|data| {
                    data["running_status_available"] == true
                        && data["models"].as_array().is_some_and(|rows| {
                            rows.iter()
                                .filter(|row| row["name"].as_str() == Some(self.entity.as_str()))
                                .count()
                                == 1
                                && rows.iter().any(|row| {
                                    row["name"].as_str() == Some(self.entity.as_str())
                                        && row["running"] == false
                                })
                        })
                });
            ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(ready, egui::Button::new("Pull model"))
                    .clicked()
                {
                    self.confirm(
                        "Download Ollama model",
                        request(
                            "model_manage",
                            json!({"action":"pull", "model":self.entity, "confirmed":true}),
                        ),
                    );
                }
                if ui
                    .add_enabled(deletable, egui::Button::new("Delete installed model"))
                    .clicked()
                {
                    self.confirm(
                        "Delete Ollama model",
                        request(
                            "model_manage",
                            json!({"action":"delete", "model":self.entity, "confirmed":true}),
                        ),
                    );
                }
            });
            return;
        }
        if self.current() != "Benchmark" {
            return;
        }
        ui.heading("Benchmarks and evaluations");
        ui.small("Inference runs only after explicit confirmation. Prompts may reach the configured model provider.");
        egui::ComboBox::from_label("Operation")
            .selected_text(&self.benchmark_operation)
            .show_ui(ui, |ui| {
                for operation in [
                    "Hardware benchmark",
                    "Evaluation suite",
                    "Prompt evaluation",
                    "Evaluation drift",
                    "Compare model routes",
                    "Evaluation report",
                    "Record evaluation result",
                ] {
                    ui.selectable_value(&mut self.benchmark_operation, operation.into(), operation);
                }
            });
        match self.benchmark_operation.as_str() {
            "Hardware benchmark" => {
                let label = ui.label("Model (empty uses the configured default)");
                ui.text_edit_singleline(&mut self.benchmark_model)
                    .labelled_by(label.id);
                let label = ui.label("Prompt sent to the benchmark model");
                ui.text_edit_multiline(&mut self.benchmark_prompt)
                    .labelled_by(label.id);
                ui.horizontal(|ui| {
                    ui.label("Output tokens");
                    ui.add(egui::DragValue::new(&mut self.benchmark_num_tokens).range(1..=1000));
                    ui.label("Context tokens");
                    ui.add(
                        egui::DragValue::new(&mut self.benchmark_context_tokens)
                            .range(4096..=32768),
                    );
                });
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
                let label = ui.label("History label for the built-in evaluation suite");
                ui.text_edit_singleline(&mut self.benchmark_suite_name)
                    .labelled_by(label.id);
                let label = ui.label("Model override (empty uses configured default)");
                ui.text_edit_singleline(&mut self.benchmark_model)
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
                ui.text_edit_multiline(&mut self.benchmark_prompt)
                    .labelled_by(label.id);
                let label = ui.label("Variables (JSON object of scalar values)");
                ui.text_edit_multiline(&mut self.prompt_eval_variables)
                    .labelled_by(label.id);
                let variables_valid = serde_json::from_str::<Value>(&self.prompt_eval_variables)
                    .is_ok_and(|value| value.as_object().is_some());
                if !variables_valid {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        "Variables must be a JSON object.",
                    );
                }
                let enabled = self.can_edit_context()
                    && !self.benchmark_prompt.trim().is_empty()
                    && variables_valid;
                if ui
                    .add_enabled(enabled, egui::Button::new("Evaluate prompt template"))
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
                ui.text_edit_singleline(&mut self.benchmark_suite_name)
                    .labelled_by(label.id);
                ui.small("Runs the suite and records its result in evaluation history.");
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
                ui.text_edit_multiline(&mut self.benchmark_prompt)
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
        if self.snapshot_view == "Benchmark" {
            if let Some(snapshot) = self.snapshot.as_ref() {
                ui.separator();
                ui.heading("Latest stored hardware benchmark");
                if snapshot["available"] == true {
                    for key in [
                        "model",
                        "ttft_ms",
                        "call_latency_ms",
                        "latency_basis",
                        "tokens_per_second",
                        "hardware_score",
                        "timestamp",
                    ] {
                        ui.horizontal(|ui| {
                            ui.label(key);
                            ui.monospace(crate::records::display(&snapshot[key]));
                        });
                    }
                } else {
                    ui.label("No stored benchmark summary is available.");
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::ollama_inventory_status;
    use serde_json::json;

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
}
