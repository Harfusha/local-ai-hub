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
        if self.current() == "Overview" {
            ui.heading("Workload drilldown");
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
        ui.label("Worktree path (release); repository root above");
        ui.text_edit_singleline(&mut self.entity);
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
