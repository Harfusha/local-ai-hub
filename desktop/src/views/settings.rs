use super::super::*;

const ACTIVITY_MODES: &[(&str, &str, &str)] = &[
    (
        "active",
        "Active",
        "Use the Hub for regular agent work and model requests.",
    ),
    (
        "gaming",
        "Gaming",
        "Pause background work and request model unloading to free resources.",
    ),
    (
        "maintenance",
        "Maintenance",
        "Perform maintenance while normal agent execution is paused.",
    ),
    (
        "preprocessing",
        "Preprocessing",
        "Prepare repository indexes before returning to regular work.",
    ),
];

fn observed_activity_mode(snapshot: Option<&Value>) -> Option<&str> {
    let snapshot =
        snapshot.filter(|snapshot| snapshot["success"] == true && snapshot["degraded"] != true)?;
    let mode = snapshot["mode"].as_str()?;
    ACTIVITY_MODES
        .iter()
        .any(|(value, _, _)| *value == mode)
        .then_some(mode)
}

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

        for (title, description, operations) in [
            (
                "Status and discovery",
                "Find an installed client and inspect its current connection.",
                &CLIENT_OPERATIONS[..2],
            ),
            (
                "Instructions",
                "Generate and manage the instructions used by your agents.",
                &CLIENT_OPERATIONS[2..6],
            ),
            (
                "Configuration",
                "Apply the integration settings for the selected client.",
                &CLIENT_OPERATIONS[6..],
            ),
        ] {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, title, description);
                ui.horizontal_wrapped(|ui| {
                    for &(label, name) in operations {
                        self.client_operation_button(ui, ctx, root_ready, label, name);
                    }
                });
            });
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
        if matches!(self.current(), "Settings" | "Client integrations") {
            self.settings_content(ui, ctx);
        } else {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                self.settings_content(ui, ctx);
            });
        }
    }

    fn activity_mode_settings(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        theme::section_heading(
            ui,
            "Activity mode",
            "Choose how the Hub uses this machine. The change applies to the whole Hub.",
        );
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Settings — activity mode");
        let observed = observed_activity_mode(snapshot).map(str::to_owned);
        ui.horizontal_wrapped(|ui| {
            ui.label("Current observed mode");
            let label = observed
                .as_deref()
                .and_then(|mode| ACTIVITY_MODES.iter().find(|(value, _, _)| *value == mode))
                .map_or("Not reported", |(_, label, _)| *label);
            let color = if observed.is_some() {
                theme::accent(ui)
            } else {
                theme::muted(ui)
            };
            theme::badge(ui, label, color);
        });
        if let Some(mode) = &observed {
            self.mode = mode.clone();
        } else {
            ui.small("Refresh to read the current mode. Choosing a mode below does not change the Hub until you confirm.");
        }
        if snapshot.is_some_and(|snapshot| snapshot["degraded"] == true) {
            ui.colored_label(ui.visuals().warn_fg_color, "The Hub reports invalid mode state. Review the result before choosing a recovery mode.");
        }
        if observed.as_deref() == Some("preprocessing") {
            ui.small(
                match snapshot.and_then(|value| value["preprocessing_ready"].as_bool()) {
                    Some(true) => "Preprocessing is ready.",
                    Some(false) => "Preprocessing is not ready yet.",
                    None => "Preprocessing readiness has not been reported.",
                },
            );
        }
        let selection_id = egui::Id::unique(("activity_mode_choice", self.scope_id));
        let mut selected = ctx
            .data(|data| data.get_temp::<String>(selection_id))
            .or_else(|| observed.clone())
            .unwrap_or_default();
        ui.add_space(8.0);
        ui.horizontal_wrapped(|ui| {
            for (value, label, _) in ACTIVITY_MODES {
                ui.selectable_value(&mut selected, (*value).to_owned(), *label);
            }
        });
        ctx.data_mut(|data| data.insert_temp(selection_id, selected.clone()));
        if let Some((_, _, description)) = ACTIVITY_MODES
            .iter()
            .find(|(value, _, _)| *value == selected)
        {
            ui.label(*description);
        }
        ui.add_space(8.0);
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    ACTIVITY_MODES
                        .iter()
                        .any(|(value, _, _)| *value == selected),
                    egui::Button::new("Apply activity mode"),
                )
                .clicked()
            {
                self.confirm(
                    &format!("Set Hub activity mode to {selected}"),
                    request("mode", json!({"mode": selected, "confirmed": true})),
                );
            }
            if ui.button("Refresh current mode").clicked() {
                self.refresh(ctx);
            }
        });
    }

    fn settings_content(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Settings — activity mode" {
            self.activity_mode_settings(ui, ctx);
            return;
        }
        if self.current() == "Agent setup" {
            self.agent_setup(ui, ctx);
            return;
        }
        if self.current() == "Client integrations" {
            self.client_integrations(ui, ctx);
            return;
        }
        if self.current() == "Instruction compression" {
            theme::section_heading(
                ui,
                "1. Prepare instructions",
                "Create a candidate before applying any changes.",
            );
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
            ui.add_space(12.0);
            ui.separator();
            theme::section_heading(
                ui,
                "2. Review the candidate",
                "Select the generated manifest and inspect its exact contents.",
            );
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
            ui.add_space(12.0);
            ui.separator();
            theme::section_heading(
                ui,
                "3. Apply or restore",
                "Use the reviewed candidate, or restore its original files.",
            );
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
            self.release_updates(ui);
            return;
        }
        if self.current() == "Settings" {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    "Appearance",
                    "Your theme preference is saved on this device.",
                );
                let previous = self.appearance;
                let label = ui.label("Theme");
                ui.horizontal_wrapped(|ui| {
                    for appearance in [
                        crate::settings::Appearance::System,
                        crate::settings::Appearance::Light,
                        crate::settings::Appearance::Dark,
                    ] {
                        if ui
                            .add(
                                egui::Button::new(appearance.label())
                                    .selected(self.appearance == appearance)
                                    .min_size(egui::vec2(106.0, 40.0)),
                            )
                            .labelled_by(label.id)
                            .clicked()
                        {
                            self.appearance = appearance;
                        }
                    }
                });
                if self.appearance != previous {
                    ctx.set_theme(self.appearance.preference());
                }
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, "Hub configuration", "Review changes before saving.");
                if self.settings_draft.render(ui) {
                    let patch = self.settings_draft.patch();
                    if !patch.is_empty() {
                        self.confirm("Save settings", request("settings_batch", json!({"settings": patch, "expected_revision": self.settings_draft.revision(), "confirmed": true})));
                    }
                }
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, "Telemetry", "Choose how much detail is recorded for requests and runtime activity.");
                ui.small("Detailed telemetry may retain sensitive request content.");
                ui.horizontal_wrapped(|ui| {
                    for (title, mode) in [("Telemetry off", "off"), ("Minimal telemetry", "minimal"), ("Detailed telemetry", "full")] {
                        if ui.add_enabled(!self.settings_draft.revision().is_empty(), egui::Button::new(title)).clicked() {
                            self.confirm(&format!("{title} (may retain sensitive request content)"), request("telemetry", json!({"mode": mode, "expected_revision": self.settings_draft.revision(), "confirmed": true})));
                        }
                    }
                });
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, "Restore defaults", "Remove configuration overrides and return to the Hub's default settings.");
                if ui.add_enabled(!self.settings_draft.revision().is_empty(), egui::Button::new("Reset configuration overrides")).clicked() {
                    self.confirm("Reset configuration overrides", request("config_reset", json!({"expected_revision": self.settings_draft.revision(), "confirmed": true})));
                }
            });
        } else {
            ui.small("Change activity mode from the top toolbar.");
        }
    }

    fn release_updates(&mut self, ui: &mut egui::Ui) {
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Updates");
        let eligible = snapshot.and_then(|value| value["eligible"].as_bool());
        let git_checkout = snapshot.is_some_and(|value| value["git_checkout"] == true);
        let checkout_reference = snapshot
            .and_then(|value| value.pointer("/check/upstream"))
            .and_then(Value::as_str)
            .filter(|name| !name.is_empty())
            .map(str::to_owned);
        let checkout_counts = snapshot.and_then(|value| {
            let check = &value["check"];
            Some((check["ahead"].as_u64()?, check["behind"].as_u64()?))
        });
        let status = snapshot
            .and_then(|value| value.pointer("/check/status"))
            .and_then(Value::as_str)
            .map(str::to_owned);
        let busy = snapshot.is_some_and(|value| value["busy"] == true);
        let candidate = snapshot
            .and_then(|value| update_candidate("Updates", value))
            .map(|(version, revision)| (version.to_owned(), revision.to_owned()));

        theme::card(ui).show(ui, |ui| {
            ui.set_width(ui.available_width());
            if busy {
                theme::section_heading(
                    ui,
                    "Update in progress",
                    "Use Refresh to check the latest progress.",
                );
            } else if let Some((version, revision)) = candidate.as_ref() {
                theme::section_heading(
                    ui,
                    &format!("Version {version} is available"),
                    "Installing this release restarts the Hub.",
                );
                if theme::primary_button(ui, "Review installation").clicked() {
                    self.confirm(
                        &format!("Install {version} and restart the Hub"),
                        update_install_request(version, revision),
                    );
                }
            } else if git_checkout {
                theme::section_heading(
                    ui,
                    "Git checkout",
                    "Compares this checkout with its last fetched upstream. Use Git to apply repository updates.",
                );
                match status.as_deref() {
                    Some("checking") => ui.label("Checking Git status…"),
                    Some("check_failed") => ui.label("Git status could not be read."),
                    Some("checkout") => match (checkout_reference.as_deref(), checkout_counts) {
                        (Some(upstream), Some((ahead, behind))) => {
                            ui.label(format!("{upstream} · {ahead} ahead · {behind} behind"))
                        }
                        (None, _) => ui.label("This checkout has no tracked upstream."),
                        _ => ui.label("Git has no comparison for this checkout."),
                    },
                    _ => ui.label("Check the current Git status."),
                };
            } else {
                let (title, detail) = match status.as_deref() {
                    Some("checking") => ("Checking for updates", "Use Refresh to see the result."),
                    Some("unavailable") => (
                        "Updates unavailable",
                        "This installation is managed outside the Hub.",
                    ),
                    Some("check_failed") => {
                        ("Update check failed", "Check the connection and try again.")
                    }
                    Some("up_to_date") => (
                        "You are up to date",
                        "The update check found no newer release.",
                    ),
                    _ => (
                        "Hub updates",
                        "Check for a newer release for this installation.",
                    ),
                };
                theme::section_heading(ui, title, detail);
            }
            if ui
                .add_enabled(
                    (eligible != Some(false) || git_checkout)
                        && !busy
                        && status.as_deref() != Some("checking"),
                    egui::Button::new(if git_checkout {
                        "Check Git status"
                    } else {
                        "Check for updates"
                    }),
                )
                .clicked()
            {
                self.confirm("Updates", update_check_request());
            }
        });
    }
}

