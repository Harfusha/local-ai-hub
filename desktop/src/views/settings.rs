use super::super::*;

impl Desktop {
    fn agent_setup(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.small("Generate current agent integration files. Deployment is an explicit, confirmed choice.");
        if self.operator_catalog.is_empty() {
            if ui.button("Load agent setup actions").clicked() {
                self.refresh(ctx);
            }
            return;
        }
        ui.checkbox(
            &mut self.install_agent_artifacts,
            "Deploy generated files to configured agents",
        );
        let registered = self
            .operator_catalog
            .iter()
            .any(|operation| operation["name"] == AGENT_OPERATIONS[1].1);
        if ui
            .add_enabled(registered, egui::Button::new("Generate agent files"))
            .clicked()
        {
            self.run_operator_operation(
                ctx,
                AGENT_OPERATIONS[1].1,
                json!({"install":self.install_agent_artifacts}),
            );
        }
    }

    fn client_integrations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.small("Inspect and manage agent-client integration through named, scoped workflows.");
        if self.operator_catalog.is_empty() {
            if ui.button("Load client integration actions").clicked() {
                self.refresh(ctx);
            }
            return;
        }

        let clients = self
            .operator_catalog
            .iter()
            .find(|operation| operation["name"] == "Client status")
            .and_then(|operation| operation["fields"].as_array())
            .and_then(|fields| fields.first())
            .and_then(|field| field["choices"].as_array())
            .map(|choices| choices.iter().filter_map(Value::as_str).collect::<Vec<_>>())
            .unwrap_or_default();
        if clients.is_empty() {
            ui.label("Client integration choices are unavailable. Reload the catalog.");
            if ui.button("Reload client integration actions").clicked() {
                self.refresh(ctx);
            }
            return;
        }

        ui.horizontal(|ui| {
            ui.label("Agent client");
            egui::ComboBox::from_id_salt("client_integration_target")
                .selected_text(if self.client_name.is_empty() {
                    "Auto-detect"
                } else {
                    &self.client_name
                })
                .show_ui(ui, |ui| {
                    ui.selectable_value(&mut self.client_name, String::new(), "Auto-detect");
                    for client in &clients {
                        ui.selectable_value(&mut self.client_name, (*client).to_owned(), *client);
                    }
                });
        });
        let root_ready = !self.repo.trim().is_empty();
        if !root_ready {
            ui.label("Select a repository root in the toolbar first.");
        }

