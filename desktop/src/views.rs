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
        match self.page {
            1 => self.requests(ui, ctx),
            2 => self.tasks(ui, ctx),
            3 => self.coordination(ui, ctx),
            4 => self.projects(ui, ctx),
            5 => self.commands(ui, ctx),
            6 => self.models(ui, ctx),
            7 => self.service_health(ui, ctx),
            8 => self.settings(ui, ctx),
            9 => self.activity(ui, ctx),
            10 => self.transfers(ui, ctx),
            11 => self.knowledge(ui, ctx),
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
