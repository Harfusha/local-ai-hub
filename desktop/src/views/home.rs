use super::super::*;

#[path = "i18n/home.rs"]
mod translations;

#[path = "home_global.rs"]
mod global;

fn metric(snapshot: Option<&Value>, path: &str) -> String {
    snapshot
        .filter(|snapshot| snapshot["success"] != false)
        .and_then(|snapshot| snapshot.pointer(path))
        .and_then(Value::as_u64)
        .map(|value| value.to_string())
        .unwrap_or_else(|| "—".into())
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum HomePrimaryAction {
    Resume,
    ChooseProject,
    StartHub,
    CheckConnection,
    OpenTasks,
}

#[derive(Clone, Copy)]
struct HomeConnection {
    status: settings::HubEntryStatus,
    online: Option<bool>,
    checking: bool,
}

impl HomePrimaryAction {
    fn label(self, locale: settings::Locale) -> &'static str {
        translations::text(
            locale,
            match self {
                Self::Resume => "Continue draft",
                Self::ChooseProject => "Choose project",
                Self::StartHub => "Start Hub",
                Self::CheckConnection => "Check connection",
                Self::OpenTasks => "Open tasks",
            },
        )
    }
}

fn home_primary_action(
    status: settings::HubEntryStatus,
    has_project: bool,
    has_draft: bool,
) -> HomePrimaryAction {
    if has_draft {
        HomePrimaryAction::Resume
    } else if status == settings::HubEntryStatus::Offline {
        HomePrimaryAction::StartHub
    } else if matches!(
        status,
        settings::HubEntryStatus::Unknown | settings::HubEntryStatus::Error
    ) {
        HomePrimaryAction::CheckConnection
    } else if !has_project {
        HomePrimaryAction::ChooseProject
    } else {
        HomePrimaryAction::OpenTasks
    }
}

fn home_heading(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    title: &str,
    subtitle: &str,
    root: &str,
    connection: HomeConnection,
) {
    ui.add(egui::Label::new(theme::title(title, 28.0)).truncate())
        .on_hover_text(if root.is_empty() { title } else { root });
    ui.horizontal_wrapped(|ui| {
        let color = match connection.status {
            settings::HubEntryStatus::Error => ui.visuals().error_fg_color,
            settings::HubEntryStatus::Checking => theme::accent(ui),
            _ => theme::status_color(ui, connection.online),
        };
        theme::badge(
            ui,
            translations::text(locale, connection.status.label()),
            color,
        );
        if connection.checking {
            ui.spinner();
        }
    });
    ui.add(egui::Label::new(egui::RichText::new(subtitle).color(theme::muted(ui))).wrap());
}

fn home_action_card(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    title: &'static str,
    detail: &'static str,
    action: &'static str,
    icon: usize,
) -> bool {
    let frame = theme::card(ui).inner_margin(15).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 6.0;
        ui.horizontal(|ui| {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(34.0, 34.0), egui::Sense::hover());
            ui.painter()
                .rect_filled(rect, 9.0, ui.visuals().selection.bg_fill);
            theme::icon(ui.painter(), rect.shrink(7.0), icon, theme::accent(ui));
            ui.add(egui::Label::new(theme::title(translations::text(locale, title), 16.0)).wrap());
        });
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(locale, detail))
                    .size(12.0)
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
        ui.horizontal(|ui| {
            ui.label(
                egui::RichText::new(translations::text(locale, action))
                    .size(12.0)
                    .color(theme::accent(ui)),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                ui.label(egui::RichText::new("›").size(18.0).color(theme::accent(ui)));
            });
        });
    });
    let response = ui
        .interact(
            frame.response.rect,
            ui.make_persistent_id(("home_tool_card", action)),
            egui::Sense::click(),
        )
        .on_hover_cursor(egui::CursorIcon::PointingHand);
    response.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::Button,
            ui.is_enabled(),
            translations::text(locale, action),
        )
    });
    if response.hovered() || response.has_focus() {
        ui.painter().rect_stroke(
            frame.response.rect,
            12.0,
            egui::Stroke::new(1.5, theme::accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    response.clicked()
}

fn home_metric_link(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    label: &'static str,
    value: &str,
    action: &'static str,
) -> bool {
    let frame = egui::Frame::new()
        .inner_margin(egui::Margin::symmetric(4, 6))
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.small(translations::text(locale, label));
            ui.add(egui::Label::new(theme::title(value, 27.0)).truncate())
                .on_hover_text(value);
        });
    let response = ui
        .interact(
            frame.response.rect,
            ui.make_persistent_id(("home_metric", action)),
            egui::Sense::click(),
        )
        .on_hover_cursor(egui::CursorIcon::PointingHand)
        .on_hover_text(format!(
            "{} {} · {value}",
            translations::text(locale, "Open"),
            translations::text(locale, action)
        ));
    response.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::Button,
            ui.is_enabled(),
            translations::text(locale, action),
        )
    });
    if response.hovered() || response.has_focus() {
        ui.painter().rect_stroke(
            frame.response.rect,
            6.0,
            egui::Stroke::new(1.0, theme::accent(ui)),
            egui::StrokeKind::Inside,
        );
    }
    response.clicked()
}