        ui.heading("Status and discovery");
        for &(label, name) in &CLIENT_OPERATIONS[..2] {
            self.client_operation_button(ui, ctx, root_ready, label, name);
        }
        ui.heading("Instructions");
        for &(label, name) in &CLIENT_OPERATIONS[2..6] {
            self.client_operation_button(ui, ctx, root_ready, label, name);
        }
        ui.heading("Configuration");
        for &(label, name) in &CLIENT_OPERATIONS[6..] {
            self.client_operation_button(ui, ctx, root_ready, label, name);
        }
    }

    fn client_operation_button(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        root_ready: bool,
        label: &str,
        name: &str,
    ) {
        let registered = self
            .operator_catalog
            .iter()
            .any(|operation| operation["name"] == name);
        if ui
            .add_enabled(root_ready && registered, egui::Button::new(label))
            .clicked()
        {
            let fields = match name {
                "Detect client" | "Apply VS Code config" => json!({}),
                _ => json!({"client":self.client_name}),
            };
            self.run_operator_operation(ctx, name, fields);
        }
    }

    pub(super) fn settings(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Agent setup" {
            self.agent_setup(ui, ctx);
            return;
        }
        if self.current() == "Client integrations" {
            self.client_integrations(ui, ctx);
            return;
        }
        if self.current() == "Instruction compression" {
            ui.small("Stage generates a local candidate and semantic review without replacing source files. Inspect the exact manifest before apply or restore; the reviewed digest must match.");
            ui.horizontal(|ui| {
                let label = ui.label("Model override (optional)");
                ui.text_edit_singleline(&mut self.compression_model)
                    .labelled_by(label.id);
            });
            ui.horizontal(|ui| {
                let label = ui.label("Staging directory override (optional)");
                if ui
                    .text_edit_singleline(&mut self.compression_staging_dir)
                    .labelled_by(label.id)
                    .changed()
                {
                    self.revision.clear();
                    self.clear_response();
                }
                if ui.button("Choose folder…").clicked() {
                    if let Some(path) = rfd::FileDialog::new().pick_folder() {
                        self.compression_staging_dir = path.to_string_lossy().into_owned();
                        self.revision.clear();
                        self.clear_response();
                    }
                }
            });
            ui.checkbox(
                &mut self.compression_all_agents,
                "Scan configured agent directories across detected user homes",
            );
            if self.compression_all_agents {
                ui.small("Uses .gemini, .codex, .claude, .agents, .cursor and .copilot directories; repository selection is not used.");
            }
            let stage_enabled = self.compression_all_agents || !self.repo.trim().is_empty();
            if ui
                .add_enabled(
                    stage_enabled,
                    egui::Button::new("Stage compressed instructions"),
                )
                .clicked()
            {
                let label = if self.compression_all_agents {
                    "Stage compressed instructions across detected user homes"
                } else {
                    "Stage compressed instructions"
                };
                self.confirm(
                    label,
                    instruction_stage_request(
                        &self.repo,
                        &self.compression_model,
                        &self.compression_staging_dir,
                        self.compression_all_agents,
                    ),
                );
            }
            if ui.button("Choose staged manifest…").clicked() {
                if let Some(path) = rfd::FileDialog::new()
                    .add_filter("Instruction manifest", &["json"])
                    .set_file_name("manifest.json")
                    .pick_file()
                {
                    if path.file_name().and_then(|name| name.to_str()) == Some("manifest.json") {
                        self.entity = path.to_string_lossy().into_owned();
                        self.revision.clear();
                        self.clear_response();
                    } else {
                        self.status =
                            "Select manifest.json from an instruction staging folder.".into();
                    }
                }
            }
            ui.label(if self.entity.is_empty() {
                "No staged manifest selected."
            } else {
                &self.entity
            });
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new("Review staged bytes"),
                )
                .clicked()
            {
                self.refresh(ctx);
            }
            let status = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Instruction review")
                .filter(|data| {
                    data["manifest_sha256"].as_str() == Some(self.revision.as_str())
                        && data["manifest"].as_str() == Some(self.entity.as_str())
                })
                .and_then(|data| data["status"].as_str())
                .unwrap_or("");
            let staged = status == "staged";
            let applied = status == "applied";
            ui.horizontal_wrapped(|ui| {
                for (title, action, allowed) in [
                    ("Apply reviewed instructions", "apply", staged),
                    ("Restore original instructions", "restore", applied),
                ] {
                    if ui.add_enabled(allowed && !self.revision.is_empty(), egui::Button::new(title)).clicked() {
                        self.confirm(title, request("instruction_manifest", json!({
                            "root":self.repo, "manifest":self.entity, "manifest_sha256":self.revision,
                            "staging_dir":self.compression_staging_dir,
                            "action":action,"confirmed":true})));
                    }
                }
            });
            return;
        }
        if self.current() == "Updates" {
            ui.small("Managed installations only. The Hub checks the exact release candidate again before scheduling the update and restart.");
            if ui.button("Check for updates").clicked() {
                self.confirm(
                    "Updates",
                    request("update_check", json!({"confirmed": true})),
                );
            }
            ui.label(format!(
                "Candidate: {} / {}",
                self.update_version, self.update_revision
            ));
            if ui
                .add_enabled(
                    !self.update_version.is_empty() && self.update_revision.len() == 40,
                    egui::Button::new("Install reviewed candidate"),
                )
                .clicked()
            {
                self.confirm("Install reviewed release and restart Hub", request("update_install", json!({
                    "version": self.update_version, "revision": self.update_revision, "confirmed": true})));
            }
            return;
        }
        if self.current() == "Settings" {
            ui.heading("Appearance");
            ui.small("Choose Light, Dark, or follow the system theme. This preference is stored with eframe's window memory.");
            let previous = self.appearance;
            egui::ComboBox::from_label("Theme")
                .selected_text(self.appearance.label())
                .show_ui(ui, |ui| {
                    for appearance in [
                        crate::settings::Appearance::System,
                        crate::settings::Appearance::Light,
                        crate::settings::Appearance::Dark,
                    ] {
                        ui.selectable_value(&mut self.appearance, appearance, appearance.label());
                    }
                });
            if self.appearance != previous {
                ctx.set_theme(self.appearance.preference());
            }
            ui.separator();
            ui.heading("Configuration settings");
            ui.small("Changes are reviewed and confirmed before they are sent to the Hub.");
            if self.settings_draft.render(ui) {
                let patch = self.settings_draft.patch();
                if !patch.is_empty() {
                    self.confirm(
                        "Save settings",
                        request(
                            "settings_batch",
                            json!({"settings": patch, "expected_revision": self.settings_draft.revision(), "confirmed": true}),
                        ),
                    );
                }
            }
            ui.separator();
            ui.heading("Telemetry");
            ui.small("Detailed telemetry may retain sensitive request content.");
            ui.horizontal_wrapped(|ui| {
                for (title, mode) in [
                    ("Telemetry off", "off"),
                    ("Minimal telemetry", "minimal"),
                    ("Detailed telemetry", "full"),
                ] {
                    if ui.add_enabled(!self.settings_draft.revision().is_empty(), egui::Button::new(title)).clicked() {
                        self.confirm(
                            &format!("{title} (may retain sensitive request content)"),
                            request("telemetry", json!({"mode": mode, "expected_revision": self.settings_draft.revision(), "confirmed": true})),
                        );
                    }
                }
                if ui.add_enabled(!self.settings_draft.revision().is_empty(), egui::Button::new("Reset configuration overrides")).clicked() {
                    self.confirm(
                        "Reset configuration overrides",
                        request("config_reset", json!({"expected_revision": self.settings_draft.revision(), "confirmed": true})),
                    );
                }
            });
        } else {
            ui.small("Change activity mode from the top toolbar.");
        }
    }
}
