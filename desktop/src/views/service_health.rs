use super::super::*;

impl Desktop {
    pub(super) fn service_health(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Agent storage" {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, "Agent storage", "Inspect the persisted state used by agents and their active work.");
                let registered = self.operator_catalog.iter().any(|operation| operation["name"] == AGENT_OPERATIONS[0].1);
                if !registered {
                    theme::empty_state(ui, "Load the storage inspector", "Agent storage inspection is unavailable until its action is present in the loaded catalog.");
                    if ui.button("Load agent storage actions").clicked() {
                        self.refresh(ctx);
                    }
                } else if ui.button("Inspect agent storage").clicked() {
                    self.run_operator_operation(ctx, AGENT_OPERATIONS[0].1, json!({}));
                }
            });
            return;
        }
        if self.current() == "Maintenance" {
            theme::section_heading(
                ui,
                "Maintenance",
                "Keep the Hub's stored state and running services in order.",
            );
            if !MAINTENANCE_OPERATIONS.iter().all(|(_, name)| {
                self.operator_catalog
                    .iter()
                    .any(|operation| operation["name"] == *name)
            }) {
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    theme::empty_state(ui, "Maintenance catalog needed", "One or more maintenance actions are missing from the catalog. Reload it before continuing.");
                    if ui.button("Load maintenance actions").clicked() {
                        self.refresh(ctx);
                    }
                });
                return;
            }
            for &(label, operation) in MAINTENANCE_OPERATIONS {
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.horizontal_wrapped(|ui| {
                        ui.strong(label);
                        let presentation_color = theme::status_color(ui, Some(true));
                        theme::badge(ui, "Available", presentation_color);
                    });
                    ui.small(maintenance_description(label));
                    if ui.button(label).clicked() {
                        self.run_operator_operation(ctx, operation, json!({}));
                    }
                });
            }
            return;
        }
        ui.menu_button("Maintenance actions", |ui| {
            theme::section_heading(
                ui,
                "Service maintenance",
                "Choose an operation to review its target.",
            );
            for action in MAINTENANCE {
                if ui.button(*action).clicked() {
                    self.confirm(
                        action,
                        request("maintenance", json!({"action": action, "confirmed": true})),
                    );
                    ui.close();
                }
            }
        });
    }
}

fn maintenance_description(label: &str) -> &'static str {
    let label = label.to_lowercase();
    if label.contains("clean") || label.contains("prune") {
        "Review and remove stored data that is no longer needed."
    } else if label.contains("restart") {
        "Restart the selected Hub service."
    } else if label.contains("status") || label.contains("inspect") {
        "Read the current state before deciding what to change."
    } else if label.contains("repair") || label.contains("recover") {
        "Run the Hub's recovery workflow and review its result."
    } else {
        "Run this registered maintenance workflow and review the result in Activity."
    }
}
