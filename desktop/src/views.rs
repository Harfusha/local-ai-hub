use super::*;

mod activity;
mod archive_results;
mod benchmark_results;
pub(super) mod changes;
mod commands;
mod coordination;
mod diagnostic_results;
pub(super) mod execution;
mod home;
#[cfg(test)]
pub(crate) use home::select_usage_panel_for_visual_review;
mod knowledge;
mod business_logic_graph;
mod model_comparison;
mod model_evaluation;
mod model_runtimes;
mod models;
mod projects;
mod requests;
pub(crate) use archive_results::should_auto_open_archive_receipt;
pub(crate) use requests::{
    known_request_action_label, request_history_active_filter_label,
    request_history_filter_count,
};
mod service_health;
mod settings;
mod tasks;
pub(crate) use tasks::{incident_cell, task_state_label};
mod transfers;
#[path = "i18n/views.rs"]
mod translations;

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

fn worktree_release_ready(root: &str, target: &str, receipt: &str) -> bool {
    let (root, target, receipt) = (root.trim(), target.trim(), receipt.trim());
    !root.is_empty() && !target.is_empty() && !receipt.is_empty()
        && std::path::Path::new(target) != std::path::Path::new(root)
}

#[cfg(test)]
#[test]
fn worktree_release_rejects_the_main_checkout_even_with_spaces() {
    assert!(!worktree_release_ready("/repo", " /repo ", "receipt"));
    assert!(!worktree_release_ready("/repo", "/worktree", " "));
    assert!(worktree_release_ready("/repo", "/worktree", "receipt"));
}

impl Desktop {
    pub(super) fn operations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        match self.current() {
            "Search runtimes" | "Optimization" => self.model_runtimes(ui, ctx),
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
            | "Recipe discovery"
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
        let label = ui.label(translations::text(
            self.locale,
            "Worktree path to release",
        ));
        ui.text_edit_singleline(&mut self.entity)
            .labelled_by(label.id);
        let label = ui.label(translations::text(self.locale, "Worktree ID from the lease receipt"));
        ui.text_edit_singleline(&mut self.release_worktree_id).labelled_by(label.id);
        ui.horizontal_wrapped(|ui| {
            for (title, op) in [
                ("Prune stale worktrees", "worktree_prune"),
                ("Release worktree", "worktree_release"),
            ] {
                let title = translations::text(self.locale, title);
                let ready = if op == "worktree_prune" {
                    !self.repo.trim().is_empty()
                } else {
                    worktree_release_ready(&self.repo, &self.entity, &self.release_worktree_id)
                };
                if ui.add_enabled(ready, egui::Button::new(title)).clicked() {
                    self.confirm(
                        title,
                        request(
                            op,
                            if op == "worktree_release" {
                                json!({"root": self.repo, "id": self.entity.trim(), "worktree_id": self.release_worktree_id.trim(), "confirmed": true})
                            } else {
                                json!({"root": self.repo, "confirmed": true})
                            },
                        ),
                    );
                }
            }
        });
    }
}
