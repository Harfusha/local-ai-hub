use super::super::*;

#[path = "i18n/settings.rs"]
mod translations;

fn update_outcome(report: &Value) -> Option<(&'static str, bool)> {
    match (report["status"].as_str(), report["success"].as_bool()) {
        (Some("installed"), Some(true)) => {
            let pending = report.pointer("/desktop/success") == Some(&Value::Bool(false))
                || report
                    .pointer("/provider_generation/status")
                    .and_then(Value::as_str)
                    .is_some_and(|status| status != "published");
            if pending {
                Some(("Hub updated with incomplete components", true))
            } else {
                Some(("Last installation completed", false))
            }
        }
        (Some("failed"), _) if report["outcome_unknown"] == true => {
            Some(("Last installation could not be verified", true))
        }
        (Some("failed"), _) => Some(("Last installation failed", true)),
        _ => None,
    }
}

fn update_details(report: &Value) -> impl Iterator<Item = (&'static str, String)> + '_ {
    [
        ("/target_version", "Version", 50),
        ("/error", "Update details", 600),
        ("/message", "Update details", 600),
        ("/restore_error", "Restore error", 600),
        ("/desktop/error", "Desktop update error", 600),
        ("/provider_generation/error", "Provider update error", 600),
        ("/attempt_directory", "Update attempt directory", 600),
        ("/recovery_directory", "Recovery directory", 600),
    ]
    .into_iter()
    .filter_map(move |(path, label, limit)| {
        let raw = report.pointer(path)?.as_str()?;
        let value: String = raw
            .chars()
            .filter(|c| !c.is_control())
            .take(limit)
            .collect();
        (!value.trim().is_empty()).then_some((label, value))
    })
}

const ACTIVITY_MODES: &[(&str, &str, &str)] = &[
    (
        "active",
        "Active",
        "Keeps background work and model requests available for regular agent work.",
    ),
    (
        "gaming",
        "Gaming",
        "Pauses background work and requests model unloading to free resources.",
    ),
    (
        "maintenance",
        "Maintenance",
        "Allows maintenance while normal agent execution is paused.",
    ),
    (
        "preprocessing",
        "Preprocessing",
        "Prepares repository indexes before returning to regular work.",
    ),
];

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum SettingsTab {
    #[default]
    Desktop,
    Telemetry,
    HubSettings,
}

impl SettingsTab {
    fn key(self) -> &'static str {
        match self {
            Self::Desktop => "desktop",
            Self::Telemetry => "telemetry",
            Self::HubSettings => "hub_settings",
        }
    }

    fn from_key(key: &str) -> Option<Self> {
        match key {
            "desktop" => Some(Self::Desktop),
            "telemetry" => Some(Self::Telemetry),
            "hub_settings" => Some(Self::HubSettings),
            _ => None,
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Desktop => "Desktop",
            Self::Telemetry => "Telemetry",
            Self::HubSettings => "Hub settings",
        }
    }
}

fn settings_tab_selection_id(scope_id: u64, view_id: u64) -> egui::Id {
    egui::Id::unique(("settings_tab_selection", scope_id, view_id))
}

fn settings_tab_user_selected_id(scope_id: u64, view_id: u64) -> egui::Id {
    egui::Id::unique(("settings_tab_user_selected", scope_id, view_id))
}

fn settings_preference_row(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    label: &'static str,
    add_control: impl FnOnce(&mut egui::Ui),
) {
    let row_height = if label == "Theme" { 82.0 } else { 36.0 };
    let label = translations::text(locale, label);
    if ui.available_width() >= 420.0 {
        ui.horizontal(|ui| {
            let width = (ui.available_width() - ui.spacing().item_spacing.x).max(0.0);
            let label_width = width * 0.32;
            ui.allocate_ui_with_layout(
                egui::vec2(label_width, row_height),
                egui::Layout::left_to_right(egui::Align::Center),
                |ui| {
                    ui.set_width(label_width);
                    ui.add(egui::Label::new(label).wrap()).widget_info(|| {
                        egui::WidgetInfo::labeled(egui::Role::Label, ui.is_enabled(), label)
                    });
                },
            );
            ui.allocate_ui_with_layout(
                egui::vec2(width * 0.68, row_height),
                egui::Layout::left_to_right(egui::Align::Center),
                add_control,
            );
        });
    } else {
        ui.vertical(|ui| {
            ui.label(label);
            ui.horizontal_wrapped(add_control);
        });
    }
}

fn appearance_choice(
    ui: &mut egui::Ui,
    appearance: settings::Appearance,
    selected: bool,
    label: &str,
    width: f32,
) -> egui::Response {
    // Keep a native focusable button. The preview and caption share the same hit area.
    let response = ui.add_sized(
        egui::vec2(width, 82.0),
        egui::Button::new(egui::RichText::new(label).color(egui::Color32::TRANSPARENT))
            .selected(selected),
    );
    response.widget_info(|| {
        egui::WidgetInfo::selected(egui::Role::Button, ui.is_enabled(), selected, label)
    });
    let screen = egui::Rect::from_center_size(
        response.rect.center_top() + egui::vec2(0.0, 30.0),
        egui::vec2(response.rect.width() - 18.0, 42.0),
    );
    let draw = |clip: egui::Rect, dark: bool| {
        let painter = ui.painter().with_clip_rect(clip);
        let (canvas, side, ink, accent) = if dark {
            (0x0d1522, 0x233145, 0x9caec6, 0x50d7c7)
        } else {
            (0xf9fbff, 0xd5e1ed, 0x586579, 0x007e73)
        };
        let rgb = |n: u32| egui::Color32::from_rgb((n >> 16) as u8, (n >> 8) as u8, n as u8);
        painter.rect_filled(screen, 4.0, rgb(canvas));
        let block = |x: f32, y: f32, w: f32, h: f32, color| {
            let origin = screen.min + egui::vec2(screen.width() * x, y);
            let size = egui::vec2(screen.width() * w, h);
            painter.rect_filled(egui::Rect::from_min_size(origin, size), 1.5, rgb(color));
        };
        block(0.04, 3.0, 0.21, 36.0, side);
        block(0.07, 8.0, 0.15, 4.0, accent);
        block(0.32, 8.0, 0.42, 4.0, ink);
        block(0.32, 18.0, 0.59, 3.0, side);
        block(0.32, 25.0, 0.59, 3.0, side);
        block(0.32, 32.0, 0.31, 3.0, accent);
    };
    match appearance {
        settings::Appearance::System => {
            draw(egui::Rect::from_min_max(screen.min, screen.center_bottom()), false);
            draw(egui::Rect::from_min_max(screen.center_top(), screen.max), true);
        }
        settings::Appearance::Light => draw(screen, false),
        settings::Appearance::Dark => draw(screen, true),
    }
    ui.painter().text(
        response.rect.center_bottom() - egui::vec2(0.0, 15.0),
        egui::Align2::CENTER_CENTER,
        label,
        egui::TextStyle::Button.resolve(ui.style()),
        ui.visuals().text_color(),
    );
    response
}

// Keep the two localized timing notices next to the controls they describe.
fn desktop_effects(locale: settings::Locale) -> (&'static str, Option<&'static str>) {
    let notice = translations::text(
        locale,
        "Theme and language take effect immediately and persist when you exit the desktop. Start at login changes after the operating system confirms the change.",
    );
    match notice.find(". ") {
        Some(end) => (&notice[..=end], Some(&notice[end + 2..])),
        None => (notice, None),
    }
}

fn observed_activity_mode(snapshot: Option<&Value>) -> Option<&str> {
    let snapshot =
        snapshot.filter(|snapshot| snapshot["success"] == true && snapshot["degraded"] != true)?;
    let mode = snapshot["mode"].as_str()?;
    ACTIVITY_MODES
        .iter()
        .any(|(value, _, _)| *value == mode)
        .then_some(mode)
}