fn home_latency_values(samples: &[summary::LiveTelemetrySample]) -> Vec<Option<f64>> {
    samples
        .iter()
        .map(|sample| {
            sample
                .p95_ms
                .filter(|value| value.is_finite() && *value >= 0.0)
        })
        .collect()
}

fn home_latency_chart(
    ui: &mut egui::Ui,
    locale: settings::Locale,
    samples: &[summary::LiveTelemetrySample],
    sampling: bool,
) {
    let values = home_latency_values(samples);
    let latest = values.last().copied().flatten();
    ui.horizontal_wrapped(|ui| {
        ui.label(theme::title(
            translations::text(locale, "Response time"),
            13.0,
        ));
        ui.small(translations::text(locale, "p95 latency"))
            .on_hover_text(translations::text(
                locale,
                "95% of requests finished within this time.",
            ));
        if let Some(value) = latest {
            ui.label(theme::title(format!("{value:.0} ms"), 13.0));
        }
    });
    if values.iter().all(Option::is_none) {
        ui.add(egui::Label::new(egui::RichText::new(translations::text(locale, "No response-time samples yet.")).size(12.0).color(theme::muted(ui))).wrap())
            .on_hover_text(translations::text(locale, "Latency appears after requests are recorded. An unavailable measurement is not a zero response time."));
        return;
    }
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(ui.available_width().max(1.0), 62.0),
        egui::Sense::hover(),
    );
    ui.painter()
        .rect_filled(rect, 6.0, ui.visuals().faint_bg_color);
    let plot = rect.shrink2(egui::vec2(10.0, 8.0));
    let line = egui::Stroke::new(1.0, ui.visuals().window_stroke.color.gamma_multiply(0.6));
    for fraction in [0.0, 0.5, 1.0] {
        let y = plot.bottom() - plot.height() * fraction;
        ui.painter().line_segment(
            [egui::pos2(plot.left(), y), egui::pos2(plot.right(), y)],
            line,
        );
    }
    let max = values.iter().flatten().copied().fold(1.0, f64::max);
    let denominator = values.len().saturating_sub(1).max(1) as f32;
    let points: Vec<_> = values
        .iter()
        .enumerate()
        .map(|(index, value)| {
            value.map(|value| {
                egui::pos2(
                    plot.left() + plot.width() * index as f32 / denominator,
                    plot.bottom() - (value / max) as f32 * plot.height(),
                )
            })
        })
        .collect();
    let color = theme::accent(ui);
    for pair in points.windows(2) {
        if let [Some(from), Some(to)] = pair {
            ui.painter()
                .line_segment([*from, *to], egui::Stroke::new(2.0, color));
        }
    }
    for point in points.iter().flatten() {
        ui.painter().circle_filled(*point, 2.2, color);
    }
    if let Some(pointer) = response.hover_pos() {
        let index = (((pointer.x - plot.left()) / plot.width().max(1.0)).clamp(0.0, 1.0)
            * denominator)
            .round() as usize;
        response.on_hover_text(match values.get(index).copied().flatten() {
            Some(value) => format!(
                "{} {} · p95 {value:.1} ms",
                translations::text(locale, "Observation"),
                index + 1
            ),
            None => {
                translations::text(locale, "No latency measurement for this observation").into()
            }
        });
    }
    ui.small(if sampling {
        translations::text(
            locale,
            "Updates while this window is focused · current session",
        )
    } else {
        translations::text(locale, "Sampling paused · current session observations")
    });
}

