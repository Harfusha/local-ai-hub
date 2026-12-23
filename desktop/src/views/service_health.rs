use super::super::*;

#[path = "i18n/service_health.rs"]
mod translations;

impl Desktop {
    pub(super) fn service_health(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Agent storage" {
            theme::card(ui).show(ui, |ui| {
                ui.set_width(ui.available_width());
                theme::section_heading(ui, translations::text(self.locale, "Agent storage"), translations::text(self.locale, "Inspect the persisted state used by agents and their active work."));
                let registered = self.operator_catalog.iter().any(|operation| operation["name"] == AGENT_OPERATIONS[0].1);
                if !registered {
                    theme::empty_state(ui, translations::text(self.locale, "Load the storage inspector"), translations::text(self.locale, "Agent storage inspection is unavailable until its action is present in the loaded catalog."));
                    if theme::primary_button(ui, translations::text(self.locale, "Load agent storage actions")).clicked() {
                        self.refresh(ctx);
                    }
                } else if theme::primary_button(ui, translations::text(self.locale, "Inspect agent storage")).clicked() {
                    self.run_operator_operation(ctx, AGENT_OPERATIONS[0].1, json!({}));
                }
            });
            return;
        }
        if self.current() == "Maintenance" {
            ui.label(egui::RichText::new(translations::text(self.locale,
                "Keep the Hub's stored state and running services in order.")).color(theme::muted(ui)));
            if !MAINTENANCE_OPERATIONS.iter().all(|(_, name)| {
                self.operator_catalog
                    .iter()
                    .any(|operation| operation["name"] == *name)
            }) {
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    theme::empty_state(ui, translations::text(self.locale, "Maintenance catalog needed"), translations::text(self.locale, "One or more maintenance actions are missing from the catalog. Reload it before continuing."));
                    if theme::primary_button(ui, translations::text(self.locale, "Load maintenance actions")).clicked() {
                        self.refresh(ctx);
                    }
                });
                return;
            }
            for &(label, operation) in MAINTENANCE_OPERATIONS {
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.horizontal_wrapped(|ui| {
                        let presentation_color = theme::status_color(ui, Some(true));
                        theme::badge(
                            ui,
                            translations::text(self.locale, "Available"),
                            presentation_color,
                        );
                        ui.label(maintenance_description(self.locale, label));
                    });
                    if ui.button(translations::text(self.locale, label)).clicked() {
                        self.run_operator_operation(ctx, operation, json!({}));
                    }
                });
            }
            return;
        }
        ui.menu_button(
            translations::text(self.locale, "Maintenance actions"),
            |ui| {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "Service maintenance"),
                    translations::text(self.locale, "Choose an operation to review its target."),
                );
                for action in MAINTENANCE {
                    if ui.button(translations::text(self.locale, action)).clicked() {
                        self.confirm(
                            translations::text(self.locale, action),
                            request("maintenance", json!({"action": action, "confirmed": true})),
                        );
                        ui.close();
                    }
                }
            },
        );
    }
}

fn maintenance_description(locale: crate::settings::Locale, label: &str) -> &'static str {
    match label {
        "Clean build/cache files" => return translations::text(locale, "Remove build outputs and cache files. The next build may take longer."),
        "Cleanup agent state and inspect ports" => return translations::text(locale, "Check port usage and clean up stale agent state."),
        "Optimize offline databases" => return translations::text(locale, "Optimize offline databases and check the result in Activity."),
        _ => {}
    }
    let label = label.to_lowercase();
    if label.contains("clean") || label.contains("prune") {
        translations::text(
            locale,
            "Review and remove stored data that is no longer needed.",
        )
    } else if label.contains("restart") {
        translations::text(locale, "Restart the selected Hub service.")
    } else if label.contains("status") || label.contains("inspect") {
        translations::text(
            locale,
            "Read the current state before deciding what to change.",
        )
    } else if label.contains("repair") || label.contains("recover") {
        translations::text(
            locale,
            "Run the Hub's recovery workflow and review its result.",
        )
    } else {
        translations::text(
            locale,
            "Run this registered maintenance workflow and review the result in Activity.",
        )
    }
}