fn client_display_name(client: &str) -> &str {
    match client {
        "antigravity" | "gemini-antigravity" | "gemini_antigravity" => "Antigravity",
        "claude" => "Claude",
        "codex" => "Codex",
        "copilot" | "vscode" => "VS Code",
        "cursor" => "Cursor",
        "gemini" | "gemini_cli" => "Gemini CLI",
        "multigravity" => "Multigravity",
        "opencode" => "OpenCode",
        "windsurf" => "Windsurf",
        other => other,
    }
}

fn catalog_clients(catalog: &[Value]) -> Vec<&str> {
    let mut clients = Vec::new();
    if let Some(choices) = catalog.iter()
        .find(|operation| operation["name"] == "Client status")
        .and_then(|operation| operation["fields"].as_array())
        .and_then(|fields| fields.first())
        .and_then(|field| field["choices"].as_array())
    {
        for client in choices.iter().filter_map(Value::as_str) {
            if !client.trim().is_empty() && !clients.contains(&client) {
                clients.push(client);
            }
        }
    }
    clients
}

fn client_choice_label(client: &str, clients: &[&str]) -> String {
    let name = client_display_name(client);
    if clients.iter().any(|&other| other != client && client_display_name(other) == name) {
        format!("{name} ({client})")
    } else {
        name.to_owned()
    }
}

fn client_has_vscode_configuration(client: &str) -> bool {
    matches!(client, "vscode" | "copilot")
}

