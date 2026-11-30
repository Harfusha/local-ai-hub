use super::super::*;

fn metric(snapshot: Option<&Value>, path: &str) -> String {
    snapshot
        .and_then(|snapshot| snapshot.pointer(path))
        .and_then(Value::as_u64)
        .map(|value| value.to_string())
        .unwrap_or_else(|| "—".into())
}

impl Desktop {
    fn continue_working(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let entries = self.draft_inventory();
        if entries.is_empty() {
            return false;
        }
        let can_resume = self.can_navigate();
        let mut resume = None;
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.heading("Continue working");
            ui.small("Unsaved changes stay in this window until you save them.");
            ui.add_space(4.0);
            for (index, entry) in entries.iter().take(3).enumerate() {
                if index > 0 {
                    ui.separator();
                }
                ui.push_id(("home_draft", index), |ui| {
                    ui.horizontal_top(|ui| {
                        let button_width = 82.0;
                        let text_width = (ui.available_width()
                            - button_width
                            - ui.spacing().item_spacing.x)
                            .max(0.0);
                        ui.allocate_ui_with_layout(
                            egui::vec2(text_width, 0.0),
                            egui::Layout::top_down(egui::Align::Min),
                            |ui| {
                                ui.set_width(text_width);
                                ui.add(egui::Label::new(egui::RichText::new(&entry.title).strong()).truncate())
                                    .on_hover_text(&entry.title);
                                let detail = format!("{} · {}", view_label(entry.view), entry.detail);
                                ui.add(egui::Label::new(egui::RichText::new(&detail).small()).truncate())
                                    .on_hover_text(&detail);
                            },
                        );
                        if ui.add_enabled(can_resume, egui::Button::new("Resume")
                            .min_size(egui::vec2(button_width, 30.0)))
                            .on_disabled_hover_text("Close the current confirmation or installation dialog before resuming a draft.")
                            .clicked() {
                            resume = Some(entry.clone());
                        }
                    });
                });
            }
            if entries.len() > 3 {
                ui.add_space(4.0);
                if ui.add_enabled(can_resume, egui::Button::new("Review all drafts")).clicked() {
                    self.shell.drafts_open = true;
                }
            }
        });
        ui.add_space(10.0);
        resume
            .as_ref()
            .is_some_and(|entry| self.resume_draft(ctx, entry))
    }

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
            let title = if self.repo.is_empty() {
                "Your workspace, ready when you are"
            } else {
                shell::repository_name(&self.repo)
            };
            ui.horizontal(|ui| {
                let title_width = (ui.available_width() - 100.0).max(60.0);
                ui.allocate_ui_with_layout(
                    egui::vec2(title_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(title_width);
                        ui.add(
                            egui::Label::new(egui::RichText::new(title).size(22.0).strong())
                                .truncate(),
                        )
                        .on_hover_text(if self.repo.is_empty() {
                            title
                        } else {
                            &self.repo
                        });
                    },
                );
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    theme::badge(ui, entry.label(), theme::status_color(ui, reported_online));
                });
            });
            ui.add(
                egui::Label::new(if self.repo.is_empty() {
                    "Choose a repository to plan work, run agents, and build shared knowledge."
                } else {
                    "Your projects, active work and local models in one place."
                })
                .wrap(),
            );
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
        if self.continue_working(ui, ctx) {
            return;
        }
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
        let metric_columns = if ui.available_width() < 450.0 { 1 } else { 3 };
        ui.columns(metric_columns, |columns| {
            for (index, (label, value, destination)) in values.into_iter().enumerate() {
                let ui = &mut columns[index % metric_columns];
                if index >= metric_columns {
                    ui.add_space(8.0);
                }
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal(|ui| {
                        let (rect, _) =
                            ui.allocate_exact_size(egui::vec2(6.0, 6.0), egui::Sense::hover());
                        ui.painter()
                            .circle_filled(rect.center(), 3.0, theme::accent(ui));
                        theme::section(ui, label);
                    });
                    ui.add(
                        egui::Label::new(egui::RichText::new(&value).size(30.0).strong())
                            .truncate(),
                    )
                    .on_hover_text(&value);
                    if ui
                        .add(
                            egui::Button::new(match destination {
                                "Active requests" => "Active API requests",
                                "Scheduler queue" => "Queued work",
                                _ => "Running work",
                            })
                            .wrap(),
                        )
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
        if let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Overview")
        {
            ui.add_space(18.0);
            summary::render_live_telemetry(ui, &self.live_telemetry_samples, self.auto_probe);
            if summary::render(
                ui,
                "Overview",
                snapshot,
                &mut self.selected_pricing_profile,
                &mut self.request_period,
            ) {
                target = Some("Requests");
            }
        } else if !checking {
            ui.add_space(14.0);
            theme::empty_state(
                ui,
                "Connect to see your Hub",
                "Refresh to load service health, hardware capacity and activity.",
            );
        }
        ui.add_space(18.0);
        theme::section_heading(
            ui,
            "Jump back in",
            "Everything you need to plan, run and understand your work.",
        );
        let quick_columns = if ui.available_width() < 560.0 { 1 } else { 2 };
        ui.columns(quick_columns, |columns| {
            for (index, (heading, detail, icon, destinations)) in [
                (
                    "Work & knowledge",
                    "Plans, tasks and shared context",
                    2,
                    &[
                        ("Tasks", "Tasks"),
                        ("Plans", "Plans"),
                        ("Knowledge", "Knowledge"),
                        ("Activity", "Activity"),
                    ][..],
                ),
                (
                    "Models & operations",
                    "Your local runtime at a glance",
                    4,
                    &[
                        ("Models", "Models & search"),
                        ("Health", "Runtime health"),
                        ("Recent errors", "Recent errors"),
                        ("Settings", "Settings"),
                    ][..],
                ),
            ]
            .into_iter()
            .enumerate()
            {
                let ui = &mut columns[index % quick_columns];
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal(|ui| {
                        let (rect, _) =
                            ui.allocate_exact_size(egui::vec2(20.0, 20.0), egui::Sense::hover());
                        theme::icon(ui.painter(), rect, icon, theme::accent(ui));
                        ui.strong(heading);
                    });
                    ui.small(detail);
                    ui.horizontal_wrapped(|ui| {
                        for &(label, destination) in destinations {
                            if ui.button(label).clicked() {
                                target = Some(destination);
                            }
                        }
                    });
                });
                ui.add_space(8.0);
            }
        });
        ui.add_space(10.0);
        ui.menu_button("More overview destinations", |ui| {
            for &(label, destination) in OVERVIEW_DRILLDOWNS {
                if ui.button(label).clicked() {
                    target = Some(destination);
                    ui.close();
                }
            }
            if ui.button("Failed request history").clicked() {
                self.open_failed_request_history(ctx);
                ui.close();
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

    fn edited_plan(plan_id: &str, title: &str) -> PlanDraft {
        let observed = json!({
            "success":true, "file_revision":"reviewed-plan-revision",
            "plan":{"id":plan_id, "title":"Desktop redesign", "description":"Improve daily work",
                "tasks":{"task_ui":{"title":"Review the layout", "description":"Preserve useful context",
                    "acceptance_criteria":["Drafts can be resumed without losing edits"]}}}
        });
        let mut draft = PlanDraft::from_response(&observed, plan_id, "task_ui").unwrap();
        draft.edited.insert("title".into(), json!(title));
        draft
    }

    fn click_button(
        context: &egui::Context,
        bounds: egui::accesskit::Rect,
        screen_rect: egui::Rect,
        mut render: impl FnMut(&mut egui::Ui),
    ) {
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                context,
                egui::RawInput {
                    screen_rect: Some(screen_rect),
                    events: vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| render(ui),
            );
        }
    }

    #[test]
    fn home_resumes_a_real_cached_plan_draft_at_both_window_sizes() {
        for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.repo = "/fixture-repository".into();
            let (page, view) = view_destination("Plans").unwrap();
            app.navigate(page, view);
            let draft = edited_plan("plan_desktop", "Finish the native task editor");
            let expected_patch = draft.patch();
            app.entity = draft.plan_id.clone();
            app.plan_task = draft.task_id.clone();
            app.revision = draft.revision.clone();
            app.plan_draft = Some(draft);
            let (page, view) = view_destination("Overview").unwrap();
            app.navigate(page, view);
            assert!(
                app.plan_draft.is_none(),
                "The draft should be retained in the Plans cache"
            );

            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let screen_rect = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(screen_rect),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let text: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(text.contains(&"Continue working"));
            assert!(text.contains(&"Finish the native task editor"));
            assert!(text.contains(&"Unsaved changes stay in this window until you save them."));
            assert!(!text.contains(&"Review all drafts"));
            let resume: Vec<_> = update
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some("Resume")
                })
                .map(|(_, node)| node.bounds().unwrap())
                .collect();
            assert_eq!(resume.len(), 1);
            assert!(
                resume[0].x1 <= f64::from(size.x) && resume[0].y1 <= f64::from(size.y),
                "The first Resume action must remain visible at {size:?}: {:?}",
                resume[0]
            );
            click_button(&context, resume[0], screen_rect, |ui| app.render_ui(ui));

            assert_eq!(app.current(), "Plans");
            assert_eq!(app.entity, "plan_desktop");
            assert_eq!(app.plan_task, "task_ui");
            let restored = app.plan_draft.as_ref().unwrap();
            assert_eq!(restored.patch(), expected_patch);
            assert_eq!(restored.revision, "reviewed-plan-revision");
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn continue_working_shows_three_real_drafts_and_opens_the_full_inventory() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        for index in 1..=4 {
            app.parked_plan_drafts.push_back(edited_plan(
                &format!("plan_{index}"),
                &format!("Draft work item {index}"),
            ));
        }
        let inventory = app.draft_inventory();
        assert_eq!(inventory.len(), 4);
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let screen_rect = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 500.0));
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(screen_rect),
                ..Default::default()
            },
            |ui| {
                assert!(!app.continue_working(ui, &context));
            },
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let text: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert_eq!(text.iter().filter(|&&label| label == "Resume").count(), 3);
        for entry in inventory.iter().take(3) {
            assert!(text.contains(&entry.title.as_str()));
        }
        assert!(!text.contains(&inventory[3].title.as_str()));
        let review = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Review all drafts"))
                .then(|| node.bounds().unwrap())
            })
            .unwrap();
        click_button(&context, review, screen_rect, |ui| {
            app.continue_working(ui, &context);
        });
        assert!(app.shell.drafts_open);
        assert_eq!(app.draft_inventory().len(), 4);
        assert!(app.operations.is_empty());
    }

    #[test]
    fn clean_plan_data_does_not_create_continue_working_activity() {
        let mut app = Desktop::new();
        let mut draft = edited_plan("plan_desktop", "Already saved title");
        draft.edited = draft.original.clone();
        app.parked_plan_drafts.push_back(draft);
        assert!(app.draft_inventory().is_empty());
        let context = egui::Context::default();
        context.enable_accesskit();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            assert!(!app.continue_working(ui, &context));
        });
        let update = output.platform_output.accesskit_update.unwrap();
        assert!(!update.nodes.iter().any(|(_, node)| {
            matches!(
                node.label().or_else(|| node.value()),
                Some("Continue working" | "Resume" | "Review all drafts")
            )
        }));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn home_cards_keep_long_project_names_and_large_observed_metrics_inside_the_window() {
        for (width, height) in [(800.0, 500.0), (1200.0, 760.0)] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            let project_name = "a-very-long-project-name-".repeat(10);
            app.repo = format!("/fixture/{project_name}");
            app.service = Some(true);
            app.snapshot_view = "Overview".into();
            app.snapshot = Some(json!({
                "hub_online":true,
                "observability":{"active_request_count":u64::MAX},
                "scheduler":{"pending_jobs_total":u64::MAX,"inflight_jobs_total":u64::MAX}
            }));
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, height),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let value = u64::MAX.to_string();
            let mut inspected = 0;
            let mut workspace = None;
            let mut status = None;
            for (_, node) in &update.nodes {
                if node.label().or_else(|| node.value()).is_some_and(|label| {
                    label == project_name
                        || label == value
                        || label == "Online"
                        || matches!(
                            label,
                            "Active API requests" | "Queued work" | "Running work"
                        )
                }) {
                    let bounds = node.bounds().unwrap();
                    assert!(
                        bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                        "Home content overflows {width}×{height}: {:?} at {bounds:?}",
                        node.label().or_else(|| node.value())
                    );
                    inspected += 1;
                    if node.value() == Some(project_name.as_str()) {
                        workspace = Some(bounds);
                    }
                    if node.value() == Some("Online") {
                        status = Some(bounds);
                    }
                }
            }
            assert!(
                inspected >= 8,
                "All Home metrics and workspace labels must be rendered: {:?}",
                update
                    .nodes
                    .iter()
                    .filter_map(|(_, node)| node.label())
                    .collect::<Vec<_>>()
            );
            let (workspace, status) = workspace.zip(status).unwrap();
            assert!(
                workspace.x1 <= status.x0
                    || status.x1 <= workspace.x0
                    || workspace.y1 <= status.y0
                    || status.y1 <= workspace.y0,
                "Project title overlaps Hub status: {workspace:?}, {status:?}"
            );
            assert!(app.operations.is_empty());
        }
    }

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
