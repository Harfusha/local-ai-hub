use super::super::*;

impl Desktop {
    pub(super) fn service_health(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Agent storage" {
            ui.heading("Agent storage");
            ui.small("Read persisted agent state through the registered local operator.");
            let registered = self
                .operator_catalog
                .iter()
                .any(|operation| operation["name"] == AGENT_OPERATIONS[0].1);
            if !registered {
                ui.label("Agent storage inspection is unavailable until its action is present in the loaded catalog.");
                if ui.button("Load agent storage actions").clicked() {
                    self.refresh(ctx);
                }
                return;
            }
            if ui.button("Inspect agent storage").clicked() {
                self.run_operator_operation(ctx, AGENT_OPERATIONS[0].1, json!({}));
            }
            return;
        }
        if self.current() == "Maintenance" {
            ui.heading("Maintenance");
            ui.small("Only maintenance actions registered in the loaded operator catalog are available here.");
            if !MAINTENANCE_OPERATIONS.iter().all(|(_, name)| {
                self.operator_catalog
                    .iter()
                    .any(|operation| operation["name"] == *name)
            }) {
                ui.label("One or more maintenance actions are missing from the catalog. Reload it before continuing.");
                if ui.button("Load maintenance actions").clicked() {
                    self.refresh(ctx);
                }
                return;
            }
            ui.horizontal_wrapped(|ui| {
                for &(label, operation) in MAINTENANCE_OPERATIONS {
                    if ui.button(label).clicked() {
                        self.run_operator_operation(ctx, operation, json!({}));
                    }
                }
            });
            return;
        }
        ui.heading("Maintenance actions");
        ui.small("Destructive actions require confirmation.");
        ui.horizontal_wrapped(|ui| {
            for action in MAINTENANCE {
                if ui.button(*action).clicked() {
                    self.confirm(
                        action,
                        request("maintenance", json!({"action": action, "confirmed": true})),
                    );
                }
            }
        });
    }
}
