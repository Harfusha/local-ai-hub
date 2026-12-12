use super::super::*;

#[path = "i18n/settings.rs"]
mod translations;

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
        ui.small(translations::text(self.locale, "Generate current agent integration files. Deployment is an explicit, confirmed choice."));
        if self.operator_catalog.is_empty() {
            if ui
                .button(translations::text(self.locale, "Load agent setup actions"))
                .clicked()
            {
                self.refresh(ctx);
            }
            return;
        }
        ui.checkbox(
            &mut self.install_agent_artifacts,
            translations::text(self.locale, "Deploy generated files to configured agents"),
        );
        let registered = self
            .operator_catalog
            .iter()
            .any(|operation| operation["name"] == AGENT_OPERATIONS[1].1);
        if ui
            .add_enabled(
                registered,
                egui::Button::new(translations::text(self.locale, "Generate agent files")),
            )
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
        ui.small(translations::text(
            self.locale,
            "Inspect and manage agent-client integration through named, scoped workflows.",
        ));
        if self.operator_catalog.is_empty() {
            if ui
                .button(translations::text(
                    self.locale,
                    "Load client integration actions",
                ))
                .clicked()
            {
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
            ui.label(translations::text(
                self.locale,
                "Client integration choices are unavailable. Reload the catalog.",
            ));
            if ui
                .button(translations::text(
                    self.locale,
                    "Reload client integration actions",
                ))
                .clicked()
            {
                self.refresh(ctx);
            }
            return;
        }

        ui.horizontal(|ui| {
            let label = ui.label(translations::text(self.locale, "Agent client"));
            egui::ComboBox::from_id_salt("client_integration_target")
                .selected_text(if self.client_name.is_empty() {
                    translations::text(self.locale, "Auto-detect")
                } else {
                    &self.client_name
                })
                .show_ui(ui, |ui| {
                    ui.selectable_value(
                        &mut self.client_name,
                        String::new(),
                        translations::text(self.locale, "Auto-detect"),
                    );
                    for client in &clients {
                        ui.selectable_value(&mut self.client_name, (*client).to_owned(), *client);
                    }
                })
                .response
                .labelled_by(label.id);
        });
        let root_ready = !self.repo.trim().is_empty();
        if !root_ready {
            ui.label(translations::text(
                self.locale,
                "Select a repository root in the toolbar first.",
            ));
        }

        for (title, description, operations) in [
            (
                "Status and discovery",
                "Detect clients and review their reported capabilities.",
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
                theme::section_heading(
                    ui,
                    translations::text(self.locale, title),
                    translations::text(self.locale, description),
                );
                ui.horizontal_wrapped(|ui| {
                    for &(label, name) in operations {
                        self.client_operation_button(
                            ui,
                            ctx,
                            root_ready,
                            translations::text(self.locale, label),
                            name,
                        );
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
        let unavailable = root_ready && !registered;
        let response = ui.add_enabled(root_ready && registered, egui::Button::new(label));
        let response = if unavailable {
            let hint = translations::text(
                self.locale,
                "This action is not available in the loaded operator catalog.",
            );
            let reason = translations::text(self.locale, "Not in the loaded Hub catalog");
            let reason_response = ui.small(reason);
            reason_response.widget_info(|| {
                egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), reason)
            });
            response.on_disabled_hover_text(hint)
        } else {
            response
        };
        if response.clicked() {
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
            translations::text(self.locale, "Activity mode"),
            translations::text(
                self.locale,
                "Choose how the Hub uses this machine. The change applies to the whole Hub.",
            ),
        );
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Settings — activity mode");
        let observed = observed_activity_mode(snapshot).map(str::to_owned);
        ui.horizontal_wrapped(|ui| {
            ui.label(translations::text(self.locale, "Current observed mode"));
            let label = observed
                .as_deref()
                .and_then(|mode| ACTIVITY_MODES.iter().find(|(value, _, _)| *value == mode))
                .map_or(
                    translations::text(self.locale, "Not reported"),
                    |(_, label, _)| translations::text(self.locale, label),
                );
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
            ui.small(translations::text(self.locale, "Refresh to read the current mode. Choosing a mode below does not change the Hub until you confirm."));
        }
        if snapshot.is_some_and(|snapshot| snapshot["degraded"] == true) {
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The Hub reports invalid mode state. Review the result before choosing a recovery mode."));
        }
        if observed.as_deref() == Some("preprocessing") {
            ui.small(
                match snapshot.and_then(|value| value["preprocessing_ready"].as_bool()) {
                    Some(true) => translations::text(self.locale, "Preprocessing is ready."),
                    Some(false) => {
                        translations::text(self.locale, "Preprocessing is not ready yet.")
                    }
                    None => translations::text(
                        self.locale,
                        "Preprocessing readiness has not been reported.",
                    ),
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
                ui.selectable_value(
                    &mut selected,
                    (*value).to_owned(),
                    translations::text(self.locale, label),
                );
            }
        });
        ctx.data_mut(|data| data.insert_temp(selection_id, selected.clone()));
        if let Some((_, _, description)) = ACTIVITY_MODES
            .iter()
            .find(|(value, _, _)| *value == selected)
        {
            ui.label(translations::text(self.locale, description));
        }
        ui.add_space(8.0);
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    ACTIVITY_MODES
                        .iter()
                        .any(|(value, _, _)| *value == selected),
                    egui::Button::new(translations::text(self.locale, "Apply activity mode")),
                )
                .clicked()
            {
                self.confirm(
                    &format!(
                        "{} {}",
                        translations::text(self.locale, "Set Hub activity mode to"),
                        ACTIVITY_MODES
                            .iter()
                            .find(|(value, _, _)| *value == selected)
                            .map_or(selected.as_str(), |(_, label, _)| translations::text(
                                self.locale,
                                label
                            ))
                    ),
                    request("mode", json!({"mode": selected, "confirmed": true})),
                );
            }
            if ui
                .button(translations::text(self.locale, "Refresh current mode"))
                .clicked()
            {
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
                translations::text(self.locale, "1. Prepare instructions"),
                translations::text(
                    self.locale,
                    "Create a candidate before applying any changes.",
                ),
            );
            ui.small(translations::text(self.locale, "Stage generates a local candidate and semantic review without replacing source files. Inspect the exact manifest before apply or restore; the reviewed digest must match."));
            ui.horizontal(|ui| {
                let label = ui.label(translations::text(self.locale, "Model override (optional)"));
                ui.text_edit_singleline(&mut self.compression_model)
                    .labelled_by(label.id);
            });
            ui.horizontal(|ui| {
                let label = ui.label(translations::text(
                    self.locale,
                    "Staging directory override (optional)",
                ));
                if ui
                    .text_edit_singleline(&mut self.compression_staging_dir)
                    .labelled_by(label.id)
                    .changed()
                {
                    self.revision.clear();
                    self.clear_response();
                }
                if ui
                    .button(translations::text(self.locale, "Choose folder…"))
                    .clicked()
                {
                    if let Some(path) = rfd::FileDialog::new().pick_folder() {
                        self.compression_staging_dir = path.to_string_lossy().into_owned();
                        self.revision.clear();
                        self.clear_response();
                    }
                }
            });
            ui.checkbox(
                &mut self.compression_all_agents,
                translations::text(
                    self.locale,
                    "Scan configured agent directories across detected user homes",
                ),
            );
            if self.compression_all_agents {
                ui.small(translations::text(self.locale, "Uses .gemini, .codex, .claude, .agents, .cursor and .copilot directories; repository selection is not used."));
            }
            let stage_enabled = self.compression_all_agents || !self.repo.trim().is_empty();
            if ui
                .add_enabled(
                    stage_enabled,
                    egui::Button::new(translations::text(
                        self.locale,
                        "Stage compressed instructions",
                    )),
                )
                .clicked()
            {
                let label = if self.compression_all_agents {
                    translations::text(
                        self.locale,
                        "Stage compressed instructions across detected user homes",
                    )
                } else {
                    translations::text(self.locale, "Stage compressed instructions")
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
                translations::text(self.locale, "2. Review the candidate"),
                translations::text(
                    self.locale,
                    "Select the generated manifest and inspect its exact contents.",
                ),
            );
            if ui
                .button(translations::text(self.locale, "Choose staged manifest…"))
                .clicked()
            {
                if let Some(path) = rfd::FileDialog::new()
                    .add_filter(
                        translations::text(self.locale, "Instruction manifest"),
                        &["json"],
                    )
                    .set_file_name("manifest.json")
                    .pick_file()
                {
                    if path.file_name().and_then(|name| name.to_str()) == Some("manifest.json") {
                        self.entity = path.to_string_lossy().into_owned();
                        self.revision.clear();
                        self.clear_response();
                    } else {
                        self.status = translations::text(
                            self.locale,
                            "Select manifest.json from an instruction staging folder.",
                        )
                        .into();
                    }
                }
            }
            ui.label(if self.entity.is_empty() {
                translations::text(self.locale, "No staged manifest selected.")
            } else {
                &self.entity
            });
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Review staged bytes")),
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
                translations::text(self.locale, "3. Apply or restore"),
                translations::text(
                    self.locale,
                    "Use the reviewed candidate, or restore its original files.",
                ),
            );
            ui.horizontal_wrapped(|ui| {
                for (title, action, allowed) in [
                    (translations::text(self.locale, "Apply reviewed instructions"), "apply", staged),
                    (translations::text(self.locale, "Restore original instructions"), "restore", applied),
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
                theme::section(ui, translations::text(self.locale, "Hub configuration"));
                if self.settings_draft.render(ui, self.locale) {
                    let patch = self.settings_draft.patch();
                    if !patch.is_empty() {
                        self.confirm(
                            translations::text(self.locale, "Save settings"),
                            request(
                                "settings_batch",
                                json!({"settings": patch, "expected_revision": self.settings_draft.revision(), "confirmed": true}),
                            ),
                        );
                    }
                }
            });
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Appearance"),
                    translations::text(
                        self.locale,
                        "Your theme preference is saved on this device.",
                    ),
                );
                let previous = self.appearance;
                ui.label(translations::text(self.locale, "Theme"));
                ui.horizontal_wrapped(|ui| {
                    for appearance in [
                        crate::settings::Appearance::System,
                        crate::settings::Appearance::Light,
                        crate::settings::Appearance::Dark,
                    ] {
                        if ui
                            .add(
                                egui::Button::new(translations::text(
                                    self.locale,
                                    appearance.label(),
                                ))
                                .selected(self.appearance == appearance)
                                .min_size(egui::vec2(86.0, 28.0)),
                            )
                            .clicked()
                        {
                            self.appearance = appearance;
                        }
                    }
                });
                if self.appearance != previous {
                    ctx.set_theme(self.appearance.preference());
                }
                ui.add_space(6.0);
                ui.label(translations::text(self.locale, "Language"));
                ui.horizontal_wrapped(|ui| {
                    for (locale, label) in [
                        (settings::Locale::English, "English"),
                        (settings::Locale::Czech, "Čeština"),
                    ] {
                        ui.selectable_value(&mut self.locale, locale, label);
                    }
                });
                ui.add_space(6.0);
                let mut start_at_login = self.pending_start_at_login.unwrap_or(self.start_at_login);
                let response = ui.add_enabled(
                    self.pending_start_at_login.is_none() && self.pending.is_none(),
                    egui::Checkbox::new(
                        &mut start_at_login,
                        translations::text(self.locale, "Start Local AI Hub at login"),
                    ),
                );
                response.on_hover_text(translations::text(
                    self.locale,
                    "Register or remove this desktop app from the current user's startup items.",
                ));
                if start_at_login != self.start_at_login && self.pending_start_at_login.is_none() {
                    match std::env::current_exe() {
                        Ok(executable) => {
                            self.pending_start_at_login = Some(start_at_login);
                            self.submit(
                                ctx,
                                "Startup preference".into(),
                                request(
                                    "desktop_autostart",
                                    json!({
                                        "enabled":start_at_login,
                                        "executable":executable.to_string_lossy()
                                    }),
                                ),
                            );
                        }
                        Err(error) => {
                            self.status = format!("Could not locate desktop executable: {error}")
                        }
                    }
                }
            });
            let telemetry = theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, translations::text(self.locale, "Telemetry"), translations::text(self.locale, "Choose how much detail is recorded for requests and runtime activity."));
                ui.small(translations::text(self.locale, "Detailed telemetry may retain sensitive request content."));
                let current_mode = self
                    .settings_draft
                    .effective_telemetry_mode()
                    .map(str::to_owned);
                let can_edit_telemetry = !self.settings_draft.revision().is_empty();
                if !can_edit_telemetry {
                    let reason = translations::text(
                        self.locale,
                        "Refresh settings to load a current revision before changing telemetry.",
                    );
                    ui.small(reason).widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), reason)
                    });
                }
                ui.horizontal_wrapped(|ui| {
                    for (title, mode) in [
                        ("Telemetry off", "off"),
                        ("Minimal telemetry", "minimal"),
                        ("Detailed telemetry", "full"),
                    ] {
                        let button = egui::Button::new(translations::text(self.locale, title))
                            .selected(current_mode.as_deref() == Some(mode));
                        if ui
                            .add_enabled(can_edit_telemetry, button)
                            .clicked()
                        {
                            let title = translations::text(self.locale, title);
                            let review = if mode == "full" {
                                format!("{} ({})", title, translations::text(self.locale, "may retain sensitive request content"))
                            } else {
                                title.to_owned()
                            };
                            self.confirm(&review, request("telemetry", json!({"mode": mode, "expected_revision": self.settings_draft.revision(), "confirmed": true})));
                        }
                    }
                });
            });
            // The configuration form above the target grows when settings arrive.
            if !self.current_read_is_pending()
                && self.shell.telemetry_focus_view.take() == Some(self.view_id)
            {
                telemetry.response.scroll_to_me(Some(egui::Align::Center));
            }
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, translations::text(self.locale, "Restore defaults"), translations::text(self.locale, "Remove configuration overrides and return to the Hub's default settings."));
                if ui.add_enabled(!self.settings_draft.revision().is_empty(), egui::Button::new(translations::text(self.locale, "Reset configuration overrides"))).clicked() {
                    self.confirm(translations::text(self.locale, "Reset configuration overrides"), request("config_reset", json!({"expected_revision": self.settings_draft.revision(), "confirmed": true})));
                }
            });
        } else {
            ui.small(translations::text(
                self.locale,
                "Change activity mode from the top toolbar.",
            ));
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
        let check_error = snapshot
            .and_then(|value| value.pointer("/check/error"))
            .and_then(Value::as_str)
            .map(|error| {
                error
                    .chars()
                    .filter(|c| !c.is_control())
                    .take(600)
                    .collect::<String>()
            });
        let busy = snapshot.is_some_and(|value| value["busy"] == true);
        let candidate = snapshot
            .and_then(|value| update_candidate("Updates", value))
            .map(|(version, revision)| (version.to_owned(), revision.to_owned()));

        if let Some(report) = snapshot.and_then(|value| value.get("report")) {
            let outcome = match (report["status"].as_str(), report["success"].as_bool()) {
                (Some("installed"), Some(true)) => Some("Last installation completed"),
                (Some("failed"), _) if report["outcome_unknown"] == true => {
                    Some("Last installation could not be verified")
                }
                (Some("failed"), _) => Some("Last installation failed"),
                _ => None,
            };
            if let Some(outcome) = outcome {
                let heading = translations::text(self.locale, outcome);
                if report["success"] == true {
                    ui.strong(heading);
                } else {
                    ui.colored_label(ui.visuals().warn_fg_color, heading);
                }
                for (field, label, limit) in [
                    ("target_version", "Version", 50),
                    ("error", "Update details", 600),
                    ("attempt_directory", "Update attempt directory", 600),
                    ("recovery_directory", "Recovery directory", 600),
                ] {
                    if let Some(value) = report[field]
                        .as_str()
                        .filter(|value| !value.trim().is_empty())
                    {
                        let value: String = value
                            .chars()
                            .filter(|c| !c.is_control())
                            .take(limit)
                            .collect();
                        ui.add(
                            egui::Label::new(format!(
                                "{} · {value}",
                                translations::text(self.locale, label)
                            ))
                            .wrap()
                            .selectable(true),
                        );
                    }
                }
                ui.add_space(6.0);
                ui.separator();
                ui.add_space(6.0);
            }
        }

        if snapshot.is_none() && self.current_read_is_pending() {
            ui.spinner();
            ui.label(translations::text(self.locale, "Loading update status…"));
            return;
        }

        ui.vertical(|ui| {
            if busy {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Update in progress"),
                    translations::text(self.locale, "Use Refresh to check the latest progress."),
                );
            } else if let Some((version, revision)) = candidate.as_ref() {
                theme::section_heading(
                    ui,
                    &format!("{} {version} {}", translations::text(self.locale, "Version"), translations::text(self.locale, "is available")),
                    translations::text(self.locale, "Installing this release restarts the Hub."),
                );
                if theme::primary_button(ui, translations::text(self.locale, "Review installation")).clicked() {
                    self.confirm(
                        &format!("{} {version} {}", translations::text(self.locale, "Install"), translations::text(self.locale, "and restart the Hub")),
                        update_install_request(version, revision),
                    );
                }
            } else if git_checkout {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Git checkout"),
                    translations::text(self.locale, "Compares this checkout with its last fetched upstream. Use Git to apply repository updates."),
                );
                match status.as_deref() {
                    Some("checking") => ui.label(translations::text(self.locale, "Checking Git status…")),
                    Some("check_failed") => ui.label(translations::text(self.locale, "Git status could not be read.")),
                    Some("checkout") => match (checkout_reference.as_deref(), checkout_counts) {
                        (Some(upstream), Some((ahead, behind))) => {
                            ui.label(format!("{upstream} · {ahead} {} · {behind} {}", translations::text(self.locale, "ahead"), translations::text(self.locale, "behind")))
                        }
                        (None, _) => ui.label(translations::text(self.locale, "This checkout has no tracked upstream.")),
                        _ => ui.label(translations::text(self.locale, "Git has no comparison for this checkout.")),
                    },
                    _ => ui.label(translations::text(self.locale, "Check the current Git status.")),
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
                theme::section_heading(ui, translations::text(self.locale, title), translations::text(self.locale, detail));
                if status.as_deref() == Some("check_failed") {
                    if let Some(error) = check_error {
                        ui.add(egui::Label::new(error).wrap().selectable(true));
                    }
                }
            }
            if ui
                .add_enabled(
                    (eligible != Some(false) || git_checkout)
                        && !busy
                        && status.as_deref() != Some("checking"),
                    egui::Button::new(if git_checkout {
                        translations::text(self.locale, "Check Git status")
                    } else {
                        translations::text(self.locale, "Check for updates")
                    }),
                )
                .clicked()
            {
                self.confirm(translations::text(self.locale, "Updates"), update_check_request());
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

    #[test]
    fn language_selector_switches_the_settings_ui_to_czech() {
        let mut app = Desktop::new();
        let (page, view) = view_destination("Settings").unwrap();
        app.navigate(page, view);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(800.0, 500.0),
        ));
        let draw = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect,
                    events,
                    ..Default::default()
                },
                |ui| app.settings(ui, &ctx),
            )
        };
        let _ = draw(&mut app, vec![]);
        let output = draw(&mut app, vec![]);
        let language = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some("Čeština"))
                    .then_some(node.bounds())
                    .flatten()
            })
            .expect("Czech language choice is accessible");
        let pos = egui::pos2(
            ((language.x0 + language.x1) * 0.5) as f32,
            ((language.y0 + language.y1) * 0.5) as f32,
        );
        for pressed in [true, false] {
            let _ = draw(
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
        assert_eq!(app.locale, settings::Locale::Czech);
        let output = draw(&mut app, vec![]);
        assert!(output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .any(|(_, node)| node.label().or_else(|| node.value()) == Some("Jazyk")));
    }

    #[test]
    fn unavailable_client_operation_reason_is_accessible_in_both_locales() {
        for (locale, status_label, button_label, reason_label, status_description) in [
            (
                settings::Locale::English,
                "Client status",
                "Detect clients",
                "Not in the loaded Hub catalog",
                "Detect clients and review their reported capabilities.",
            ),
            (
                settings::Locale::Czech,
                "Stav klienta",
                "Vyhledat klienty",
                "Není v načteném katalogu Hubu",
                "Vyhledejte klienty a prohlédněte jejich hlášené schopnosti.",
            ),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            app.repo = "selected-project".into();
            app.client_name = "codex".into();
            app.operator_catalog = vec![json!({
                "name": "Client status",
                "fields": [{"choices": ["codex"]}]
            })];
            let ctx = egui::Context::default();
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
                |ui| app.client_integrations(ui, &ctx),
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            for (label, disabled) in [(status_label, false), (button_label, true)] {
                assert!(nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(label)
                        && node.is_disabled() == disabled
                }));
            }
            let labels: Vec<_> = nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(
                labels.contains(&reason_label),
                "missing accessible reason {reason_label:?}; labels: {labels:?}"
            );
            assert!(labels.contains(&status_description));
            assert_eq!(app.client_name, "codex");
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn client_operation_labels_are_localized_without_changing_operation_names() {
        let expected = [
            ("Client status", "Stav klienta"),
            ("Detect client", "Vyhledat klienty"),
            ("Preview client instructions", "Náhled instalace pokynů"),
            ("Inject client instructions", "Nainstalovat pokyny klienta"),
            ("Preview instruction removal", "Náhled odebrání pokynů"),
            ("Remove client instructions", "Odebrat pokyny klienta"),
            ("Preview client config", "Náhled konfigurace klienta"),
            ("Apply VS Code config", "Použít konfiguraci VS Code"),
        ];

        assert_eq!(CLIENT_OPERATIONS.len(), expected.len());
        for ((label, operation), (expected_operation, translated)) in
            CLIENT_OPERATIONS.iter().zip(expected)
        {
            assert_eq!(*operation, expected_operation);
            assert_eq!(translations::text(settings::Locale::English, label), *label);
            assert_eq!(
                translations::text(settings::Locale::Czech, label),
                translated
            );
        }
        assert_eq!(
            translations::text(
                settings::Locale::English,
                "This action is not available in the loaded operator catalog."
            ),
            "This action is not available in the loaded operator catalog."
        );
        assert_eq!(
            translations::text(
                settings::Locale::Czech,
                "This action is not available in the loaded operator catalog."
            ),
            "Tato akce není dostupná v načteném katalogu operací."
        );
        assert_eq!(
            translations::text(settings::Locale::English, "Not in the loaded Hub catalog"),
            "Not in the loaded Hub catalog"
        );
        assert_eq!(
            translations::text(settings::Locale::Czech, "Not in the loaded Hub catalog"),
            "Není v načteném katalogu Hubu"
        );
    }
}

