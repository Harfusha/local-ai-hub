use super::super::*;

fn knowledge_action_disabled_reason(
    root_ready: bool,
    inputs_ready: bool,
    registered: bool,
    unique_operation_id: bool,
) -> Option<&'static str> {
    if !root_ready {
        Some("Select a repository root before using this action.")
    } else if !registered {
        Some("This action is not available in the loaded Hub operator catalog.")
    } else if !unique_operation_id {
        Some("Choose an operation ID that is not assigned to another mutation.")
    } else if !inputs_ready {
        Some("Complete the required fields above to enable this action.")
    } else {
        None
    }
}

impl Desktop {
    fn knowledge_button(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        label: &str,
        operation: &str,
        fields: Value,
        inputs_ready: bool,
    ) {
        let root_ready = !self.repo.trim().is_empty();
        let registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == operation)
            && KNOWLEDGE_OPERATIONS.contains(&operation);
        let operation_id = fields["operation-id"].as_str().unwrap_or_default();
        let known_ids = [
            self.knowledge_init_operation_id.as_str(),
            self.knowledge_save_operation_id.as_str(),
            self.knowledge_review_operation_id.as_str(),
            self.knowledge_batch_operation_id.as_str(),
            self.knowledge_handoff_export_operation_id.as_str(),
        ];
        let unique_operation_id = knowledge_operation_id_is_unique(operation_id, &known_ids);
        let disabled_reason = knowledge_action_disabled_reason(
            root_ready,
            inputs_ready,
            registered,
            unique_operation_id,
        );
        if ui
            .add_enabled(
                root_ready && inputs_ready && registered && unique_operation_id,
                egui::Button::new(label),
            )
            .clicked()
        {
            if matches!(
                operation,
                "Knowledge batch preview" | "Handoff export preview" | "Handoff resume preview"
            ) {
                self.knowledge_preview_digest.clear();
                self.knowledge_handoff_revision.clear();
            }
            self.run_operator_operation(ctx, operation, fields);
        }
        if let Some(reason) = disabled_reason {
            ui.small(reason);
        }
    }

    pub(super) fn knowledge(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.heading("Repository knowledge");
        ui.small("Search, review, and hand off repository knowledge. Actions are limited to the loaded local operator catalog.");
        if self.operator_catalog.is_empty() {
            ui.label("Knowledge actions have not been loaded.");
            if ui.button("Load knowledge actions").clicked() {
                self.refresh(ctx);
            }
            return;
        }
        let root_ready = !self.repo.trim().is_empty();
        if !root_ready {
            ui.label("Select the repository root in the toolbar first.");
        }

        ui.collapsing("Knowledge index and search", |ui| {
            ui.horizontal_wrapped(|ui| {
                self.knowledge_button(ui, ctx, "Catalog", "Knowledge catalog", json!({}), true);
                self.knowledge_button(
                    ui,
                    ctx,
                    "Validate index",
                    "Knowledge validate",
                    json!({}),
                    true,
                );
                self.knowledge_button(ui, ctx, "Audit index", "Knowledge audit", json!({}), true);
                self.knowledge_button(
                    ui,
                    ctx,
                    "Sync status",
                    "Knowledge sync status",
                    json!({}),
                    true,
                );
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Query");
                ui.text_edit_singleline(&mut self.knowledge_query)
                    .labelled_by(label.id);
                let label = ui.label("Result limit");
                ui.add(egui::DragValue::new(&mut self.knowledge_limit).range(1..=1000))
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Search knowledge",
                "Knowledge query",
                json!({"query":self.knowledge_query,"limit":self.knowledge_limit.to_string()}),
                true,
            );
        });

        ui.collapsing("Repository changes", |ui| {
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Base revision");
                ui.text_edit_singleline(&mut self.knowledge_base)
                    .labelled_by(label.id);
                let label = ui.label("Head revision");
                ui.text_edit_singleline(&mut self.knowledge_head)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Compare knowledge revisions",
                "Knowledge diff",
                json!({"base":self.knowledge_base,"head":self.knowledge_head}),
                !self.knowledge_base.trim().is_empty(),
            );
            let label = ui.label("Changed repository-relative paths, one per line");
            ui.text_edit_multiline(&mut self.knowledge_paths)
                .labelled_by(label.id);
            self.knowledge_button(
                ui,
                ctx,
                "Inspect impact",
                "Knowledge impact",
                json!({"changed-path":self.knowledge_paths}),
                !self.knowledge_paths.trim().is_empty(),
            );
        });

        ui.collapsing("Finding remediation", |ui| {
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Finding ID");
                ui.text_edit_singleline(&mut self.knowledge_finding).labelled_by(label.id);
                let label = ui.label("Subject digest");
                ui.text_edit_singleline(&mut self.knowledge_subject).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview remediation",
                "Knowledge remediation preview",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject}),
                !self.knowledge_finding.trim().is_empty() && !self.knowledge_subject.trim().is_empty(),
            );
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Agent OS task ID");
                ui.text_edit_singleline(&mut self.knowledge_task_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Apply remediation",
                "Knowledge remediation apply",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject,"task-id":self.knowledge_task_id}),
                !self.knowledge_finding.trim().is_empty()
                    && !self.knowledge_subject.trim().is_empty()
                    && !self.knowledge_task_id.trim().is_empty(),
            );
        });

        ui.collapsing("Knowledge records", |ui| {
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Project UUID");
                ui.text_edit_singleline(&mut self.knowledge_project_id).labelled_by(label.id);
                ui.label("Mode");
                egui::ComboBox::from_label("Knowledge mode")
                    .selected_text(&self.knowledge_mode)
                    .show_ui(ui, |ui| {
                        for mode in ["shared", "review_only", "read_only"] {
                            ui.selectable_value(&mut self.knowledge_mode, mode.into(), mode);
                        }
                    });
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Initialization operation ID (reuse only to retry)");
                ui.text_edit_singleline(&mut self.knowledge_init_operation_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Initialize knowledge",
                "Initialize knowledge",
                json!({"project-id":self.knowledge_project_id,"knowledge-mode":self.knowledge_mode,"operation-id":self.knowledge_init_operation_id}),
                true,
            );

            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Record JSON file");
                ui.text_edit_singleline(&mut self.knowledge_record_file).labelled_by(label.id);
                if ui.button("Browse…").clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter("JSON files", &["json"])
                        .pick_file()
                    {
                        self.knowledge_record_file = path.to_string_lossy().into_owned();
                    }
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Expected revision (blank for create)");
                ui.text_edit_singleline(&mut self.knowledge_revision).labelled_by(label.id);
                let label = ui.label("Save operation ID (reuse only to retry)");
                ui.text_edit_singleline(&mut self.knowledge_save_operation_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview record batch",
                "Knowledge batch preview",
                json!({"record-file":self.knowledge_record_file}),
                !self.knowledge_record_file.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Save knowledge record",
                "Save knowledge record",
                json!({"record-file":self.knowledge_record_file,"expected-revision":self.knowledge_revision,"operation-id":self.knowledge_save_operation_id}),
                !self.knowledge_record_file.trim().is_empty(),
            );

            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Finding ID");
                ui.text_edit_singleline(&mut self.knowledge_finding)
                    .labelled_by(label.id);
                let label = ui.label("Subject digest");
                ui.text_edit_singleline(&mut self.knowledge_subject)
                    .labelled_by(label.id);
            });
            ui.horizontal_wrapped(|ui| {
                ui.label("Decision");
                egui::ComboBox::from_label("Knowledge decision")
                    .selected_text(&self.knowledge_decision)
                    .show_ui(ui, |ui| {
                        for decision in ["acceptable", "expected", "confirmed_issue", "false_positive", "deferred"] {
                            ui.selectable_value(&mut self.knowledge_decision, decision.into(), decision);
                        }
                    });
                let label = ui.label("Expected revision");
                ui.text_edit_singleline(&mut self.knowledge_revision)
                    .labelled_by(label.id);
            });
            let label = ui.label("Reason for review decision");
            ui.text_edit_multiline(&mut self.knowledge_reason)
                .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Review operation ID (reuse only to retry)");
                ui.text_edit_singleline(&mut self.knowledge_review_operation_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Record finding review",
                "Review knowledge finding",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject,"decision":self.knowledge_decision,"reason":self.knowledge_reason,"expected-revision":self.knowledge_revision,"operation-id":self.knowledge_review_operation_id}),
                !self.knowledge_finding.trim().is_empty()
                    && !self.knowledge_subject.trim().is_empty()
                    && !self.knowledge_reason.trim().is_empty(),
            );
        });

        ui.collapsing("Batch operations and projection", |ui| {
            ui.label("Preview digest is captured from the latest successful preview.");
            ui.horizontal_wrapped(|ui| {
                ui.label("Preview digest");
                ui.monospace(if self.knowledge_preview_digest.is_empty() {
                    "Run preview first"
                } else {
                    &self.knowledge_preview_digest
                });
                let label = ui.label("Batch operation ID (retain for recovery)");
                ui.text_edit_singleline(&mut self.knowledge_batch_operation_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Apply batch",
                "Knowledge batch apply",
                json!({"record-file":self.knowledge_record_file,"preview-digest":self.knowledge_preview_digest,"operation-id":self.knowledge_batch_operation_id}),
                !self.knowledge_record_file.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty()
                    && !self.knowledge_batch_operation_id.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Recover batch",
                "Knowledge batch recovery",
                json!({"record-file":self.knowledge_record_file,"preview-digest":self.knowledge_preview_digest,"operation-id":self.knowledge_batch_operation_id}),
                !self.knowledge_record_file.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty()
                    && !self.knowledge_batch_operation_id.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Rebuild projection",
                "Rebuild knowledge projection",
                json!({}),
                true,
            );
        });

        ui.collapsing("Task handoffs", |ui| {
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Maximum handoffs");
                ui.add(egui::DragValue::new(&mut self.knowledge_limit).range(1..=1000))
                    .labelled_by(label.id);
                self.knowledge_button(
                    ui,
                    ctx,
                    "List handoffs",
                    "List task handoffs",
                    json!({"limit":self.knowledge_limit.to_string()}),
                    true,
                );
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Preflight task limit");
                ui.add(egui::DragValue::new(&mut self.knowledge_handoff_limit).range(1..=64))
                    .labelled_by(label.id);
                self.knowledge_button(
                    ui,
                    ctx,
                    "Run preflight",
                    "Handoff preflight",
                    json!({"limit":self.knowledge_handoff_limit.to_string()}),
                    true,
                );
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Task ID");
                ui.text_edit_singleline(&mut self.knowledge_task_id)
                    .labelled_by(label.id);
                ui.checkbox(&mut self.knowledge_historical, "Include historical verification");
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview handoff export",
                "Handoff export preview",
                json!({"task-id":self.knowledge_task_id,"include-historical-verification":self.knowledge_historical}),
                !self.knowledge_task_id.trim().is_empty(),
            );
            ui.horizontal_wrapped(|ui| {
                ui.label("Expected revision");
                ui.monospace(if self.knowledge_handoff_revision.is_empty() {
                    "Run preview first"
                } else {
                    &self.knowledge_handoff_revision
                });
                ui.label("Preview digest");
                ui.monospace(if self.knowledge_preview_digest.is_empty() {
                    "Run preview first"
                } else {
                    &self.knowledge_preview_digest
                });
                let label = ui.label("Export operation ID (reuse only to retry)");
                ui.text_edit_singleline(&mut self.knowledge_handoff_export_operation_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Export reviewed handoff",
                "Handoff export apply",
                json!({"task-id":self.knowledge_task_id,"expected-revision":self.knowledge_handoff_revision,"preview-digest":self.knowledge_preview_digest,"operation-id":self.knowledge_handoff_export_operation_id,"include-historical-verification":self.knowledge_historical}),
                !self.knowledge_task_id.trim().is_empty()
                    && !self.knowledge_handoff_revision.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty()
                    && !self.knowledge_handoff_export_operation_id.trim().is_empty(),
            );

            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Handoff ID");
                ui.text_edit_singleline(&mut self.knowledge_handoff_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview handoff resume",
                "Handoff resume preview",
                json!({"handoff-id":self.knowledge_handoff_id}),
                !self.knowledge_handoff_id.trim().is_empty(),
            );
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Resume task ID");
                ui.text_edit_singleline(&mut self.knowledge_task_id)
                    .labelled_by(label.id);
                ui.label("Expected revision");
                ui.monospace(if self.knowledge_handoff_revision.is_empty() {
                    "Run preview first"
                } else {
                    &self.knowledge_handoff_revision
                });
            });
            self.knowledge_button(
                ui,
                ctx,
                "Apply handoff resume",
                "Handoff resume apply",
                json!({"handoff-id":self.knowledge_handoff_id,"task-id":self.knowledge_task_id,"expected-revision":self.knowledge_handoff_revision,"preview-digest":self.knowledge_preview_digest}),
                !self.knowledge_handoff_id.trim().is_empty()
                    && !self.knowledge_task_id.trim().is_empty()
                    && !self.knowledge_handoff_revision.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty(),
            );
        });
    }
}

#[cfg(test)]
mod tests {
    use super::knowledge_action_disabled_reason;

    #[test]
    fn knowledge_actions_explain_why_they_are_disabled() {
        assert_eq!(
            knowledge_action_disabled_reason(false, false, false, false),
            Some("Select a repository root before using this action.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, false, true),
            Some("This action is not available in the loaded Hub operator catalog.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, true, false),
            Some("Choose an operation ID that is not assigned to another mutation.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, false, true, true),
            Some("Complete the required fields above to enable this action.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, true, true),
            None
        );
    }
}