impl Desktop {
    fn agent_setup(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        theme::section_heading(ui, translations::text(self.locale, "Generate agent files"),
            translations::text(self.locale, "Generate current agent integration files. Deployment is an explicit, confirmed choice."));
        if self.operator_catalog.is_empty() {
            if theme::primary_button(ui, translations::text(self.locale, "Load agent setup actions"))
                .clicked()
            {
                self.refresh(ctx);
            }
            return;
        }
        let accent = if self.install_agent_artifacts { ui.visuals().warn_fg_color } else { theme::muted(ui) };
        let panel = egui::Frame::new().corner_radius(8).inner_margin(10)
            .stroke(egui::Stroke::new(1.0, accent.gamma_multiply(0.55)));
        panel.show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.checkbox(
                &mut self.install_agent_artifacts,
                translations::text(self.locale, "Deploy generated files to configured agents"),
            );
        });
        let registered = self
            .operator_catalog
            .iter()
            .any(|operation| operation["name"] == AGENT_OPERATIONS[1].1);
        if !registered {
            ui.colored_label(ui.visuals().warn_fg_color,
                translations::text(self.locale, "Not in the loaded Hub catalog"));
        }
        if ui.add_enabled_ui(registered, |ui| theme::primary_button(ui,
            translations::text(self.locale, "Generate agent files"))).inner.clicked()
        {
            self.run_operator_operation(
                ctx,
                AGENT_OPERATIONS[1].1,
                json!({"install":self.install_agent_artifacts}),
            );
            return;
        }

        // Catalog choices are navigation targets, never proof of installed integrations.
        let clients = catalog_clients(&self.operator_catalog);
        if clients.is_empty() {
            return;
        }
        let mut target = None;
        ui.add_space(8.0);
        ui.separator();
        let route = "Client integrations";
        theme::section_heading(ui, crate::navigation::localized_view_label(self.locale, route),
            localized_view_description(self.locale, route));
        ui.add_enabled_ui(self.can_navigate(), |ui| {
            ui.horizontal_wrapped(|ui| {
                for &client in &clients {
                    let label = client_choice_label(client, &clients);
                    if theme::quiet_button(ui, &label).on_hover_text(client).clicked() {
                        target = Some(client.to_owned());
                    }
                }
            });
        });
        if let (Some(client), Some((page, view))) = (target, view_destination(route)) {
            self.open_destination(ctx, page, view);
            if self.current() == route {
                self.client_name = client;
                self.clear_client_status_selection();
            }
        }
    }

    fn client_integrations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.operator_catalog.is_empty() {
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.label(localized_view_description(self.locale, "Client integrations"));
                if theme::primary_button(ui, translations::text(self.locale, "Load client integration actions")).clicked() {
                    self.refresh(ctx);
                }
            });
            return;
        }

        let clients = catalog_clients(&self.operator_catalog);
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

        let mut selection_changed = false;
        let client_status_running = self.operations.iter().any(|operation| {
            operation.label == "Client status" && operation.scope_id == self.scope_id
                && self.operation_views.get(&operation.request_id) == Some(&self.view_id)
        });
        let inline = ui.available_width() >= 560.0 && clients.len() <= 12
            && (self.client_name.is_empty() || clients.contains(&self.client_name.as_str()));
        let selector = ui.add_enabled_ui(!client_status_running, |ui| {
            let label = ui.strong(translations::text(self.locale, "Agent client"));
            ui.horizontal_wrapped(|ui| {
                if inline {
                    // The inline buttons carry their own accessible names. A shared
                    // labelled_by relation would replace each name with "Agent client".
                    let mut selected = theme::tab(ui, translations::text(self.locale, "Auto-detect"),
                        self.client_name.is_empty());
                    if selected.clicked() {
                        self.client_name.clear();
                        selection_changed = true;
                    }
                    for &client in &clients {
                        let title = client_choice_label(client, &clients);
                        let response = theme::tab(ui, &title, self.client_name == client)
                            .on_hover_text(client);
                        if response.clicked() {
                            self.client_name = client.to_owned();
                            selection_changed = true;
                            selected = response;
                        }
                    }
                    return selected;
                }
                egui::ComboBox::from_id_salt("client_integration_target")
                    .selected_text(if self.client_name.is_empty() {
                        translations::text(self.locale, "Auto-detect")
                    } else {
                        client_display_name(&self.client_name)
                    })
                    .show_ui(ui, |ui| {
                        let auto = ui.selectable_value(
                            &mut self.client_name,
                            String::new(),
                            translations::text(self.locale, "Auto-detect"),
                        );
                        if auto.clicked() {
                            selection_changed = true;
                            ui.close();
                        }
                        for client in &clients {
                            let option = ui.selectable_value(
                                &mut self.client_name,
                                (*client).to_owned(),
                                client_choice_label(client, &clients),
                            );
                            if option.clicked() {
                                selection_changed = true;
                                ui.close();
                            }
                        }
                    })
                    .response
                    .labelled_by(label.id)
            })
        });
        if selection_changed {
            self.clear_client_status_selection();
            selector.inner.inner.request_focus();
        }
        let root_ready = !self.repo.trim().is_empty();
        if !root_ready {
            ui.label(translations::text(
                self.locale,
                "Select a repository root in the toolbar first.",
            ));
        }

        let vscode_configuration_selected = client_has_vscode_configuration(&self.client_name);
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
                "Preview configuration for the selected client.",
                &CLIENT_OPERATIONS[6..],
            ),
        ] {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                let icon = match title { "Instructions" => 3, "Configuration" => 6, _ => 5 };
                let accent = theme::series_color(ui, icon % 3);
                ui.horizontal(|ui| {
                    let (rect, _) = ui.allocate_exact_size(egui::vec2(20.0, 20.0), egui::Sense::hover());
                    theme::icon(ui.painter(), rect, icon, accent);
                    ui.label(theme::title(translations::text(self.locale, title), 18.0))
                        .on_hover_text(translations::text(self.locale, description));
                });
                if title == "Status and discovery" {
                    ui.small(translations::text(self.locale, description));
                }
                if title == "Configuration" && !vscode_configuration_selected {
                    ui.small(translations::text(
                        self.locale,
                        "To apply VS Code configuration, select VS Code above.",
                    ));
                }
                // Keep each preview next to its matching change, including in compact windows.
                let mut pair = |ui: &mut egui::Ui, actions: &[(&'static str, &'static str)]| {
                    ui.horizontal_wrapped(|ui| {
                        for &(label, name) in actions {
                            if name == "Apply VS Code config" && !vscode_configuration_selected {
                                continue;
                            }
                            self.client_operation_button(
                                ui, ctx, root_ready, translations::text(self.locale, label), name,
                            );
                        }
                    });
                };
                if title == "Instructions" && ui.available_width() >= 880.0 {
                    ui.columns(2, |cells| {
                        for (cell, actions) in cells.iter_mut().zip(operations.chunks(2)) {
                            pair(cell, actions);
                        }
                    });
                } else {
                    for actions in operations.chunks(2) {
                        pair(ui, actions);
                    }
                }
                if title == "Status and discovery" {
                    self.client_status_feedback(ui, client_status_running);
                }
            });
        }
    }

    fn client_status_feedback(&self, ui: &mut egui::Ui, client_status_running: bool) {
        let client_status_failure = self
            .response_error
            .as_ref()
            .filter(|failure| failure.has_label("Client status"));
        let client_status_result = self
            .snapshot
            .as_ref()
            .filter(|value| self.snapshot_view == "Client status" && value["success"] == true);
        if client_status_running || client_status_failure.is_some() || client_status_result.is_some() {
            ui.separator();
            ui.vertical(|ui| {
                ui.set_width(ui.available_width());
                if client_status_running {
                    ui.horizontal_wrapped(|ui| {
                        ui.spinner();
                        ui.label(translations::text(self.locale, "Client status check is running."));
                    });
                } else if let Some(failure) = client_status_failure {
                    ui.label(translations::text(self.locale, if failure.outcome_unknown() {
                        "Client status outcome needs checking."
                    } else {
                        "Client status check failed."
                    }));
                    ui.small(failure.detail());
                } else if let Some(result) = client_status_result {
                    theme::badge(ui, translations::text(self.locale, "Client status check completed."), theme::accent(ui));
                    ui.small(translations::text(self.locale, "Host session unverified."));
                    if let Some(summary) = Self::client_status_summary(self.locale, result) {
                        ui.label(summary);
                    } else {
                        ui.small(translations::text(
                            self.locale,
                            "Hub returned no concise client status fields.",
                        ));
                    }
                }
            });
        }
    }

    fn clear_client_status_selection(&mut self) {
        if self.snapshot_view == "Client status" {
            self.snapshot = None;
            self.snapshot_view.clear();
            self.rows.clear();
            self.visible.clear();
        }
        if self.response_error.as_ref().is_some_and(|failure| failure.has_label("Client status")) {
            self.response_error = None;
        }
    }

    fn client_status_summary(locale: settings::Locale, value: &Value) -> Option<String> {
        let value = value.get("result").unwrap_or(value);
        let report = value.get("report").unwrap_or(value);
        let value = if let Some(clients) = report.get("clients").and_then(Value::as_object) {
            let client_id = report.get("detected_client").and_then(Value::as_str)?;
            clients.get(client_id)?
        } else {
            report
        };
        let display_name = value["display_name"].as_str();
        let client_id = value["client_id"].as_str();
        let support = value["support_level"].as_str();
        let instructions = value["instructions_integrated"].as_bool();
        let identity = display_name.or(client_id)?;
        let mut summary = identity.to_owned();
        if let Some(support) = support {
            summary.push_str(" · ");
            summary.push_str(support);
        }
        if let Some(integrated) = instructions {
            summary.push_str(" · ");
            summary.push_str(translations::text(
                locale,
                if integrated {
                    "Repository Hub instructions found."
                } else {
                    "Repository Hub instructions not found."
                },
            ));
        }
        Some(summary)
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
        let mut button = egui::Button::new(label);
        if root_ready && registered {
            if name == "Remove client instructions" {
                button = button.stroke(egui::Stroke::new(1.0, ui.visuals().warn_fg_color));
            } else if name.starts_with("Preview ") || name == "Client status" {
                button = button.stroke(egui::Stroke::new(1.0, theme::accent(ui)));
            }
        }
        let response = ui.add_enabled(root_ready && registered, button);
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
        let previous_locale = self.locale;
        if matches!(self.current(), "Settings" | "Client integrations") {
            self.settings_content(ui, ctx);
        } else {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                self.settings_content(ui, ctx);
            });
        }
        if self.locale != previous_locale {
            let connection_checked =
                crate::translations::text(previous_locale, "Hub connection checked.");
            if self.status == connection_checked {
                self.status = crate::translations::text(self.locale, "Hub connection checked.")
                    .to_owned();
            }
        }
    }

    fn activity_mode_settings(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        theme::eyebrow(ui, translations::text(self.locale, "Applies to the whole Hub."));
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
        // Only a deliberate change can override a later observation. In particular,
        // a loading frame must not persist an empty selection as a proposal.
        let selection_id = egui::Id::unique(("activity_mode_choice", self.scope_id, self.view_id));
        let mut selected = ctx
            .data(|data| data.get_temp::<String>(selection_id))
            .or_else(|| observed.clone())
            .unwrap_or_default();
        ui.add_space(8.0);
        let columns = if ui.available_width() >= 640.0 { 4 }
            else if ui.available_width() >= 312.0 { 2 } else { 1 };
        for modes in ACTIVITY_MODES.chunks(columns) {
            ui.columns(columns, |cells| {
                for (cell, &(value, label, detail)) in cells.iter_mut().zip(modes) {
                    let button = egui::Button::new(translations::text(self.locale, label))
                        .selected(selected == value)
                        .min_size(egui::vec2(cell.available_width(), 42.0));
                    let response = cell.add(button).on_hover_text(translations::text(self.locale, detail));
                    if selected == value {
                        let rect = response.rect;
                        cell.painter().line_segment(
                            [rect.left_bottom() + egui::vec2(7.0, -2.0),
                             rect.right_bottom() - egui::vec2(7.0, 2.0)],
                            egui::Stroke::new(3.0, theme::accent(cell)),
                        );
                    }
                    if response.clicked() {
                        selected = value.to_owned();
                    }
                }
            });
        }
        ctx.data_mut(|data| {
            if selected.is_empty() || observed.as_deref() == Some(selected.as_str()) {
                data.remove::<String>(selection_id);
            } else {
                data.insert_temp(selection_id, selected.clone());
            }
        });
        if let Some((_, _, description)) = ACTIVITY_MODES
            .iter()
            .find(|(value, _, _)| *value == selected)
        {
            let description = translations::text(self.locale, description);
            if observed.as_deref() != Some(selected.as_str()) {
                ui.horizontal_wrapped(|ui| {
                    let color = theme::accent(ui);
                    theme::badge(
                        ui,
                        translations::text(self.locale, "Proposed change"),
                        color,
                    );
                    ui.label(description);
                });
            } else {
                ui.label(description);
            }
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
            let has_overrides = !self.compression_model.trim().is_empty()
                || !self.compression_staging_dir.trim().is_empty();
            egui::CollapsingHeader::new(translations::text(self.locale, "Advanced options"))
                .id_salt(("instruction_compression_advanced", self.scope_id))
                .default_open(has_overrides)
                .show(ui, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        let label =
                            ui.label(translations::text(self.locale, "Model override (optional)"));
                        ui.text_edit_singleline(&mut self.compression_model)
                            .labelled_by(label.id);
                    });
                    ui.horizontal_wrapped(|ui| {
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
            if !stage_enabled {
                ui.small(translations::text(self.locale, "Select a repository root in the toolbar first."));
            }
            if ui.add_enabled_ui(stage_enabled, |ui| {
                theme::primary_button(ui, translations::text(self.locale, "Stage compressed instructions"))
            }).inner.clicked()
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
            ui.add_space(8.0);
            ui.separator();
            theme::section_heading(ui, translations::text(self.locale, "2. Review the candidate"), "");
            ui.horizontal_wrapped(|ui| {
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
                if ui
                    .add_enabled(
                        !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                        egui::Button::new(translations::text(self.locale, "Review staged bytes")),
                    )
                    .clicked()
                {
                    self.refresh(ctx);
                }
            });
            if self.entity.is_empty() {
                ui.small(translations::text(self.locale, "No staged manifest selected."));
            } else {
                ui.add(egui::Label::new(egui::RichText::new(&self.entity).monospace()).wrap().selectable(true));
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
            ui.add_space(6.0);
            ui.separator();
            ui.add_enabled_ui((staged || applied) && !self.revision.is_empty(), |ui| {
                theme::section_heading(ui, translations::text(self.locale, "3. Apply or restore"), "");
            });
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
            let selection_id = settings_tab_selection_id(self.scope_id, self.view_id);
            let user_selected_id = settings_tab_user_selected_id(self.scope_id, self.view_id);
            let user_selected = ui
                .data(|data| data.get_temp::<bool>(user_selected_id))
                .unwrap_or(false);
            let mut selected = ui
                .data(|data| data.get_temp::<&'static str>(selection_id))
                .and_then(SettingsTab::from_key)
                .unwrap_or_default();
            if self.shell.telemetry_focus_view == Some(self.view_id) && !user_selected {
                selected = SettingsTab::Telemetry;
            }
            let mut manual_selection = None;
            ui.horizontal_wrapped(|ui| {
                for tab in [
                    SettingsTab::Desktop,
                    SettingsTab::Telemetry,
                    SettingsTab::HubSettings,
                ] {
                    if theme::tab(
                        ui,
                        translations::text(self.locale, tab.label()),
                        selected == tab,
                    )
                    .clicked()
                    {
                        selected = tab;
                        manual_selection = Some(tab);
                        ui.data_mut(|data| data.insert_temp(selection_id, tab.key()));
                        ui.data_mut(|data| data.insert_temp(user_selected_id, true));
                        if tab != SettingsTab::Telemetry
                            && self.shell.telemetry_focus_view == Some(self.view_id)
                        {
                            self.shell.telemetry_focus_view = None;
                        }
                    }
                }
            });
            if let Some(tab) = manual_selection {
                selected = tab;
            }
            ui.data_mut(|data| data.insert_temp(selection_id, selected.key()));

            if selected == SettingsTab::Desktop {
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    theme::section_heading(
                        ui,
                        translations::text(self.locale, "Appearance and language"),
                        desktop_effects(self.locale).0,
                    );
                    let previous = self.appearance;
                    settings_preference_row(ui, self.locale, "Theme", |ui| {
                        let width = ((ui.available_width() - 2.0 * ui.spacing().item_spacing.x) / 3.0)
                            .floor().clamp(78.0, 144.0);
                        for appearance in [
                            crate::settings::Appearance::System,
                            crate::settings::Appearance::Light,
                            crate::settings::Appearance::Dark,
                        ] {
                            let selected = self.appearance == appearance;
                            let label = translations::text(self.locale, appearance.label());
                            if appearance_choice(ui, appearance, selected, label, width).clicked() {
                                self.appearance = appearance;
                            }
                        }
                    });
                    if self.appearance != previous {
                        ctx.set_theme(self.appearance.preference());
                    }
                    ui.separator();
                    settings_preference_row(ui, self.locale, "Language", |ui| {
                        for (locale, label) in [
                            (settings::Locale::English, "English"),
                            (settings::Locale::Czech, "Čeština"),
                        ] {
                            ui.selectable_value(&mut self.locale, locale, label);
                        }
                    });
                });
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    if let Some(hint) = desktop_effects(self.locale).1 {
                        ui.add(egui::Label::new(egui::RichText::new(hint).small().color(theme::muted(ui))).wrap());
                    }
                    let mut start_at_login =
                        self.pending_start_at_login.unwrap_or(self.start_at_login);
                    settings_preference_row(ui, self.locale, "Startup", |ui| {
                        let response = ui.add_enabled(
                            self.pending_start_at_login.is_none() && self.pending.is_none(),
                            egui::Checkbox::new(
                                &mut start_at_login,
                                translations::text(self.locale, "Start at login"),
                            ),
                        );
                        response.on_hover_text(translations::text(
                            self.locale,
                            "Register or remove this desktop app from the current user's startup items.",
                        ));
                    });
                    if self.pending_start_at_login.is_some() {
                        ui.small(translations::text(
                            self.locale,
                            "Updating startup preference…",
                        ));
                        ui.small(translations::text(
                            self.locale,
                            "The startup choice updates after the desktop confirms it.",
                        ));
                    }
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
                                self.status = format!(
                                    "{}: {error}",
                                    translations::text(
                                        self.locale,
                                        "Could not locate desktop executable",
                                    )
                                )
                            }
                        }
                    }
                    ui.separator();
                    settings_preference_row(ui, self.locale, "Tray", |ui| {
                        let label = if self.tray.is_some() {
                            "Available. Close hides this window; Open in the tray returns here."
                        } else {
                            "Unavailable. Close keeps this window open; use Exit desktop to quit."
                        };
                        let color = theme::status_color(ui, self.tray.as_ref().map(|_| true));
                        let (dot, _) = ui.allocate_exact_size(egui::vec2(10.0, 10.0), egui::Sense::hover());
                        ui.painter().circle_filled(dot.center(), 4.0, color);
                        ui.add(egui::Label::new(egui::RichText::new(
                            translations::text(self.locale, label),
                        ).small()).wrap());
                    });
                    if !self.drafts.tray_unavailable_close_warning {
                        ui.separator();
                        ui.horizontal_wrapped(|ui| {
                            if ui
                                .button(translations::text(self.locale, "Exit desktop"))
                                .clicked()
                            {
                                self.request_workspace_transition(
                                    ctx,
                                    crate::drafts::Transition::Close,
                                );
                            }
                            ui.small(translations::text(
                                self.locale,
                                "The Hub service will keep running.",
                            ));
                        });
                    }
                });
            }
            if selected == SettingsTab::Telemetry {
                let telemetry = theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, translations::text(self.locale, "Telemetry level"), translations::text(self.locale, "Choose how much detail is recorded for requests and runtime activity."));
                ui.small(translations::text(self.locale, "The choice takes effect after you confirm it."));
                let current_mode = self
                    .settings_draft
                    .effective_telemetry_mode()
                    .map(str::to_owned);
                let current_level = match current_mode.as_deref() {
                    Some("off") => "Telemetry off",
                    Some("minimal") => "Minimal telemetry",
                    Some("full") => "Detailed telemetry",
                    _ => "Unknown; level not reported.",
                };
                ui.horizontal_wrapped(|ui| {
                    ui.label(translations::text(self.locale, "Current level"));
                    let color = match current_mode.as_deref() {
                        Some("off" | "minimal" | "full") => theme::accent(ui),
                        _ => theme::muted(ui),
                    };
                    theme::badge(ui, translations::text(self.locale, current_level), color);
                    if let Some(saved) = self.settings_draft.pending_telemetry_mode() {
                        ui.label(translations::text(self.locale, "After Hub restart"));
                        let label = match saved {
                            "full" => "Detailed telemetry",
                            "minimal" => "Minimal telemetry",
                            _ => "Telemetry off",
                        };
                        theme::badge(ui, translations::text(self.locale, label), ui.visuals().warn_fg_color);
                    }
                });
                ui.add_space(4.0);
                ui.separator();
                ui.add(egui::Label::new(egui::RichText::new(translations::text(
                    self.locale, "Detailed telemetry may retain sensitive request content.",
                )).small().color(ui.visuals().warn_fg_color)).wrap());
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
                            .min_size(egui::vec2(148.0, 38.0))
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
                            let review = format!("{} · {}", review, translations::text(self.locale, "Restart the Hub to fully apply the new level."));
                            self.confirm(&review, request("telemetry", json!({"mode": mode, "expected_revision": self.settings_draft.revision(), "confirmed": true})));
                        }
                    }
                });
                });
                if !self.current_read_is_pending()
                    && self.shell.telemetry_focus_view.take() == Some(self.view_id)
                {
                    telemetry.response.scroll_to_me(Some(egui::Align::Center));
                }
            }
            if selected == SettingsTab::HubSettings {
                theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section(ui, translations::text(self.locale, "Hub settings"));
                if let Some(notice) = self.snapshot.as_ref().and_then(settings::save_notice) {
                    ui.small(translations::text(self.locale, notice));
                }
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
                egui::CollapsingHeader::new(translations::text(self.locale, "Restore defaults"))
                    .id_salt("settings_restore_defaults")
                    .default_open(false)
                    .show(ui, |ui| {
                        ui.small(translations::text(self.locale, "Remove configuration overrides and return to the Hub's default settings."));
                        if ui.add_enabled(!self.settings_draft.revision().is_empty(), egui::Button::new(translations::text(self.locale, "Reset configuration overrides"))).clicked() {
                            self.confirm(translations::text(self.locale, "Reset configuration overrides"), request("config_reset", json!({"expected_revision": self.settings_draft.revision(), "confirmed": true})));
                        }
                    });
                });
            }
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
            if let Some((outcome, warning)) = update_outcome(report) {
                let heading = translations::text(self.locale, outcome);
                if warning {
                    ui.colored_label(ui.visuals().warn_fg_color, heading);
                } else {
                    ui.strong(heading);
                }
                for (label, value) in update_details(report) {
                    ui.add(
                        egui::Label::new(format!(
                            "{} · {value}",
                            translations::text(self.locale, label)
                        ))
                        .wrap()
                        .selectable(true),
                    );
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
                    Some("checking") => ui.horizontal(|ui| {
                        ui.spinner();
                        ui.label(translations::text(self.locale, "Checking Git status…"))
                    }).inner,
                    Some("check_failed") => ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Git status could not be read.")),
                    Some("checkout") => match (checkout_reference.as_deref(), checkout_counts) {
                        (Some(upstream), Some((ahead, behind))) => {
                            ui.horizontal_wrapped(|ui| {
                                ui.monospace(upstream);
                                let ahead_label = format!("{ahead} {}", translations::text(self.locale, "ahead"));
                                let behind_label = format!("{behind} {}", translations::text(self.locale, "behind"));
                                theme::badge(ui, &ahead_label, if ahead == 0 { theme::muted(ui) } else { theme::accent(ui) });
                                theme::badge(ui, &behind_label, if behind == 0 { theme::muted(ui) } else { ui.visuals().warn_fg_color })
                            }).inner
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
mod update_report_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn distinguishes_partial_component_updates_from_runtime_failure() {
        let mut report = json!({"status":"installed", "success":true, "desktop":{"skipped":true}});
        assert_eq!(update_outcome(&report), Some(("Last installation completed", false)));
        report["desktop"] = json!({"success":false, "error":"binary unavailable"});
        assert_eq!(update_outcome(&report), Some(("Hub updated with incomplete components", true)));
        assert_eq!(update_details(&report).next().unwrap().1, "binary unavailable");
        report["desktop"] = json!({"success":true});
        report["provider_generation"] = json!({"status":"pending", "error":"refresh failed"});
        assert!(update_outcome(&report).unwrap().1);
        assert_eq!(update_details(&report).next().unwrap().1, "refresh failed");
    }

    #[test]
    fn retains_rollback_reason_and_bounds_recovery_details() {
        let report = json!({
            "status":"failed", "success":false, "message":"rollback\n failed",
            "restore_error":"x".repeat(610), "recovery_directory":"recovery"
        });
        let lines: Vec<_> = update_details(&report).collect();
        assert_eq!(lines[0].1, "rollback failed");
        assert_eq!(lines[1].1.len(), 600);
        assert_eq!(lines[2].1, "recovery");
        assert_eq!(update_outcome(&report), Some(("Last installation failed", true)));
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
    fn late_mode_observation_updates_selection_without_overwriting_a_user_choice() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Settings — activity mode").unwrap();
        app.snapshot_view = "Settings — activity mode".into();
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let selected = |app: &mut Desktop, mode: Option<&str>, label: &str| {
            app.snapshot = mode.map(|mode| json!({"success":true,"mode":mode}));
            let output = crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 500.0))),
                ..Default::default()
            }, |ui| app.settings(ui, &ctx));
            output.platform_output.accesskit_update.unwrap().nodes.into_iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    && node.toggled() == Some(egui::accesskit::Toggled::True)
            })
        };
        assert!(!selected(&mut app, None, "Active"));
        assert!(selected(&mut app, Some("active"), "Active"));
        assert!(selected(&mut app, Some("maintenance"), "Maintenance"));
        click_mode_control(&mut app, &ctx, "Gaming");
        assert!(selected(&mut app, Some("maintenance"), "Gaming"));
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn activity_mode_controls_stage_every_canonical_mode_without_optimistic_state() {
        for (mode, label, _) in ACTIVITY_MODES {
            let mut app = Desktop::ready_for_test();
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
        let mut app = Desktop::ready_for_test();
        app.status = crate::translations::text(settings::Locale::English, "Hub connection checked.")
            .to_owned();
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
        assert_eq!(
            app.status,
            crate::translations::text(settings::Locale::Czech, "Hub connection checked.")
        );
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
            let mut app = Desktop::ready_for_test();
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
        assert_eq!(
            translations::text(
                settings::Locale::English,
                "To apply VS Code configuration, select VS Code above."
            ),
            "To apply VS Code configuration, select VS Code above."
        );
        assert_eq!(
            translations::text(
                settings::Locale::Czech,
                "To apply VS Code configuration, select VS Code above."
            ),
            "Konfiguraci VS Code použijete výběrem VS Code výše."
        );
    }

    #[test]
    fn client_status_result_is_rendered_on_integrations_page() {
        let mut app = Desktop::ready_for_test();
        app.locale = settings::Locale::Czech;
        app.repo = "C:\\repo".into();
        app.operator_catalog = vec![json!({
            "name": "Client status",
            "fields": [{"choices": ["codex"]}]
        })];
        let (page, view) = view_destination("Client integrations").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Client status".into();
        app.snapshot = Some(json!({
            "success": true,
            "exit_code": 0,
            "report": {
                "success": true,
                "detected_client": "codex",
                "clients": {
                    "codex": {"client_id": "codex", "display_name": "Codex",
                        "support_level": "advisory", "instructions_integrated": true},
                    "other": {"client_id": "other", "display_name": "Other"}
                }
            }
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(900.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.client_integrations(ui, &ctx),
        );
        let accessibility = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = accessibility
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Kontrola klienta byla dokončena."));
        assert!(labels.contains(&"Codex · advisory · Pokyny Hubu v repozitáři nalezeny."));
        assert!(labels.contains(&"Relace klienta není ověřena."));
        assert!(!labels.contains(&"View result"));
    }

    #[test]
    fn client_status_selection_clears_only_its_previous_result() {
        let mut app = Desktop::ready_for_test();
        app.snapshot_view = "Client status".into();
        app.snapshot = Some(json!({"success":true}));
        app.response_error = Some(feedback::Failure::new("Client status", "Unavailable"));
        app.clear_client_status_selection();
        assert!(app.snapshot.is_none());
        assert!(app.response_error.is_none());
        app.snapshot_view = "Projects".into();
        app.snapshot = Some(json!({"success":true}));
        app.response_error = Some(feedback::Failure::new("Projects", "Unavailable"));
        app.clear_client_status_selection();
        assert!(app.snapshot.is_some());
        assert!(app.response_error.is_some());
    }

    #[test]
    fn client_status_running_and_failure_are_scoped_to_the_current_action() {
        let mut app = Desktop::ready_for_test();
        app.locale = settings::Locale::English;
        app.repo = "C:\\repo".into();
        app.operator_catalog = vec![json!({
            "name": "Client status",
            "fields": [{"choices": ["codex"]}]
        })];
        let (page, view) = view_destination("Client integrations").unwrap();
        app.navigate(page, view);
        let (sender, receiver) = mpsc::channel();
        let request_id = 42;
        app.operation_views.insert(request_id, app.view_id);
        app.operations.push(RunningOperation {
            request_id,
            scope_id: app.scope_id,
            key: "test:client-status".into(),
            conflict_scope: app.repo.clone(),
            label: "Client status".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let render = |app: &mut Desktop| {
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 900.0),
                    )),
                    ..Default::default()
                },
                |ui| app.client_integrations(ui, &ctx),
            );
            let accessibility = output.platform_output.accesskit_update.unwrap();
            accessibility
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .map(str::to_owned)
                .collect::<Vec<_>>()
        };

        let running_labels = render(&mut app);
        assert!(running_labels.iter().any(|label| label == "Client status check is running."));
        assert!(!running_labels.iter().any(|label| label == "Client status check completed."));

        drop(sender);
        app.operations.clear();
        app.operation_views.clear();
        app.snapshot_view = "Projects".into();
        app.snapshot = Some(json!({"success":true,"projects":[]}));
        app.response_error = Some(feedback::Failure::new(
            "Client status",
            "Client status service unavailable",
        ));
        let failure_labels = render(&mut app);
        assert!(failure_labels.iter().any(|label| label == "Client status check failed."));
        assert!(failure_labels.iter().any(|label| label == "Client status service unavailable"));
        assert!(!failure_labels.iter().any(|label| label == "Client status check completed."));
        app.response_error = Some(feedback::Failure::new("Client status", "Outcome unknown after timeout"));
        let unknown_labels = render(&mut app);
        assert!(unknown_labels.iter().any(|label| label == "Client status outcome needs checking."));
        assert!(!unknown_labels.iter().any(|label| label == "Client status check failed."));
    }

    #[test]
    fn catalog_shortcuts_keep_distinct_dispatch_ids_and_ignore_blank_entries() {
        let catalog = [json!({"name":"Client status","fields":[
            {"choices":["codex", "", "  ", "copilot", "vscode", "codex", null]}
        ]})];
        let choices = catalog_clients(&catalog);
        assert_eq!(choices, ["codex", "copilot", "vscode"]);
        assert_eq!(client_choice_label("codex", &choices), "Codex");
        assert_ne!(client_choice_label("copilot", &choices), client_choice_label("vscode", &choices));
    }

    #[test]
    fn vscode_configuration_action_matches_selected_client_and_known_names_are_readable() {
        assert_eq!(client_display_name("opencode"), "OpenCode");
        assert_eq!(client_display_name("vscode"), "VS Code");
        assert_eq!(client_display_name("unlisted-client"), "unlisted-client");
        assert!(client_has_vscode_configuration("vscode"));
        assert!(client_has_vscode_configuration("copilot"));
        assert!(!client_has_vscode_configuration("opencode"));

        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "selected-project".into();
        app.client_name = "opencode".into();
        app.operator_catalog = vec![
            json!({
                "name": "Client status",
                "fields": [{"choices": ["opencode", "vscode"]}]
            }),
            json!({"name": "Apply VS Code config"}),
        ];
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 900.0),
                    )),
                    ..Default::default()
                },
                |ui| app.client_integrations(ui, &ctx),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
        };

        let opencode_nodes = render(&mut app);
        assert!(opencode_nodes.iter().any(|(_, node)| {
            node.label() == Some("OpenCode") || node.value() == Some("OpenCode")
        }));
        assert!(opencode_nodes.iter().any(|(_, node)| {
            node.label() == Some("To apply VS Code configuration, select VS Code above.")
                || node.value() == Some("To apply VS Code configuration, select VS Code above.")
        }));
        assert!(!opencode_nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Apply VS Code configuration")
        }));

        app.client_name = "vscode".into();
        let vscode_nodes = render(&mut app);
        assert!(vscode_nodes.iter().any(|(_, node)| {
            node.label() == Some("VS Code") || node.value() == Some("VS Code")
        }));
        assert!(vscode_nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Apply VS Code configuration")
                && !node.is_disabled()
        }));
    }

    #[test]
    fn compression_hides_empty_overrides_and_keeps_review_actions_visible() {
        for (locale, model_override, staging_override) in [
            (settings::Locale::English, "", ""),
            (settings::Locale::Czech, "model-local", "C:\\staging"),
        ] {
            let mut app = Desktop::ready_for_test();
            app.auto_probe = false;
            app.repo = "selected-project".into();
            app.locale = locale;
            app.compression_model = model_override.into();
            app.compression_staging_dir = staging_override.into();
            let (page, view) = view_destination("Instruction compression").unwrap();
            assert!(app.navigate(page, view));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let nodes = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.settings(ui, &ctx),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes;
            let has_text = |text| {
                nodes
                    .iter()
                    .any(|(_, node)| node.label() == Some(text) || node.value() == Some(text))
            };
            let model_label = translations::text(locale, "Model override (optional)");
            let staging_label = translations::text(locale, "Staging directory override (optional)");
            let advanced = translations::text(locale, "Advanced options");

            assert!(has_text(advanced));
            assert_eq!(has_text(model_label), !model_override.is_empty());
            assert_eq!(has_text(staging_label), !staging_override.is_empty());
            for label in [
                translations::text(locale, "Scan configured agent directories across detected user homes"),
                translations::text(locale, "Stage compressed instructions"),
                translations::text(locale, "2. Review the candidate"),
                translations::text(locale, "Choose staged manifest…"),
                translations::text(locale, "Review staged bytes"),
                translations::text(locale, "3. Apply or restore"),
                translations::text(locale, "Apply reviewed instructions"),
                translations::text(locale, "Restore original instructions"),
            ] {
                assert!(has_text(label), "Missing compression control {label:?} in {locale:?}");
            }
        }
    }
}

