use super::*;
mod activity;
mod commands;
mod coordination;
mod knowledge;
mod models;
mod projects;
mod requests;
mod service_health;
mod settings;
mod tasks;
mod transfers;

impl Desktop {
    pub(super) fn operations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Updates" {
            ui.heading("Desktop updates");
            if ui.button("Check for updates").clicked() {
                self.submit(ctx, "Updates".into(), update_check_request());
            }
            if let Some((version, revision)) = self
                .snapshot
                .as_ref()
                .and_then(|snapshot| update_candidate(&self.snapshot_view, snapshot))
                .map(|(version, revision)| (version.to_owned(), revision.to_owned()))
            {
                ui.label(format!("Available version {version} ({revision})"));
                if ui.button("Install and restart Local AI Hub").clicked() {
                    self.confirm(
                        &format!("Install and restart Local AI Hub at version {version}"),
                        update_install_request(&version, &revision),
                    );
                }
            } else if self.snapshot_view == "Updates"
                && self.snapshot.as_ref().is_some_and(|snapshot| {
                    snapshot.pointer("/check/status").and_then(Value::as_str) == Some("checking")
                })
            {
                ui.small(
                    "The release check is still running. Use Load / refresh to read its result.",
                );
            }
        }
        if self.current() == "Overview" {
            ui.group(|ui| {
                ui.heading(if self.repo.trim().is_empty() {
                    "Welcome to Local AI Hub"
                } else {
                    "Welcome back"
                });
                ui.small("Resume from the current Hub and repository state. Nothing is changed until you choose an action.");
                let checking = self
                    .operations
                    .iter()
                    .any(|operation| {
                        operation.label == "Check service" || operation.label == "Overview"
                    });
                let check_failed = self.status.starts_with("Status check:");
                let status = crate::settings::HubEntryStatus::from_signals(
                    self.service,
                    checking,
                    check_failed,
                );
                ui.horizontal_wrapped(|ui| {
                    ui.strong("Hub service");
                    ui.label(status.label());
                });
                match status {
                    crate::settings::HubEntryStatus::Online => {
                        ui.small("The latest status check reports the Hub online.");
                    }
                    crate::settings::HubEntryStatus::Offline => {
                        ui.small("The latest status check reports the Hub unreachable.");
                    }
                    crate::settings::HubEntryStatus::Checking => {
                        ui.small("A Hub status check is in progress.");
                    }
                    crate::settings::HubEntryStatus::Error => {
                        ui.colored_label(ui.visuals().warn_fg_color, &self.status);
                    }
                    crate::settings::HubEntryStatus::Unknown => {
                        ui.small("No Hub status result is available yet.");
                    }
                }
                if self.repo.trim().is_empty() {
                    ui.label("Repository: none selected. Choose a repository root in the toolbar to use repository views.");
                } else {
                    ui.horizontal_wrapped(|ui| {
                        ui.strong("Repository");
                        ui.add(egui::Label::new(self.repo.as_str()).wrap_mode(egui::TextWrapMode::Wrap));
                    });
                }
                if let Some(operation) = &self.busy {
                    ui.label(format!("Current activity: {operation} is running."));
                } else if !self.snapshot_view.is_empty() {
                    ui.label(format!("Recent activity: {} — {}", self.snapshot_view, self.status));
                } else {
                    ui.small("No completed operation is available in this session yet.");
                }
                if self.status.starts_with("The saved response for ") {
                    ui.colored_label(ui.visuals().warn_fg_color, &self.status);
                }
                ui.horizontal_wrapped(|ui| {
                    for (label, target) in [
                        ("Projects", "Projects"),
                        ("Plan board", "Plan board"),
                        ("Service health", "Service health"),
                        ("Activity", "Activity"),
                    ] {
                        if ui.button(label).clicked() {
                            if let Some((page, view)) = view_destination(target) {
                                self.navigate(page, view);
                                self.refresh(ctx);
                            }
                        }
                    }
                });
            });
            ui.heading("Workload drilldown");
            if ui.button("Open failed request history").clicked() {
                self.open_failed_request_history(ctx);
            }
            ui.horizontal_wrapped(|ui| {
                for &(label, target) in OVERVIEW_DRILLDOWNS {
                    if ui.button(label).clicked() {
                        let (page, view) =
                            view_destination(target).expect("native drilldown target exists");
                        self.navigate(page, view);
                        self.refresh(ctx);
                    }
                }
            });
        }
        match self.current() {
            "Requests" | "Active requests" | "Scheduler queue" | "Scheduler running"
            | "Async jobs" | "Work orders" | "Trace index" | "Endpoint analytics"
            | "Telemetry history" | "Recovery journal" => self.requests(ui, ctx),
            "Tasks" | "Run history" | "Incidents" | "Vision review" | "Memory" => {
                self.tasks(ui, ctx)
            }
            "Plans" | "Plan board" | "Semaphores" | "File leases" | "Worktrees"
            | "Session briefing" => self.coordination(ui, ctx),
            "Projects" | "Project config" => self.projects(ui, ctx),
            "Commands" | "Approved actions" => self.commands(ui, ctx),
            "Models & search"
            | "Search workspaces"
            | "Hardware"
            | "GPU"
            | "Model configuration"
            | "Model inventory"
            | "Resident inventory"
            | "Ollama management"
            | "Benchmark"
            | "Telemetry report"
            | "Model statistics"
            | "Execution profiles"
            | "Cache layers"
            | "Agent statistics"
            | "Execution routes"
            | "Laya"
            | "Laya capture" => self.models(ui, ctx),
            "Runtime health" | "Service health" | "Process sessions" | "Recent errors"
            | "Diagnostics" | "Audit" | "Agent storage" | "Maintenance" => {
                self.service_health(ui, ctx)
            }
            "Settings"
            | "Settings — activity mode"
            | "Updates"
            | "Agent setup"
            | "Client integrations"
            | "Instruction compression" => self.settings(ui, ctx),
            "Activity" | "Agent event stream" => self.activity(ui, ctx),
            "Project and diagnostics archives" => self.transfers(ui, ctx),
            "Knowledge" => self.knowledge(ui, ctx),
            _ => {}
        }
    }
    pub(super) fn worktrees(&mut self, ui: &mut egui::Ui) {
        let label = ui.label("Worktree path (release); repository root above");
        ui.text_edit_singleline(&mut self.entity)
            .labelled_by(label.id);
        ui.horizontal(|ui| {
            for (title, op) in [
                ("Prune stale worktrees", "worktree_prune"),
                ("Release worktree", "worktree_release"),
            ] {
                if ui.button(title).clicked() {
                    self.confirm(
                        title,
                        request(
                            op,
                            json!({"root": self.repo, "id": self.entity, "confirmed": true}),
                        ),
                    );
                }
            }
        });
    }
}
