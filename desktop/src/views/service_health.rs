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
            let available = MAINTENANCE_OPERATIONS.iter().filter(|(_, name)| {
                self.operator_catalog
                    .iter()
                    .any(|operation| operation["name"] == *name)
            }).count();
            let total = MAINTENANCE_OPERATIONS.len();
            let color = if available == total { theme::accent(ui) } else { ui.visuals().warn_fg_color };
            ui.horizontal_wrapped(|ui| {
                theme::badge(ui, &format!("{} · {available} / {total}",
                    translations::text(self.locale, "Available")), color);
                if available < total {
                    theme::meter(ui, available as f32 / total as f32, None, 112.0, color);
                }
            });
            ui.add_space(8.0);
            if available != total {
                theme::card(ui).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    theme::empty_state(ui, translations::text(self.locale, "Maintenance catalog needed"), translations::text(self.locale, "One or more maintenance actions are missing from the catalog. Reload it before continuing."));
                    if theme::primary_button(ui, translations::text(self.locale, "Load maintenance actions")).clicked() {
                        self.refresh(ctx);
                    }
                });
                return;
            }
            let columns = if ui.available_width() >= 930.0 { total } else { 1 };
            ui.columns(columns, |cells| {
                for (index, &(label, operation)) in MAINTENANCE_OPERATIONS.iter().enumerate() {
                    let cell = &mut cells[index % columns];
                    theme::card(cell).inner_margin(14).show(cell, |ui| {
                        ui.set_width(ui.available_width());
                        if columns > 1 {
                            ui.set_min_height(108.0);
                        }
                        ui.horizontal(|ui| {
                            let (rect, _) = ui.allocate_exact_size(egui::Vec2::splat(22.0), egui::Sense::hover());
                            let icon = match label {
                                "Clean build/cache files" => 1,
                                "Cleanup agent state and inspect ports" => 5,
                                _ => 6,
                            };
                            theme::icon(ui.painter(), rect, icon, theme::series_color(ui, index));
                            let height = if columns > 1 { 48.0 } else { 34.0 };
                            let action = egui::Button::new(translations::text(self.locale, label))
                                .min_size(egui::vec2(ui.available_width(), height))
                                .wrap();
                            if ui.add(action).clicked() {
                                self.run_operator_operation(ctx, operation, json!({}));
                            }
                        });
                        ui.add_space(4.0);
                        let description = egui::RichText::new(maintenance_description(self.locale, label))
                            .size(13.0).color(theme::muted(ui));
                        ui.add(egui::Label::new(description).wrap());
                    });
                }
            });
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