#[cfg(test)]
mod telemetry_tests {
    use super::*;
    use egui::accesskit::Toggled;

    #[test]
    fn telemetry_action_buttons_expose_the_effective_choice_to_accessibility() {
        let mut app = Desktop::ready_for_test();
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
                ctx.data_mut(|data| {
                    data.insert_temp(
                        settings_tab_selection_id(app.scope_id, app.view_id),
                        SettingsTab::Telemetry.key(),
                    )
                });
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

    #[test]
    fn restart_notice_is_accessible_near_the_settings_draft_at_desktop_widths() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Settings").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Settings".into();
        app.snapshot = Some(json!({
            "success":true,
            "revision":"b".repeat(64),
            "settings":{"hardware.profile":"cpu"},
            "restart_required":true
        }));
        app.settings_draft = settings::Draft::from_response(&json!({
            "success":true,
            "config":{"hardware":{"profile":"balanced"}},
            "settings_provenance":{"revision":"a".repeat(64),"entries":[
                {"key":"hardware.profile","default":"balanced","effective":"balanced","source":"default"},
                {"key":"features.repo","default":true,"effective":true,"source":"default"}
            ]}
        }));

        for width in [800.0, 1200.0] {
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            ctx.data_mut(|data| {
                data.insert_temp(
                    settings_tab_selection_id(app.scope_id, app.view_id),
                    SettingsTab::HubSettings.key(),
                )
            });
            for theme in [egui::Theme::Light, egui::Theme::Dark] {
                ctx.style_mut_of(theme, |style| {
                    for font in style.text_styles.values_mut() {
                        font.size *= 1.25;
                    }
                });
            }
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 1200.0),
                    )),
                    ..Default::default()
                },
                |ui| app.settings(ui, &ctx),
            );
            let nodes = output.platform_output.accesskit_update.unwrap().nodes;
            let y_for = |label: &str| {
                nodes
                    .iter()
                    .find(|(_, node)| node.label() == Some(label) || node.value() == Some(label))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("{width}px settings should expose {label:?}"))
            };
            let hub = y_for("Hub settings");
            let notice = y_for("Overrides saved. Restart the Hub to load them.");
            let setting = y_for("Hardware profile");
            assert!(hub.y0 <= notice.y0 && notice.y1 <= setting.y0);
            assert!(
                setting.y0 - notice.y1 < 100.0,
                "{width}px restart state should be close to the changed-setting group"
            );
        }
    }

    #[test]
    fn settings_render_one_selected_tab_with_localized_scope_and_effect_timing() {
        for (locale, tab_labels, cases) in [
            (
                settings::Locale::English,
                ["Desktop", "Telemetry", "Hub settings"],
                [
                    (
                        SettingsTab::Desktop,
                        [
                            "Appearance and language",
                            "",
                            "Theme",
                            "Startup",
                            "",
                        ],
                        "Theme",
                        "Telemetry off",
                        "Restore defaults",
                    ),
                    (
                        SettingsTab::Telemetry,
                        [
                            "Telemetry level",
                            "The choice takes effect after you confirm it.",
                            "Detailed telemetry may retain sensitive request content.",
                            "Current level",
                            "Unknown; level not reported.",
                        ],
                        "Telemetry off",
                        "Theme",
                        "Restore defaults",
                    ),
                    (
                        SettingsTab::HubSettings,
                        ["Hub settings", "Restore defaults", "", "", ""],
                        "Restore defaults",
                        "Theme",
                        "Telemetry off",
                    ),
                ],
            ),
            (
                settings::Locale::Czech,
                ["Plocha", "Telemetrie", "Nastavení Hubu"],
                [
                    (
                        SettingsTab::Desktop,
                        [
                            "Vzhled a jazyk",
                            "",
                            "Motiv",
                            "Spouštění",
                            "",
                        ],
                        "Motiv",
                        "Telemetrie vypnutá",
                        "Obnovit výchozí nastavení",
                    ),
                    (
                        SettingsTab::Telemetry,
                        [
                            "Úroveň telemetrie",
                            "Volba se projeví až po potvrzení.",
                            "Podrobná telemetrie může uchovávat citlivý obsah požadavků.",
                            "Aktuální úroveň",
                            "Neznámá; úroveň nebyla nahlášena.",
                        ],
                        "Telemetrie vypnutá",
                        "Motiv",
                        "Obnovit výchozí nastavení",
                    ),
                    (
                        SettingsTab::HubSettings,
                        ["Nastavení Hubu", "Obnovit výchozí nastavení", "", "", ""],
                        "Obnovit výchozí nastavení",
                        "Motiv",
                        "Telemetrie vypnutá",
                    ),
                ],
            ),
        ] {
            for (tab, expected, present_content, absent_content_a, absent_content_b) in cases {
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                let (page, view) = view_destination("Settings").unwrap();
                assert!(app.navigate(page, view));
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                ctx.data_mut(|data| {
                    data.insert_temp(
                        settings_tab_selection_id(app.scope_id, app.view_id),
                        tab.key(),
                    )
                });
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1000.0, 1000.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.settings(ui, &ctx),
                );
                let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                let node_text = |text: &str| {
                    nodes
                        .iter()
                        .any(|(_, node)| node.label() == Some(text) || node.value() == Some(text))
                };
                for label in tab_labels {
                    let node = nodes
                        .iter()
                        .find_map(|(_, node)| {
                            (node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(label))
                                .then_some(node)
                        })
                        .unwrap_or_else(|| panic!("Missing Settings tab: {label}"));
                    assert_eq!(
                        node.toggled() == Some(egui::accesskit::Toggled::True),
                        label == translations::text(locale, tab.label())
                    );
                }
                for text in expected.into_iter().filter(|text| !text.is_empty()) {
                    assert!(node_text(text), "Settings should expose {text:?} in {locale:?}");
                }
                if tab == SettingsTab::Desktop {
                    let effect_status = translations::text(
                        locale,
                        "Theme and language take effect immediately and persist when you exit the desktop. Start at login changes after the operating system confirms the change.",
                    );
                    let (appearance, startup) = super::desktop_effects(locale);
                    let startup = startup.expect("both locales explain the startup change separately");
                    assert_eq!(format!("{appearance} {startup}"), effect_status);
                    assert!(node_text(appearance) && node_text(startup),
                        "Settings should expose both localized effect notices in {locale:?}");
                }
                assert!(node_text(present_content), "Missing selected-tab content {present_content:?}");
                assert!(!node_text(absent_content_a), "Hidden tab content leaked: {absent_content_a:?}");
                assert!(!node_text(absent_content_b), "Hidden tab content leaked: {absent_content_b:?}");
            }
        }
    }

    #[test]
    fn restore_defaults_starts_collapsed_and_remains_accessible_in_both_locales() {
        for (locale, title, explanation, action) in [
            (
                settings::Locale::English,
                "Restore defaults",
                "Remove configuration overrides and return to the Hub's default settings.",
                "Reset configuration overrides",
            ),
            (
                settings::Locale::Czech,
                "Obnovit výchozí nastavení",
                "Odebere přepsaná nastavení a obnoví výchozí nastavení Hubu.",
                "Zrušit přepsaná nastavení",
            ),
        ] {
            for width in [800.0, 1200.0] {
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                let (page, view) = view_destination("Settings").unwrap();
                assert!(app.navigate(page, view));
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                ctx.data_mut(|data| {
                    data.insert_temp(
                        settings_tab_selection_id(app.scope_id, app.view_id),
                        SettingsTab::HubSettings.key(),
                    )
                });
                let screen_rect = egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(width, 760.0),
                );
                let frame = |app: &mut Desktop, events| {
                    crate::run_ui_frame(
                        &ctx,
                        egui::RawInput {
                            screen_rect: Some(screen_rect),
                            events,
                            ..Default::default()
                        },
                        |ui| app.settings(ui, &ctx),
                    )
                    .platform_output
                    .accesskit_update
                    .unwrap()
                    .nodes
                };

                let _ = frame(&mut app, vec![]);
                let nodes = frame(&mut app, vec![]);
                let header = nodes
                    .iter()
                    .find_map(|(id, node)| {
                        (node.role() == egui::accesskit::Role::DisclosureTriangle
                            && node.label() == Some(title))
                        .then(|| (*id, node.is_expanded()))
                    })
                    .unwrap_or_else(|| panic!("Missing accessible restore header in {locale:?}"));
                assert_eq!(header.1, Some(false));
                assert!(!nodes.iter().any(|(_, node)| {
                    node.label() == Some(explanation) || node.value() == Some(explanation)
                }));
                assert!(!nodes.iter().any(|(_, node)| {
                    node.label() == Some(action) || node.value() == Some(action)
                }));

                let focus = egui::Event::AccessKitActionRequest(
                    egui::accesskit::ActionRequest {
                        action: egui::accesskit::Action::Focus,
                        target_node: header.0,
                        target_tree: egui::accesskit::TreeId::ROOT,
                        data: None,
                    },
                );
                let _ = frame(&mut app, vec![focus]);
                let activate = egui::Event::Key {
                    key: egui::Key::Enter,
                    physical_key: Some(egui::Key::Enter),
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                };
                let _ = frame(&mut app, vec![activate]);
                let expanded = frame(&mut app, vec![]);
                assert!(expanded.iter().any(|(_, node)| {
                    node.label() == Some(explanation) || node.value() == Some(explanation)
                }));
                assert!(expanded.iter().any(|(_, node)| {
                    node.label() == Some(action) || node.value() == Some(action)
                }));
            }
        }
    }

    #[test]
    fn desktop_preferences_share_a_left_edge_and_fit_bilingual_widths() {
        for (locale, labels) in [
            (
                settings::Locale::English,
                [
                    ("Theme", "System"),
                    ("Language", "English"),
                    ("Startup", "Start at login"),
                ],
            ),
            (
                settings::Locale::Czech,
                [
                    ("Motiv", "Systém"),
                    ("Jazyk", "English"),
                    ("Spouštění", "Spuštění při přihlášení"),
                ],
            ),
        ] {
            for width in [1200.0, 800.0, 535.0, 390.0] {
                let viewport_width = f64::from(width);
                let mut app = Desktop::ready_for_test();
                app.auto_probe = false;
                app.locale = locale;
                let (page, view) = view_destination("Settings").unwrap();
                assert!(app.navigate(page, view));
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                ctx.data_mut(|data| {
                    data.insert_temp(
                        settings_tab_selection_id(app.scope_id, app.view_id),
                        SettingsTab::Desktop.key(),
                    )
                });
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 900.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.settings(ui, &ctx),
                );
                let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                let tray_status = translations::text(
                    locale,
                    "Unavailable. Close keeps this window open; use Exit desktop to quit.",
                );
                assert!(nodes.iter().any(|(_, node)| {
                    node.label() == Some(tray_status) || node.value() == Some(tray_status)
                }));
                let bounds = |label: &str| {
                    nodes
                        .iter()
                        .find_map(|(_, node)| {
                            (node.label() == Some(label) || node.value() == Some(label))
                                .then(|| node.bounds())
                                .flatten()
                        })
                        .unwrap_or_else(|| panic!("Missing settings control: {label}"))
                };
                assert!(nodes.iter().any(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(translations::text(locale, "Exit desktop"))
                }));
                assert!(nodes.iter().any(|(_, node)| {
                    node.label()
                        == Some(translations::text(
                            locale,
                            "The Hub service will keep running.",
                        ))
                        || node.value()
                            == Some(translations::text(
                                locale,
                                "The Hub service will keep running.",
                            ))
                }));

                let mut first_control_left: Option<f64> = None;
                for (label, control) in labels {
                    let label_bounds = bounds(label);
                    let control_bounds = bounds(control);
                    assert!(
                        control_bounds.x0 >= 0.0 && control_bounds.x1 <= viewport_width,
                        "{control} should fit within {width}px in {locale:?}"
                    );
                    assert!(
                        label_bounds.x1 <= control_bounds.x0
                            || label_bounds.y1 <= control_bounds.y0,
                        "{control} should sit beside or below {label} at {width}px in {locale:?}"
                    );
                    if let Some(first_left) = first_control_left {
                        assert!(
                            (first_left - control_bounds.x0).abs() <= 1.5,
                            "{control} should share the preference-control left edge at {width}px in {locale:?}"
                        );
                    } else {
                        first_control_left = Some(control_bounds.x0);
                    }
                }
            }
        }
    }

    #[test]
    fn startup_row_shows_pending_value_then_reverts_to_confirmed_value() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.start_at_login = false;
        app.pending_start_at_login = Some(true);
        let (page, view) = view_destination("Settings").unwrap();
        app.navigate(page, view);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.data_mut(|data| {
            data.insert_temp(
                settings_tab_selection_id(app.scope_id, app.view_id),
                SettingsTab::Desktop.key(),
            )
        });
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.settings(ui, &ctx),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
        };
        let pending_nodes = frame(&mut app);
        assert!(pending_nodes.iter().any(|(_, node)| {
            node.label() == Some("Updating startup preference…")
                || node.value() == Some("Updating startup preference…")
        }));
        assert!(pending_nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::CheckBox
                && node.label() == Some("Start at login")
                && node.toggled() == Some(egui::accesskit::Toggled::True)
                && node.is_disabled()
        }));

        app.pending_start_at_login = None;
        let confirmed_nodes = frame(&mut app);
        assert!(!confirmed_nodes.iter().any(|(_, node)| {
            node.label() == Some("Updating startup preference…")
                || node.value() == Some("Updating startup preference…")
        }));
        assert!(confirmed_nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::CheckBox
                && node.label() == Some("Start at login")
                && node.toggled() == Some(egui::accesskit::Toggled::False)
        }));
    }

    #[test]
    fn settings_exit_action_is_not_duplicated_with_tray_warning() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.drafts.tray_unavailable_close_warning = true;
        let (page, view) = view_destination("Settings").unwrap();
        assert!(app.navigate(page, view));
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(900.0, 800.0),
                )),
                ..Default::default()
            },
            |ui| app.settings(ui, &ctx),
        );
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        assert!(!nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Exit desktop")
        }));
    }

    #[test]
    fn settings_selection_resets_for_new_visits_and_scope_changes() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let (page, view) = view_destination("Settings").unwrap();
        assert!(app.navigate(page, view));

        let initial_id = settings_tab_selection_id(app.scope_id, app.view_id);
        ctx.data_mut(|data| data.insert_temp(initial_id, SettingsTab::HubSettings.key()));
        app.view_id = app.view_id.wrapping_add(1);

        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 1000.0),
                    )),
                    ..Default::default()
                },
                |ui| app.settings(ui, &ctx),
            )
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
        };
        let nodes = render(&mut app);
        assert!(nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Desktop")
                && node.toggled() == Some(egui::accesskit::Toggled::True)
        }));
        assert!(!nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Hub settings")
                && node.toggled() == Some(egui::accesskit::Toggled::True)
        }));

        let visit_id = settings_tab_selection_id(app.scope_id, app.view_id);
        ctx.data_mut(|data| data.insert_temp(visit_id, SettingsTab::Telemetry.key()));
        app.scope_id = app.scope_id.wrapping_add(1);
        let nodes = render(&mut app);
        assert!(nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Desktop")
                && node.toggled() == Some(egui::accesskit::Toggled::True)
        }));
        assert!(!nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Telemetry")
                && node.toggled() == Some(egui::accesskit::Toggled::True)
        }));
    }

    #[test]
    fn telemetry_focus_selects_telemetry_tab_while_read_is_pending() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Settings").unwrap();
        app.navigate(page, view);
        app.shell.telemetry_focus_view = Some(app.view_id);
        let request_id = 71;
        app.latest_view_read = Some((app.scope_id, app.view_id, request_id));
        let (_sender, receiver) = std::sync::mpsc::channel();
        app.operations.push(RunningOperation {
            request_id,
            scope_id: app.scope_id,
            key: String::new(),
            conflict_scope: String::new(),
            label: "Settings".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 1000.0),
                )),
                ..Default::default()
            },
            |ui| app.settings(ui, &ctx),
        );
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let telemetry_tab = nodes.iter().find(|(_, node)| {
            node.role() == egui::accesskit::Role::Button && node.label() == Some("Telemetry")
        });
        assert_eq!(
            telemetry_tab.and_then(|(_, node)| node.toggled()),
            Some(egui::accesskit::Toggled::True)
        );
        assert_eq!(app.shell.telemetry_focus_view, Some(app.view_id));

        app.operations.clear();
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 1000.0),
                )),
                ..Default::default()
            },
            |ui| app.settings(ui, &ctx),
        );
        assert_eq!(app.shell.telemetry_focus_view, None);
    }

    #[test]
    fn manual_tab_selection_cancels_pending_telemetry_focus() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let (page, view) = view_destination("Settings").unwrap();
        app.navigate(page, view);
        app.shell.telemetry_focus_view = Some(app.view_id);
        let request_id = 72;
        app.latest_view_read = Some((app.scope_id, app.view_id, request_id));
        let (_sender, receiver) = std::sync::mpsc::channel();
        app.operations.push(RunningOperation {
            request_id,
            scope_id: app.scope_id,
            key: String::new(),
            conflict_scope: String::new(),
            label: "Settings".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(1000.0, 1000.0),
        ));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect,
                ..Default::default()
            },
            |ui| app.settings(ui, &ctx),
        );
        let desktop = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Desktop"))
                .then(|| node.bounds())
                .flatten()
            })
            .expect("Desktop tab is accessible while telemetry read is pending");
        let pos = egui::pos2(
            ((desktop.x0 + desktop.x1) * 0.5) as f32,
            ((desktop.y0 + desktop.y1) * 0.5) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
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
                |ui| app.settings(ui, &ctx),
            );
        }
        assert_eq!(app.shell.telemetry_focus_view, None);
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect,
                ..Default::default()
            },
            |ui| app.settings(ui, &ctx),
        );
        assert_eq!(app.shell.telemetry_focus_view, None);
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        assert!(nodes.iter().any(|(_, node)| {
            node.role() == egui::accesskit::Role::Button
                && node.label() == Some("Desktop")
                && node.toggled() == Some(egui::accesskit::Toggled::True)
        }));
        assert!(!nodes.iter().any(|(_, node)| {
            node.label() == Some("Detailed telemetry may retain sensitive request content")
                || node.value() == Some("Detailed telemetry may retain sensitive request content")
        }));
    }
}
