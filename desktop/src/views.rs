use super::*;
mod activity;
pub(super) mod changes;
mod commands;
mod coordination;
pub(super) mod execution;
mod home;
mod knowledge;
mod models;
mod projects;
mod requests;
mod service_health;
mod settings;
mod tasks;
mod transfers;

fn labelled_input(ui: &mut egui::Ui, label: &str, value: &mut String) -> egui::Response {
    let label = ui.label(label);
    ui.text_edit_singleline(value).labelled_by(label.id)
}

fn labelled_multiline(
    ui: &mut egui::Ui,
    label: &str,
    value: &mut String,
    rows: usize,
) -> egui::Response {
    let label = ui.label(label);
    ui.add(egui::TextEdit::multiline(value).desired_rows(rows))
        .labelled_by(label.id)
}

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
        match self.current() {
            "Changes & commits" => self.changes(ui, ctx),
            "Work Center" | "Plan execution" => self.execution(ui, ctx),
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