#[cfg(test)]
mod telemetry_tests {
    use super::*;
    use egui::accesskit::Toggled;

    #[test]
    fn telemetry_action_buttons_expose_the_effective_choice_to_accessibility() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Settings").unwrap();
        app.navigate(page, view);
        let draft = settings::Draft::from_response(&json!({
            "success":true,
            "config":{"hardware":{"profile":"balanced"}},
            "settings_provenance":{"revision":"a".repeat(64),"entries":[
                {"key":"telemetry.mode","default":"minimal","effective":"minimal","source":"user config"}
            ]}
        }));
        assert_eq!(draft.effective_telemetry_mode(), Some("minimal"));

        for (locale, labels, reason) in [
            (
                settings::Locale::English,
                ["Telemetry off", "Minimal telemetry", "Detailed telemetry"],
                "Refresh settings to load a current revision before changing telemetry.",
            ),
            (
                settings::Locale::Czech,
                [
                    "Telemetrie vypnutá",
                    "Minimální telemetrie",
                    "Podrobná telemetrie",
                ],
                "Před změnou telemetrie obnovte nastavení a načtěte jeho aktuální revizi.",
            ),
        ] {
            app.locale = locale;
            app.settings_draft = draft.clone();
            for enabled in [true, false] {
                if !enabled {
                    app.settings_draft.invalidate();
                }
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 2000.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.settings(ui, &ctx),
                );
                let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                assert_eq!(
                    nodes
                        .iter()
                        .any(|(_, node)| node.label() == Some(reason)
                            || node.value() == Some(reason)),
                    !enabled,
                );
                for (label, selected) in
                    labels
                        .into_iter()
                        .zip([Toggled::False, Toggled::True, Toggled::False])
                {
                    let node = nodes
                        .iter()
                        .find_map(|(_, node)| {
                            (node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(label))
                            .then_some(node)
                        })
                        .unwrap_or_else(|| panic!("Missing telemetry action: {label}"));
                    assert_eq!(node.toggled(), Some(selected), "{label}");
                    assert_eq!(node.is_disabled(), !enabled, "{label}");
                }
            }
        }
    }
}
