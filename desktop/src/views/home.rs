use super::super::*;

fn metric(snapshot: Option<&Value>, path: &str) -> String {
    snapshot
        .and_then(|snapshot| snapshot.pointer(path))
        .and_then(Value::as_u64)
        .map(|value| value.to_string())
        .unwrap_or_else(|| "—".into())
}

impl Desktop {
    pub(crate) fn home(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview");
        let check_failed = self.status.starts_with("Status check:");
        let reported_online = self.service.or_else(|| {
            (!check_failed)
                .then(|| snapshot.and_then(|value| value["hub_online"].as_bool()))
                .flatten()
        });
        let checking = self.operations.iter().any(|operation| {
            operation.scope_id == self.scope_id
                && matches!(operation.label.as_str(), "Check service" | "Overview")
        });
        let entry = settings::HubEntryStatus::from_signals(reported_online, checking, check_failed);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.vertical(|ui| {
                    theme::section(ui, "YOUR WORKSPACE");
                    ui.label(
                        egui::RichText::new(if self.repo.is_empty() {
                            "Everything starts with a project"
                        } else {
                            shell::repository_name(&self.repo)
                        })
                        .size(22.0)
                        .strong(),
                    );
                    ui.label(if self.repo.is_empty() {
                        "Choose a repository to plan work, run agents, and build shared knowledge."
                    } else {
                        "Pick up your work, inspect a result, or see what needs attention."
                    });
                });
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(
                        egui::RichText::new(entry.label())
                            .color(theme::status_color(ui, reported_online)),
                    );
                });
            });
            ui.add_space(6.0);
            ui.horizontal_wrapped(|ui| {
                if ui
                    .button(if self.repo.is_empty() {
                        "Choose project…"
                    } else {
                        "Switch project…"
                    })
                    .clicked()
                {
                    self.choose_repository();
                }
                for (label, target) in [
                    ("Open tasks", "Tasks"),
                    ("View plan board", "Plan board"),
                    ("Browse projects", "Projects"),
                ] {
                    if ui.button(label).clicked() {
                        let (page, view) = view_destination(target).unwrap();
                        self.open_destination(ctx, page, view);
                    }
                }
            });
            if reported_online == Some(false) {
                ui.separator();
                ui.label(
                    "The Hub is offline. Start it to load current activity and run local work.",
                );
                ui.horizontal(|ui| {
                    if ui.button("Start Hub").clicked() {
                        self.lifecycle(ctx, "start");
                    }
                    if ui.button("Check installation").clicked() {
                        self.installation_open = true;
                    }
                });
            }
        });
        ui.add_space(10.0);
        let previous_period = self.metrics_period.clone();
        ui.add_enabled_ui(self.can_edit_context(), |ui| {
            egui::ComboBox::from_label("Metrics period")
                .selected_text(if self.metrics_period == "process" {
                    "Since restart"
                } else {
                    "Last 30 days"
                })
                .show_ui(ui, |ui| {
                    ui.selectable_value(
                        &mut self.metrics_period,
                        "process".into(),
                        "Since restart",
                    );
                    ui.selectable_value(&mut self.metrics_period, "window".into(), "Last 30 days");
                });
        });
        if self.metrics_period != previous_period {
            self.clear_response();
            self.refresh(ctx);
        }
        // These are observed values only. Missing counters stay visibly unknown.
        let snapshot = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview");
        let requests = snapshot
            .and_then(|value| value.pointer("/observability/active_request_count"))
            .and_then(Value::as_u64)
            .map(|value| value.to_string())
            .unwrap_or_else(|| "—".into());
        let values = [
            ("ACTIVE REQUESTS", requests, "Active requests"),
            (
                "QUEUED JOBS",
                metric(snapshot, "/scheduler/pending_jobs_total"),
                "Scheduler queue",
            ),
            (
                "RUNNING JOBS",
                metric(snapshot, "/scheduler/inflight_jobs_total"),
                "Scheduler running",
            ),
        ];
        let mut target = None;
        ui.columns(3, |columns| {
            for (ui, (label, value, destination)) in columns.iter_mut().zip(values) {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    theme::section(ui, label);
                    ui.label(egui::RichText::new(value).size(30.0).strong());
                    if ui
                        .button(match destination {
                            "Active requests" => "Active API requests",
                            "Scheduler queue" => "Queued work",
                            _ => "Running work",
                        })
                        .clicked()
                    {
                        target = Some(destination);
                    }
                });
            }
        });
        if let Some(target) = target {
            let (page, view) = view_destination(target).unwrap();
            self.open_destination(ctx, page, view);
            return;
        }
        ui.small("Last loaded Hub observations · — means unavailable, not zero");
        if snapshot.is_some() && reported_online != Some(true) {
            ui.colored_label(ui.visuals().warn_fg_color,
                "These are cached observations. Refresh after the Hub reconnects to see current activity.");
        }
        if snapshot.is_some_and(|value| {
            value["snapshot_stale"] == true || value["snapshot_warming"] == true
        }) {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                "These observations are stale or warming. Refresh before acting on them.",
            );
        }
        ui.add_space(12.0);
        theme::section(ui, "EXPLORE YOUR HUB");
        let mut target = None;
        ui.columns(2, |columns| {
            for (ui, (heading, detail, destinations)) in columns.iter_mut().zip([
                (
                    "Work & knowledge",
                    "Plan, execute, and keep context together.",
                    &[
                        ("Tasks", "Tasks"),
                        ("Plans", "Plans"),
                        ("Knowledge", "Knowledge"),
                        ("Activity", "Activity"),
                    ][..],
                ),
                (
                    "Models & operations",
                    "Understand what is running and why.",
                    &[
                        ("Models", "Models & search"),
                        ("Health", "Runtime health"),
                        ("Recent errors", "Recent errors"),
                        ("Settings", "Settings"),
                    ][..],
                ),
            ]) {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.strong(heading);
                    ui.small(detail);
                    ui.add_space(4.0);
                    ui.horizontal_wrapped(|ui| {
                        for &(label, destination) in destinations {
                            if ui.button(label).clicked() {
                                target = Some(destination);
                            }
                        }
                    });
                });
            }
        });
        if let Some(target) = target {
            let (page, view) = view_destination(target).unwrap();
            self.open_destination(ctx, page, view);
            return;
        }
        if let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview")
        {
            ui.add_space(12.0);
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                egui::CollapsingHeader::new("Health, capacity & telemetry")
                    .default_open(false)
                    .show(ui, |ui| {
                        let open_requests = summary::render(
                            ui,
                            "Overview",
                            snapshot,
                            &mut self.selected_pricing_profile,
                            &mut self.request_period,
                        );
                        summary::render_live_telemetry(
                            ui,
                            &self.live_telemetry_samples,
                            self.auto_probe,
                        );
                        if open_requests {
                            target = Some("Requests");
                        }
                    });
            });
        } else if !checking {
            ui.add_space(10.0);
            ui.small("Refresh to load service health, hardware capacity, and telemetry.");
        }
        ui.add_space(10.0);
        ui.collapsing("All overview destinations", |ui| {
            ui.horizontal_wrapped(|ui| {
                for &(label, destination) in OVERVIEW_DRILLDOWNS {
                    if ui.button(label).clicked() {
                        target = Some(destination);
                    }
                }
            });
            if ui.button("Failed request history").clicked() {
                self.open_failed_request_history(ctx);
            }
        });
        if let Some(target) = target {
            let (page, view) = view_destination(target).unwrap();
            self.open_destination(ctx, page, view);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn home_prefers_fresh_service_status_and_exposes_metrics_period_for_cached_data() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.service = Some(false);
        app.snapshot_view = "Overview".into();
        app.snapshot = Some(json!({"hub_online":true,"observability":{"active_request_count":3}}));
        let context = egui::Context::default();
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| app.home(ui, &context));
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|text| text == "Offline"));
        assert!(labels.iter().any(|text| text == "Metrics period"));
        assert!(labels
            .iter()
            .any(|text| text.starts_with("Last loaded Hub observations")));
        assert!(labels
            .iter()
            .any(|text| text.contains("cached observations")));
        assert!(!labels.iter().any(|text| text == "Online"));
    }

    #[test]
    fn failed_service_check_does_not_reuse_a_cached_online_label() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.service = None;
        app.status = "Status check: connection unavailable".into();
        app.snapshot_view = "Overview".into();
        app.snapshot = Some(json!({"hub_online":true}));
        let context = egui::Context::default();
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| app.home(ui, &context));
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.iter().any(|text| text == "Check failed"));
        assert!(!labels.iter().any(|text| text == "Online"));
    }
}
