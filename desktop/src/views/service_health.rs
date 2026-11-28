use super::super::*;

impl Desktop {
    pub(super) fn service_health(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Agent storage" {
            ui.small("Inspect persisted agent-state storage through the fixed local operator.");
            let registered = self
                .operator_catalog
                .iter()
                .any(|operation| operation["name"] == AGENT_OPERATIONS[0].1);
            if !registered {
                ui.label("Load the agent storage action catalog before inspection.");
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
            ui.small(
                "Fixed maintenance actions. Destructive actions require explicit confirmation.",
            );
            if !MAINTENANCE_OPERATIONS.iter().all(|(_, name)| {
                self.operator_catalog
                    .iter()
                    .any(|operation| operation["name"] == *name)
            }) {
                ui.label("Load the maintenance action catalog before running these actions.");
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