#[cfg(test)]
mod activity_mode_tests {
    use super::*;

    fn click_mode_control(app: &mut Desktop, ctx: &egui::Context, label: &str) {
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(800.0, 500.0),
        ));
        let output = crate::run_ui_frame(
            ctx,
            egui::RawInput {
                screen_rect,
                ..Default::default()
            },
            |ui| app.settings(ui, ctx),
        );
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some(label))
                    .then(|| node.bounds().unwrap())
            })
            .unwrap_or_else(|| panic!("Missing mode control: {label}"));
        assert!(
            bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 500.0,
            "Mode control must fit the compact window: {label}"
        );
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                ctx,
                egui::RawInput {
                    screen_rect,
                    events: vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| app.settings(ui, ctx),
            );
        }
    }

    #[test]
    fn activity_mode_controls_stage_every_canonical_mode_without_optimistic_state() {
        for (mode, label, _) in ACTIVITY_MODES {
            let mut app = Desktop::new();
            app.auto_probe = false;
            let (page, view) = view_destination("Settings — activity mode").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Settings — activity mode".into();
            app.snapshot =
                Some(json!({"success":true,"mode":"maintenance","revision":4,"degraded":false}));
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            click_mode_control(&mut app, &ctx, label);
            assert!(app.pending.is_none());
            assert_eq!(
                app.mode, "maintenance",
                "selection is not an observed mode change"
            );
            click_mode_control(&mut app, &ctx, "Apply activity mode");
            assert_eq!(
                app.pending.as_ref().unwrap().payload,
                request("mode", json!({"mode":mode,"confirmed":true}))
            );
            assert!(
                app.operations.is_empty(),
                "mode writes wait for confirmation"
            );
            assert_eq!(app.mode, "maintenance");
        }
    }

    #[test]
    fn activity_mode_observation_requires_valid_successful_state() {
        assert_eq!(observed_activity_mode(None), None);
        assert_eq!(
            observed_activity_mode(Some(&json!({"mode":"active"}))),
            None
        );
        assert_eq!(
            observed_activity_mode(Some(&json!({"success":false,"mode":"active"}))),
            None
        );
        assert_eq!(
            observed_activity_mode(Some(
                &json!({"success":true,"mode":"active","degraded":true})
            )),
            None
        );
        assert_eq!(
            observed_activity_mode(Some(&json!({"success":true,"mode":"unknown"}))),
            None
        );
        assert_eq!(
            observed_activity_mode(Some(
                &json!({"success":true,"mode":"gaming","degraded":false})
            )),
            Some("gaming")
        );
    }
}