impl Desktop {
    fn home_projects_summary(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        show_request_history: bool,
    ) -> bool {
        let inventory = self.home_projects_inventory();
        let pending = self.home_projects_pending();
        let mut browse = false;
        let mut requests = false;
        theme::card(ui).inner_margin(10).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(theme::title(
                    translations::text(self.locale, "Project overview"),
                    17.0,
                ));
                browse = ui
                    .add_enabled(
                        self.can_navigate(),
                        egui::Button::new(translations::text(self.locale, "Browse projects")),
                    )
                    .clicked();
                if show_request_history {
                    requests = ui
                        .add_enabled(
                            self.can_navigate(),
                            egui::Button::new(translations::text(self.locale, "View all requests"))
                                .frame(false),
                        )
                        .clicked();
                }
            });
            let rows = inventory.and_then(|(value, _)| value["projects"].as_array());
            let Some(rows) = rows else {
                let overview = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Overview");
                if global::project_overview_totals(ui, self.locale, overview) {
                    if pending {
                        ui.small(translations::text(
                            self.locale,
                            "Loading project inventory…",
                        ));
                    }
                } else if pending {
                    ui.horizontal(|ui| {
                        ui.spinner();
                        ui.label(translations::text(
                            self.locale,
                            "Loading project inventory…",
                        ));
                    });
                } else {
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(translations::text(
                                self.locale,
                                "Project inventory unavailable. Browse projects to load it.",
                            ))
                            .color(theme::muted(ui)),
                        )
                        .wrap(),
                    );
                }
                return;
            };
            if inventory.is_some_and(|(_, age)| age >= std::time::Duration::from_secs(30)) {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    translations::text(
                        self.locale,
                        "Cached project data. Refresh the Projects page to update it.",
                    ),
                );
            }
            if rows.is_empty() {
                ui.add_space(6.0);
                ui.label(translations::text(
                    self.locale,
                    "No project folders are registered yet.",
                ));
                ui.small(translations::text(
                    self.locale,
                    "Choose a folder in Projects to register it and begin indexing.",
                ));
                return;
            }
            let groups = records::group_project_rows(rows.clone(), true);
            let active = groups
                .iter()
                .filter(|group| {
                    group.iter().any(|project| {
                        matches!(
                            records::project_state(project),
                            "running" | "queued" | "waiting"
                        )
                    })
                })
                .count();
            let attention = groups
                .iter()
                .filter(|group| {
                    group.iter().any(|project| {
                        matches!(
                            records::project_state(project),
                            "missing" | "error" | "degraded" | "unavailable" | "paused" | "unknown"
                        )
                    })
                })
                .count();
            let worktrees = rows
                .iter()
                .filter(|project| project["is_worktree"] == true)
                .count();
            let summary = [
                ("Project groups", groups.len()),
                ("Registered folders", rows.len()),
                ("Worktrees", worktrees),
                ("Groups with indexing work", active),
                ("Groups needing attention", attention),
            ]
            .map(|(label, value)| format!("{} {value}", translations::text(self.locale, label)))
            .join(" · ");
            ui.add(egui::Label::new(egui::RichText::new(summary).size(12.0)).wrap());
        });
        if requests {
            self.open_home_request_history(ctx);
        } else if browse {
            if let Some((page, view)) = view_destination("Projects") {
                self.open_destination(ctx, page, view);
            }
        }
        browse || requests
    }

    fn continue_working(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let entries = self.draft_inventory();
        if entries.is_empty() {
            return false;
        }
        let can_resume = self.can_navigate();
        let mut resume = None;
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(translations::text(self.locale, "Continue working"), 18.0));
            ui.small(translations::text(self.locale, "Unsaved changes stay in this window until you save them."));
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
                                ui.add(egui::Label::new(theme::title(&entry.title, 14.0)).truncate())
                                    .on_hover_text(&entry.title);
                                let detail = format!("{} · {}", translations::text(self.locale, view_label(entry.view)), entry.detail);
                                ui.add(egui::Label::new(egui::RichText::new(&detail).small()).truncate())
                                    .on_hover_text(&detail);
                            },
                        );
                        if ui.add_enabled(can_resume, egui::Button::new(translations::text(self.locale, "Resume"))
                            .min_size(egui::vec2(button_width, 30.0)))
                            .on_disabled_hover_text(translations::text(self.locale, "Close the current confirmation or installation dialog before resuming a draft."))
                            .clicked() {
                            resume = Some(entry.clone());
                        }
                    });
                });
            }
            if entries.len() > 3 {
                ui.add_space(4.0);
                if ui.add_enabled(can_resume, egui::Button::new(translations::text(self.locale, "Review all drafts"))).clicked() {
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
        let insight_id = egui::Id::unique(("home_insights", self.scope_id));
        let insights = ctx
            .data(|data| data.get_temp::<bool>(insight_id))
            .unwrap_or(false);
        if insights {
            ui.horizontal_wrapped(|ui| {
                if theme::quiet_button(ui, translations::text(self.locale, "Back to overview"))
                    .clicked()
                {
                    ctx.data_mut(|data| data.insert_temp(insight_id, false));
                }
                ui.label(theme::title(
                    translations::text(self.locale, "Performance & health"),
                    23.0,
                ));
            });
            self.home_metrics_period(ui, ctx);
            if let Some(snapshot) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Overview")
            {
                summary::render_live_telemetry(
                    ui,
                    &self.live_telemetry_samples,
                    self.auto_probe,
                    self.locale,
                );
                if summary::render(
                    ui,
                    "Overview",
                    snapshot,
                    &mut self.selected_pricing_profile,
                    &mut self.request_period,
                    self.locale,
                ) {
                    let (page, view) = view_destination("Requests").unwrap();
                    self.open_destination(ctx, page, view);
                }
            } else {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "No observations yet"),
                    translations::text(
                        self.locale,
                        "Refresh to load health, capacity and performance from the Hub.",
                    ),
                );
            }
            return;
        }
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
        let connection = HomeConnection {
            status: entry,
            online: reported_online,
            checking,
        };
        let drafts = self.draft_inventory();
        let primary = home_primary_action(entry, !self.repo.is_empty(), !drafts.is_empty());
        let title = if self.repo.is_empty() {
            translations::text(self.locale, "All projects").to_owned()
        } else {
            shell::repository_name(&self.repo).to_owned()
        };
        let subtitle = translations::text(
            self.locale,
            match primary {
                HomePrimaryAction::Resume => {
                    "Continue where you left off. Your draft is still open."
                }
                HomePrimaryAction::StartHub => {
                    "Start the local Hub to load project data and run operations."
                }
                HomePrimaryAction::ChooseProject => "Choose a project to open its tasks and plans.",
                HomePrimaryAction::CheckConnection => {
                    "Check the connection to load current project data."
                }
                HomePrimaryAction::OpenTasks => "Open project tasks or choose a workspace below.",
            },
        );
        let can_act = if matches!(
            primary,
            HomePrimaryAction::Resume | HomePrimaryAction::ChooseProject
        ) {
            self.can_navigate()
        } else {
            self.can_edit_context()
        };
        let mut primary_clicked = false;
        let wide = ui.available_width() >= 680.0;
        if wide {
            ui.horizontal_top(|ui| {
                let text_width = (ui.available_width() - 176.0).max(0.0);
                ui.allocate_ui_with_layout(
                    egui::vec2(text_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(text_width);
                        home_heading(ui, self.locale, &title, subtitle, &self.repo, connection);
                    },
                );
                ui.vertical(|ui| {
                    ui.add_space(17.0);
                    primary_clicked = ui
                        .add_enabled_ui(can_act, |ui| {
                            theme::primary_button(ui, primary.label(self.locale))
                        })
                        .inner
                        .clicked();
                });
            });
        } else {
            home_heading(ui, self.locale, &title, subtitle, &self.repo, connection);
            ui.add_space(3.0);
            primary_clicked = ui
                .add_enabled_ui(can_act, |ui| {
                    theme::primary_button(ui, primary.label(self.locale))
                })
                .inner
                .clicked();
        }
        if primary_clicked {
            match primary {
                HomePrimaryAction::Resume => {
                    if let Some(draft) = drafts.first() {
                        if self.resume_draft(ctx, draft) {
                            return;
                        }
                    }
                }
                HomePrimaryAction::ChooseProject => {
                    self.choose_repository();
                    return;
                }
                HomePrimaryAction::StartHub => self.lifecycle(ctx, "start"),
                HomePrimaryAction::CheckConnection => {
                    self.submit(ctx, "Check service".into(), request("probe", json!({})))
                }
                HomePrimaryAction::OpenTasks => {
                    let (page, view) = view_destination("Tasks").unwrap();
                    self.open_destination(ctx, page, view);
                    return;
                }
            }
        }
        ui.add_space(16.0);
        if self.continue_working(ui, ctx) {
            return;
        }
        if self.repo.is_empty() {
            if self.home_projects_summary(ui, ctx, primary == HomePrimaryAction::ChooseProject) {
                return;
            }
            ui.add_space(10.0);
            self.home_global_overview(ui, ctx, connection, insight_id);
            return;
        }
        let mut target = None;
        if ui.available_width() >= 820.0 {
            let spacing = 18.0;
            let available = ui.available_width();
            let tools_width = (available - spacing) * 0.56;
            let health_width = available - spacing - tools_width;
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = spacing;
                ui.allocate_ui_with_layout(
                    egui::vec2(tools_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(tools_width);
                        target = self.home_project_tools(ui);
                    },
                );
                ui.allocate_ui_with_layout(
                    egui::vec2(health_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(health_width);
                        target = self
                            .home_health_card(ui, ctx, connection, primary, insight_id)
                            .or(target);
                    },
                );
            });
        } else {
            target = self.home_project_tools(ui);
            ui.add_space(14.0);
            target = self
                .home_health_card(ui, ctx, connection, primary, insight_id)
                .or(target);
        }
        ui.add_space(14.0);
        target = self.home_monitoring_shortcuts(ui).or(target);
        if let Some(destination) = target {
            let (page, view) = view_destination(destination).unwrap();
            self.open_destination(ctx, page, view);
        }
    }

    fn home_monitoring_shortcuts(&mut self, ui: &mut egui::Ui) -> Option<&'static str> {
        let mut target = None;
        theme::card(ui).inner_margin(14).show(ui, |ui| {
            theme::section_heading(
                ui,
                translations::text(self.locale, "Monitor & troubleshoot"),
                translations::text(
                    self.locale,
                    "Follow current work or go straight to the evidence.",
                ),
            );
            let columns = if ui.available_width() >= 760.0 {
                4
            } else if ui.available_width() >= 420.0 {
                2
            } else {
                1
            };
            for row in [
                ("Live requests", "See what is running", "Active requests"),
                (
                    "Request traces",
                    "Input, output and thinking",
                    "Trace index",
                ),
                (
                    "Service logs",
                    "Search errors and live logs",
                    "Service health",
                ),
                (
                    "Changes & commits",
                    "Review your repository changes",
                    "Changes & commits",
                ),
            ]
            .chunks(columns)
            {
                ui.columns(row.len(), |uis| {
                    for (ui, (label, detail, destination)) in uis.iter_mut().zip(row) {
                        let label = translations::text(self.locale, label);
                        let response = ui.add_sized(
                            [ui.available_width(), 32.0],
                            egui::Button::new("")
                                .left_text(theme::title(label, 13.0).color(theme::accent(ui)))
                                .right_text("›")
                                .frame_when_inactive(false),
                        );
                        response.widget_info(|| {
                            egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), label)
                        });
                        if response.clicked() {
                            target = Some(*destination);
                        }
                        ui.add(
                            egui::Label::new(
                                egui::RichText::new(translations::text(self.locale, detail))
                                    .size(11.0)
                                    .color(theme::muted(ui)),
                            )
                            .wrap(),
                        );
                    }
                });
                ui.add_space(4.0);
            }
            ui.add_space(8.0);
            for (heading, show_jobs) in
                [("Jobs and queues", true), ("Usage and diagnostics", false)]
            {
                ui.label(theme::title(translations::text(self.locale, heading), 14.0));
                ui.horizontal_wrapped(|ui| {
                    for &(label, destination) in OVERVIEW_DRILLDOWNS {
                        let is_job = matches!(
                            destination,
                            "Scheduler queue" | "Scheduler running" | "Async jobs" | "Work orders"
                        );
                        if is_job != show_jobs || destination == "Active requests" {
                            continue;
                        }
                        if theme::quiet_button(ui, translations::text(self.locale, label)).clicked()
                        {
                            target = Some(destination);
                        }
                    }
                    if !show_jobs {
                        if theme::quiet_button(ui, translations::text(self.locale, "Recent errors"))
                            .clicked()
                        {
                            target = Some("Recent errors");
                        }
                        if theme::quiet_button(
                            ui,
                            translations::text(self.locale, "Failed request history"),
                        )
                        .clicked()
                        {
                            self.open_failed_request_history(ui.ctx());
                        }
                    }
                });
            }
        });
        target
    }

    fn home_project_tools(&mut self, ui: &mut egui::Ui) -> Option<&'static str> {
        let mut target = None;
        ui.label(theme::title(
            translations::text(self.locale, "Workspaces"),
            19.0,
        ));
        ui.add_space(7.0);
        let columns = if ui.available_width() >= 470.0 { 2 } else { 1 };
        ui.columns(columns, |uis| {
            for (index, (title, detail, action, destination, icon)) in [
                (
                    "Plan board",
                    "See next steps and blockers.",
                    "View plan board",
                    "Plan board",
                    2,
                ),
                (
                    "Project knowledge",
                    "Find notes and decisions.",
                    "Open knowledge",
                    "Knowledge",
                    3,
                ),
                (
                    "Recent activity",
                    "Review recent runs.",
                    "Open activity",
                    "Activity",
                    0,
                ),
                (
                    "Models",
                    "Find models and routes.",
                    "Explore models",
                    "Models & search",
                    4,
                ),
            ]
            .into_iter()
            .enumerate()
            {
                let ui = &mut uis[index % columns];
                if home_action_card(ui, self.locale, title, detail, action, icon) {
                    target = Some(destination);
                }
                ui.add_space(8.0);
            }
        });
        ui.add_space(5.0);
        ui.horizontal_wrapped(|ui| {
            for (label, destination) in [
                ("Browse projects", "Projects"),
                ("Open tasks", "Tasks"),
                ("Plans", "Plans"),
                ("Settings", "Settings"),
            ] {
                if theme::quiet_button(ui, translations::text(self.locale, label)).clicked() {
                    target = Some(destination);
                }
            }
        });
        target
    }

    fn home_health_card(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        connection: HomeConnection,
        primary: HomePrimaryAction,
        insight_id: egui::Id,
    ) -> Option<&'static str> {
        let HomeConnection {
            online: reported_online,
            checking,
            ..
        } = connection;
        let mut target = None;
        theme::card(ui).inner_margin(16).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(translations::text(self.locale, "At a glance"), 17.0));
            let snapshot = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Overview");
            if let Some(profile) = snapshot.and_then(|value| value["hardware_profile"].as_str()) {
                ui.small(format!("{}: {profile}", translations::text(self.locale, "Hardware profile")));
            }
            if let Some(snapshot) = snapshot {
                let (health, notes) = summary::health(snapshot, self.locale);
                if health == "Attention" {
                    ui.horizontal_wrapped(|ui| {
                        theme::badge(ui, translations::text(self.locale, "Needs attention"), ui.visuals().warn_fg_color);
                        if ui.small_button(translations::text(self.locale, "Inspect health")).clicked() { target = Some("Runtime health"); }
                    });
                    for note in notes.iter().take(3) {
                        ui.add(egui::Label::new(egui::RichText::new(note).size(12.0).color(ui.visuals().warn_fg_color)).wrap());
                    }
                    if notes.len() > 3 { ui.small(format!("{} {}", notes.len() - 3, translations::text(self.locale, "more observations in health"))); }
                }
            }
            self.home_metrics_period(ui, ctx);
            let snapshot = self.snapshot.as_ref().filter(|_| self.snapshot_view == "Overview");
            let values = [
                ("Active requests", metric(snapshot, "/observability/active_request_count"), "Active API requests", "Active requests"),
                ("Queued jobs", metric(snapshot, "/scheduler/pending_jobs_total"), "Queued work", "Scheduler queue"),
                ("Running jobs", metric(snapshot, "/scheduler/inflight"), "Running work", "Scheduler running"),
            ];
            let missing_count = values.iter().any(|(_, value, _, _)| value == "—");
            ui.add_space(6.0);
            let count = if ui.available_width() >= 300.0 { 3 } else { 1 };
            ui.columns(count, |columns| {
                for (index, (label, value, action, destination)) in values.into_iter().enumerate() {
                    let ui = &mut columns[index % count];
                    if home_metric_link(ui, self.locale, label, &value, action) { target = Some(destination); }
                }
            });
            ui.add_space(9.0);
            home_latency_chart(ui, self.locale, &self.live_telemetry_samples, self.auto_probe);
            ui.add_space(6.0);
            if missing_count {
                ui.small(translations::text(self.locale, "— means the Hub did not report a count."));
            }
            if snapshot.is_some() && reported_online != Some(true) {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Last reported · Showing cached observations. Refresh after the Hub reconnects."));
            }
            if snapshot.is_some_and(|value| value["snapshot_stale"] == true || value["snapshot_warming"] == true) {
                ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "These observations are stale or warming. Refresh before acting on them."));
            }
            ui.horizontal_wrapped(|ui| {
                if theme::quiet_button(ui, translations::text(self.locale, "Performance & health")).clicked() {
                    ctx.data_mut(|data| data.insert_temp(insight_id, true));
                }
                if reported_online == Some(false) && primary != HomePrimaryAction::StartHub
                    && ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Start Hub"))).inner.clicked() {
                    self.lifecycle(ctx, "start");
                }
                if reported_online != Some(true) {
                    if primary != HomePrimaryAction::CheckConnection
                        && ui.add_enabled_ui(self.can_edit_context() && !checking, |ui| theme::quiet_button(ui, translations::text(self.locale, "Check connection"))).inner.clicked() {
                        self.submit(ctx, "Check service".into(), request("probe", json!({})));
                    }
                    if theme::quiet_button(ui, translations::text(self.locale, "Check installation")).clicked() { self.installation_open = true; }
                }
            });
        });
        target
    }

    fn home_metrics_period(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let previous = self.metrics_period.clone();
        ui.add_enabled_ui(self.can_edit_context(), |ui| {
            egui::ComboBox::from_label(translations::text(self.locale, "Metrics period"))
                .selected_text(if self.metrics_period == "process" {
                    translations::text(self.locale, "Since restart")
                } else {
                    translations::text(self.locale, "Last 30 days")
                })
                .show_ui(ui, |ui| {
                    ui.selectable_value(
                        &mut self.metrics_period,
                        "process".into(),
                        translations::text(self.locale, "Since restart"),
                    );
                    ui.selectable_value(
                        &mut self.metrics_period,
                        "window".into(),
                        translations::text(self.locale, "Last 30 days"),
                    );
                });
        });
        if self.metrics_period != previous {
            self.clear_response();
            self.refresh(ctx);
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
    fn home_tool_opens_from_card_padding_and_keyboard_focus() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut activations = 0;
        let frame = |activations: &mut usize, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(360.0, 240.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    if home_action_card(
                        ui,
                        settings::Locale::English,
                        "Plans & tasks",
                        "Organize tasks and next steps.",
                        "View plan board",
                        2,
                    ) {
                        *activations += 1;
                    }
                },
            )
        };
        let _ = frame(&mut activations, vec![]);
        let output = frame(&mut activations, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("View plan board")
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap();
        let padding = egui::pos2(bounds.x0 as f32 + 3.0, bounds.y0 as f32 + 3.0);
        for pressed in [true, false] {
            let _ = frame(
                &mut activations,
                vec![
                    egui::Event::PointerMoved(padding),
                    egui::Event::PointerButton {
                        pos: padding,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert_eq!(activations, 1, "The whole card should open its destination");
        let _ = frame(
            &mut activations,
            vec![egui::Event::Key {
                key: egui::Key::Tab,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        let _ = frame(
            &mut activations,
            vec![egui::Event::Key {
                key: egui::Key::Enter,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert_eq!(
            activations, 2,
            "Keyboard focus must expose the same card action"
        );
    }

    #[test]
    fn home_next_step_prioritizes_retained_work_and_connection_recovery() {
        use settings::HubEntryStatus as Status;

        assert_eq!(
            home_primary_action(Status::Offline, true, true),
            HomePrimaryAction::Resume,
            "An offline Hub must not hide work retained in this window"
        );
        assert_eq!(
            home_primary_action(Status::Offline, true, false),
            HomePrimaryAction::StartHub
        );
        assert_eq!(
            home_primary_action(Status::Unknown, false, false),
            HomePrimaryAction::CheckConnection
        );
        for state in [Status::Unknown, Status::Error] {
            assert_eq!(
                home_primary_action(state, true, false),
                HomePrimaryAction::CheckConnection
            );
        }
        for state in [Status::Online, Status::Checking] {
            assert_eq!(
                home_primary_action(state, false, false),
                HomePrimaryAction::ChooseProject,
                "Global Home should offer the project picker without a duplicate connection check"
            );
            assert_eq!(
                home_primary_action(state, true, false),
                HomePrimaryAction::OpenTasks,
                "A running probe should not invite a duplicate check"
            );
        }
    }

    #[test]
    fn global_home_describes_projects_and_reports_missing_inventory_honestly() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.service = Some(true);
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(900.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.home(ui, &context),
        );
        let labels: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.value().map(str::to_owned))
            .collect();
        assert!(labels
            .iter()
            .any(|label| { label == "Choose a project to open its tasks and plans." }));
        assert!(labels.iter().any(|label| {
            label.starts_with("Overview not loaded · Refresh to load registered projects")
        }));
        assert!(labels
            .iter()
            .any(|label| label == "Project inventory not reported"));
        assert!(!labels
            .iter()
            .any(|label| label.contains("Loading projects")));
    }

    #[test]
    fn overview_latency_preserves_missing_observations_and_real_zero() {
        let samples: Vec<_> = [
            Some(0.0),
            Some(28.5),
            None,
            Some(f64::NAN),
            Some(f64::INFINITY),
            Some(-1.0),
            Some(41.0),
        ]
        .into_iter()
        .map(|p95_ms| summary::LiveTelemetrySample {
            scope: "fixture-project".into(),
            requests: None,
            p95_ms,
            queue_ms: None,
        })
        .collect();
        assert_eq!(
            home_latency_values(&samples),
            vec![Some(0.0), Some(28.5), None, None, None, None, Some(41.0)]
        );
        assert!(home_latency_values(&[]).is_empty());
        assert_eq!(
            metric(
                Some(&json!({"success":false,"observability":{"active_request_count":0}})),
                "/observability/active_request_count"
            ),
            "—",
            "Failed observations must not look like a healthy empty queue"
        );
    }

    #[test]
    fn home_health_section_returns_to_the_same_project_and_unsaved_work() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.service = Some(true);
        app.parked_plan_drafts
            .push_back(edited_plan("plan_desktop", "Keep this unsaved title"));
        let expected = app.parked_plan_drafts[0].patch();
        let expected_scope = app.scope_id;
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(900.0, 1200.0));
        let render = |app: &mut Desktop| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(screen),
                    ..Default::default()
                },
                |ui| app.home(ui, &context),
            )
        };
        let find_button = |output: egui::FullOutput, label: &str| {
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button && node.label() == Some(label))
                        .then(|| node.bounds().unwrap())
                })
                .unwrap_or_else(|| panic!("Missing navigation action: {label}"))
        };
        let details = find_button(render(&mut app), "Performance & health");
        click_button(&context, details, screen, |ui| app.home(ui, &context));
        let back = find_button(render(&mut app), "Back to overview");
        assert_eq!(app.current(), "Overview");
        assert_eq!(app.scope_id, expected_scope);
        click_button(&context, back, screen, |ui| app.home(ui, &context));
        let overview = render(&mut app);
        assert!(overview
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .any(|(_, node)| node.value() == Some("Keep this unsaved title")));
        assert_eq!(app.parked_plan_drafts[0].patch(), expected);
        assert_eq!(app.repo, "/fixture-repository");
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn wide_home_keeps_project_tools_and_live_chart_on_the_first_screen() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.service = Some(true);
        app.live_telemetry_samples
            .push(summary::LiveTelemetrySample {
                scope: "fixture-project".into(),
                requests: Some(3),
                p95_ms: Some(17.0),
                queue_ms: Some(0.0),
            });
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 760.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        for label in [
            "View plan board",
            "Open knowledge",
            "Open activity",
            "Explore models",
            "Response time",
            "17 ms",
            "Browse projects",
        ] {
            let bounds = update
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label().or_else(|| node.value()) == Some(label))
                        .then(|| node.bounds().unwrap())
                })
                .unwrap_or_else(|| panic!("Missing overview content: {label}"));
            assert!(
                bounds.x0 >= 0.0 && bounds.x1 <= 1200.0 && bounds.y1 <= 760.0,
                "Project tools and live health should be visible together: {label} at {bounds:?}"
            );
        }
        {
            let label = "Browse projects";
            assert!(
                output.shapes.iter().any(|clipped| {
                    if let egui::Shape::Text(text) = &clipped.shape {
                        text.galley.text() == label
                            && clipped.clip_rect.contains_rect(egui::Rect::from_min_size(
                                text.pos,
                                text.galley.size(),
                            ))
                    } else {
                        false
                    }
                }),
                "{label} must be painted inside the first overview viewport"
            );
        }
        assert!(app.operations.is_empty());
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
                "scheduler":{"pending_jobs_total":u64::MAX,"inflight":u64::MAX}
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
        app.repo = "/fixture-repository".into();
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
        assert!(labels.iter().any(|text| text.starts_with("Last reported")));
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

    #[test]
    fn empty_project_inventory_explains_how_to_add_the_first_folder() {
        for (locale, title, detail) in [
            (
                crate::settings::Locale::English,
                "No project folders are registered yet.",
                "Choose a folder in Projects to register it and begin indexing.",
            ),
            (
                crate::settings::Locale::Czech,
                "Zatím nejsou zaregistrované žádné složky projektu.",
                "Vyberte složku v Projektech, zaregistrujte ji a spusťte indexování.",
            ),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            app.snapshot_view = "Projects".into();
            app.snapshot = Some(json!({"success":true,"projects":[]}));
            app.inventory_loaded_at = Some(std::time::Instant::now());
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    assert!(!app.home_projects_summary(ui, &context, false));
                },
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&title));
            assert!(labels.contains(&detail));
            assert!(labels.contains(&translations::text(locale, "Browse projects")));
        }
    }

    #[test]
    fn project_overview_summarizes_repository_groups_and_worktrees() {
        for (locale, expected_labels) in [
            (
                crate::settings::Locale::English,
                [
                    "Project groups",
                    "Registered folders",
                    "Worktrees",
                    "Groups with indexing work",
                    "Groups needing attention",
                ],
            ),
            (
                crate::settings::Locale::Czech,
                [
                    "Skupiny projektů",
                    "Registrované složky",
                    "Pracovní stromy",
                    "Skupiny s prací na indexu",
                    "Skupiny vyžadující pozornost",
                ],
            ),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            app.snapshot_view = "Projects".into();
            app.snapshot = Some(json!({
                "success": true,
                "projects": [
                    {
                        "name": "repo",
                        "canonical_root": "C:/repo/.git",
                        "root": "C:/repo",
                        "status": "ready",
                        "is_worktree": false
                    },
                    {
                        "name": "repo-worktree",
                        "canonical_root": "C:/repo/.git",
                        "root": "C:/repo/.worktrees/a",
                        "status": "running",
                        "is_worktree": true
                    },
                    {
                        "name": "other",
                        "canonical_root": "C:/other/.git",
                        "root": "C:/other",
                        "status": "unavailable",
                        "is_worktree": false
                    }
                ]
            }));
            app.inventory_loaded_at = Some(std::time::Instant::now());
            let context = egui::Context::default();
            theme::install(&context);
            context.enable_accesskit();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                },
                |ui| assert!(!app.home_projects_summary(ui, &context, false)),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            for (label, count) in expected_labels.into_iter().zip([2, 3, 1, 1, 1]) {
                assert!(
                    labels
                        .iter()
                        .any(|text| text.contains(&format!("{label} {count}"))),
                    "overview should expose {label} {count}: {labels:?}"
                );
            }
        }
    }
}
