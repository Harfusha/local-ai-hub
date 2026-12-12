use super::*;

#[path = "i18n/window.rs"]
mod translations;

impl Desktop {
    fn refresh_active_requests_if_due(&mut self, ctx: &egui::Context) {
        const INTERVAL: Duration = Duration::from_secs(2);
        let now = Instant::now();
        let elapsed = ctx.data_mut(|data| {
            let id = egui::Id::unique("active_requests_auto_refresh");
            let last = data.get_temp::<Instant>(id);
            let elapsed = last
                .map(|last| now.saturating_duration_since(last))
                .unwrap_or_default();
            if last.is_none() || elapsed >= INTERVAL {
                data.insert_temp(id, now);
            }
            elapsed
        });
        if elapsed >= INTERVAL {
            self.refresh(ctx);
        } else {
            ctx.request_repaint_after(INTERVAL.saturating_sub(elapsed));
        }
    }

    fn open_raster_review(&mut self, ctx: &egui::Context) {
        let (page, view) = view_destination("Vision review").expect("Vision review view");
        self.open_destination(ctx, page, view);
        if self.current() == "Vision review" && self.prompt.trim().is_empty() {
            self.prompt = "Review this raster diagram for visible components, relationships, and labels. Flag anything unreadable or uncertain.".into();
        }
    }

    pub(super) fn render_ui(&mut self, ui: &mut egui::Ui) {
        let ctx_handle = ui.ctx().clone();
        let ctx = &ctx_handle;
        // Eframe shows the root window on first paint, then applies this pass's commands.
        if std::mem::take(&mut self.hide_on_first_paint) {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
        }
        self.receive();
        self.receive_inventory_prefetch();
        self.protect_window_close(ctx);
        self.shell_shortcuts(ctx);
        // Keyboard navigation never confirms a mutation implicitly.
        if self.drafts.pending.is_none()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape))
        {
            if self.pending.take().is_some() {
                self.status =
                    translations::text(self.locale, "Operation cancelled before dispatch.").into();
            } else if self.installation_open {
                self.installation_open = false;
            } else if self.shell.expanded_actions {
                self.shell.expanded_actions = false;
            } else {
                self.detail = None;
                self.record_detail = None;
            }
        }
        if self.can_edit_context()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::F5))
        {
            self.refresh(ctx);
        }
        self.dispatch_deferred_read_refresh(ctx);
        // Only wake for health checks while focused, never continuously repaint an idle window.
        let focused = ctx.input(|i| i.focused);
        let follow_activity = self.current() == "Activity" && self.activity_follow;
        let follow_agent_events = self.current() == "Agent event stream" && self.auto_live;
        self.follow_selected_trace(ctx);
        if (follow_activity || follow_agent_events)
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
        {
            if self.last_live.elapsed() >= Duration::from_secs(1) {
                if follow_activity {
                    self.refresh(ctx);
                } else {
                    self.submit(ctx, "Agent event stream".into(), request("event_stream",
                        json!({"root": self.repo, "stream": self.stream_id, "after": self.event_cursor})));
                }
            } else {
                ctx.request_repaint_after(
                    Duration::from_secs(1).saturating_sub(self.last_live.elapsed()),
                );
            }
        }
        if self.active_requests_follow
            && self.current() == "Active requests"
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
            && self.can_edit_context()
        {
            self.refresh_active_requests_if_due(ctx);
        }
        if self.auto_probe
            && !follow_activity
            && focused
            && self.busy.is_none()
            && self.pending.is_none()
            && !self.installation_open
        {
            if self.last_probe.elapsed() >= Duration::from_secs(30) {
                self.last_probe = Instant::now();
                if matches!(self.current(), "Overview" | "Runtime health") {
                    self.refresh(ctx);
                } else {
                    self.submit(
                        ctx,
                        "Check service".into(),
                        request("probe", json!({"inventory_watch":true})),
                    );
                }
            } else {
                ctx.request_repaint_after(
                    Duration::from_secs(30).saturating_sub(self.last_probe.elapsed()),
                );
            }
        }
        if self.auto_log
            && self.current() == "Service health"
            && self.logs.can_follow(self.scope_id)
            && !self.raw_view
            && focused
            && self.can_edit_context()
        {
            let interval = Duration::from_secs(5);
            if self.last_log.elapsed() >= interval {
                self.refresh(ctx);
            } else {
                ctx.request_repaint_after(interval.saturating_sub(self.last_log.elapsed()));
            }
        }
        if focused {
            self.watch_inventory_changes(ctx);
            self.prefetch_inventory_when_idle(ctx);
        }
        self.shell_toolbar(ui, ctx);
        egui::Panel::bottom("status")
            .frame(
                egui::Frame::new()
                    .fill(ui.visuals().window_fill)
                    .inner_margin(egui::Margin::symmetric(14, 5)),
            )
            .show(ui, |ui| {
                let draft_count = self.draft_inventory().len();
                if self.drafts.tray_unavailable_close_warning {
                    ui.horizontal_wrapped(|ui| {
                        ui.colored_label(
                            ui.visuals().warn_fg_color,
                            crate::tray::tray_unavailable_close_warning(self.locale),
                        );
                        if ui
                            .button(translations::text(self.locale, "Exit desktop"))
                            .clicked()
                        {
                            self.request_workspace_transition(
                                ctx,
                                crate::drafts::Transition::Close,
                            );
                        }
                    });
                }
                if self.tray_status_warning {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(
                            self.locale,
                            "Tray status updates failed. The tray icon and its actions remain available.",
                        ),
                    );
                }
                ui.horizontal(|ui| {
                    if draft_count > 0
                        && ui
                            .small_button(format!(
                                "{} ({draft_count})",
                                translations::text(self.locale, "Unsaved work")
                            ))
                            .clicked()
                    {
                        self.shell.drafts_open = true;
                    }
                    let activity_count = self.background_results.len() + self.operations.len();
                    if ui
                        .small_button(if activity_count == 0 {
                            translations::text(self.locale, "Operations").into()
                        } else {
                            format!(
                                "{} ({activity_count})",
                                translations::text(self.locale, "Operations")
                            )
                        })
                        .on_hover_text(translations::text(
                            self.locale,
                            "Review running operations and retained results",
                        ))
                        .clicked()
                    {
                        self.shell.results_open = true;
                    }
                    if let Some(label) = &self.busy {
                        // A short periodic probe must not start a continuous
                        // animation/repaint loop on otherwise idle desktops.
                        if label != "Check service" {
                            ui.spinner();
                        }
                        ui.add(
                            egui::Label::new(format!(
                                "{label} — {}",
                                translations::text(self.locale, "running")
                            ))
                            .truncate(),
                        );
                    } else if !self.installation_open {
                        if self.installation_error.is_some() {
                            ui.label(translations::text(
                                self.locale,
                                "Hub installation not found",
                            ));
                            if ui
                                .small_button(translations::text(self.locale, "Choose folder"))
                                .clicked()
                            {
                                self.installation_open = true;
                            }
                        } else {
                            let readable_status = if self.status.ends_with(": response received") {
                                translations::text(self.locale, "Response received")
                            } else {
                                &self.status
                            };
                            ui.add(
                                egui::Label::new(
                                    egui::RichText::new(readable_status)
                                        .size(11.5)
                                        .color(theme::muted(ui)),
                                )
                                .truncate(),
                            )
                            .on_hover_text(&self.status);
                        }
                    }
                });
                if self.busy.is_some() {
                    if let Some(progress) = self
                        .transfer_progress
                        .lock()
                        .ok()
                        .and_then(|progress| progress.values().next().cloned())
                    {
                        let direction = if progress.direction == "upload" {
                            translations::text(self.locale, "Uploading archive")
                        } else {
                            translations::text(self.locale, "Downloading archive")
                        };
                        ui.add(egui::ProgressBar::new(progress.fraction()).text(format!(
                            "{direction}: {} / {} B",
                            progress.completed, progress.total
                        )));
                    }
                }
            });
        self.shell_navigation(ui, ctx);
        let mut open_filtered_requests = false;
        let mut open_trace = None;
        let mut open_request_trace = None;
        let mut open_request_logs = None;
        let mut open_project = None;
        let mut open_telemetry_settings = false;
        let mut review_raster = false;
        let mut edit_plan_details = false;
        let mut close_record_detail = false;
        let mut open_task_payload = None;
        let current_view = self.current().to_owned();
        let can_navigate = self.can_edit_context();
        let has_plan_draft = self.plan_draft.is_some();
        let record_detail = self.record_detail.clone();
        let workspace_width = ctx.input(|input| input.content_rect().width());
        let workspace_margin = if workspace_width < 540.0 {
            8
        } else if workspace_width < 1000.0 {
            14
        } else {
            24
        };
        egui::CentralPanel::default()
            .frame(egui::Frame::new().fill(ui.visuals().panel_fill).inner_margin(workspace_margin))
            .show(ui, |ui| {
            if let Some(record) = record_detail.as_ref() {
                ui.horizontal_wrapped(|ui| {
                    if theme::quiet_button(ui, &format!("{} {}", translations::text(self.locale, "Back to"), localized_view_label(self.locale, self.current()))).clicked() {
                        close_record_detail = true;
                    }
                    if record["_desktop_modal"] == "rag_workspace_review" {
                        ui.heading(translations::text(self.locale, "RAG workspace review"));
                    }
                });
                ui.separator();
                let detail = inspector::render_record_header(ui, self.locale, &current_view, record);
                if self.model_detail_actions(ui, ctx, record) {
                    return;
                }
                if matches!(current_view.as_str(), "Plans" | "Plan board")
                    && has_plan_draft
                    && ui.button(translations::text(self.locale, "Edit details in workspace")).clicked()
                {
                    edit_plan_details = true;
                }
                let task_payload_missing = inspector::task_payload_missing(&current_view, record);
                let exact_activity_request = current_view == "Activity" && record["request_id_exact"] == true;
                // A live correlation ID may differ from the stored trace ID.
                let record_trace = if exact_activity_request { None } else { linked_trace(record) };
                if task_payload_missing {
                    if let Some(id) = record_trace {
                        ui.strong(translations::text(self.locale, "Task input/output"));
                        ui.small(translations::text(self.locale, "Read either retained value directly. Each read asks for confirmation."));
                        ui.horizontal_wrapped(|ui| {
                            if ui
                                .add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Read task input")))
                                .clicked()
                            {
                                open_task_payload = Some((id.to_owned(), "request"));
                            }
                            if ui
                                .add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Read task output")))
                                .clicked()
                            {
                                open_task_payload = Some((id.to_owned(), "output"));
                            }
                        });
                    }
                }
                if current_view == "Projects" || current_view == "Search workspaces" {
                    if let Some(root) = record["root"].as_str().filter(|r| !r.trim().is_empty()) {
                        if ui
                            .add_enabled(
                                can_navigate && crate::records::project_state(record) != "missing",
                                egui::Button::new(translations::text(self.locale, "Select repository and inspect configuration")),
                            )
                            .clicked()
                        {
                            open_project = Some(root.to_owned());
                        }
                    }
                }
                if let Some(id) = record_trace {
                    if ui
                        .add_enabled(
                            can_navigate,
                            egui::Button::new(if task_payload_missing {
                                translations::text(self.locale, "Open trace for input/output")
                            } else {
                                translations::text(self.locale, "Open linked trace")
                            }),
                        )
                        .clicked()
                    {
                        open_trace = Some(id.to_owned());
                    }
                }
                if task_payload_missing {
                    ui.horizontal_wrapped(|ui| {
                        ui.label(translations::text(self.locale, "Task input/output is missing from this Activity record."));
                        if ui
                            .add_enabled(
                                can_navigate,
                                egui::Button::new(translations::text(self.locale, "Open telemetry settings")),
                            )
                            .clicked()
                        {
                            open_telemetry_settings = true;
                        }
                    });
                    ui.small(translations::text(self.locale, "Detailed telemetry enables reading retained content and records content for future requests."));
                }
                if matches!(
                    current_view.as_str(),
                    "Requests" | "Active requests" | "Recovery journal" | "Activity" | "Agent event stream" | "Telemetry history"
                ) {
                    if current_view == "Active requests" {
                        ui.add(egui::Label::new(translations::text(self.locale, "Age is elapsed time so far. The trace shows recorded input and any available live output.")).wrap());
                    }
                    if let Some(request_id) = records::recovery_request_id(record) {
                        ui.horizontal_wrapped(|ui| {
                            let trace_search = if task_payload_missing && exact_activity_request {
                                "Find retained task content"
                            } else {
                                "Search trace events for this request"
                            };
                            if ui.add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, trace_search))).clicked() {
                                open_request_trace = Some(request_id.to_owned());
                            }
                            if matches!(current_view.as_str(), "Requests" | "Active requests")
                                && ui.add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Filter service logs by request ID"))).clicked()
                            {
                                open_request_logs = Some(request_id.to_owned());
                            }
                        });
                    } else if matches!(current_view.as_str(), "Requests" | "Active requests") {
                        ui.add(egui::Label::new(translations::text(self.locale, "Request ID is unavailable or unverified, so its trace cannot be linked.")).wrap());
                    }
                }
                egui::ScrollArea::vertical()
                    .id_salt("record_detail_page")
                    .auto_shrink([false, false])
                    .show(ui, |ui| {
                        inspector::render_record_body(ui, self.locale, record, &detail);
                    });
                return;
            }
            self.shell_page_heading(ui, ctx);
            if self.current() == "Overview" && !self.raw_view {
                egui::ScrollArea::vertical().id_salt("home_content").show(ui, |ui| {
                    if let Some(error) = &self.response_error {
                        if error.render(self.locale, ui, self.can_edit_context()) { self.refresh(ctx); }
                        ui.add_space(8.0);
                    }
                    self.home(ui, ctx);
                });
                return;
            }
            if needs_repository(self.current()) && self.repo.trim().is_empty() {
                let short_window = ctx.input(|i| i.content_rect().height() < 650.0);
                theme::card(ui).inner_margin(if short_window { 8 } else { 16 }).show(ui, |ui| {
                    ui.heading(translations::text(self.locale, "Choose a project to continue"));
                    ui.label(format!("{}: {}", localized_view_label(self.locale, self.current()), translations::text(self.locale, "scoped to a Git repository")));
                    ui.horizontal_wrapped(|ui| {
                        if theme::primary_button(ui, translations::text(self.locale, "Select registered project…")).clicked() {
                            self.select_registered_project();
                        }
                        if theme::quiet_button(ui, translations::text(self.locale, "Manage projects")).clicked() {
                            self.browse_projects(ctx);
                        }
                    });
                });
                return;
            }
            if let Some(error) = &self.response_error {
                let project_recovery_visible = !self.raw_view
                    && matches!(self.current(), "Projects" | "Knowledge")
                    && !std::path::Path::new(&self.repo).is_dir()
                    && error.selected_project_unavailable_for(&self.repo);
                if !project_recovery_visible {
                    if error.render(self.locale, ui, self.can_edit_context()) { self.refresh(ctx); }
                    ui.add_space(8.0);
                }
            }
            if self.current() == "Settings" && !self.raw_view {
                if let Some(notice) = self.snapshot.as_ref().and_then(settings::save_notice) {
                    ui.label(translations::text(self.locale, notice));
                }
            }
            if !self.raw_view && self.render_trace_workspace(ui, ctx) {
                return;
            }
            if !self.raw_view && self.current() == "Trace index" && self.snapshot_view == "Trace index"
                && self.snapshot.as_ref().is_some_and(|snapshot| snapshot["success"] == true && snapshot["enabled"] == false)
            {
                theme::empty_state(ui, translations::text(self.locale, "Detailed telemetry is off"),
                    translations::text(self.locale, "Enable Detailed telemetry to read retained traces and record future requests."));
                if ui.add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Open telemetry settings"))).clicked() {
                    open_telemetry_settings = true;
                }
                return;
            }
            if !self.raw_view && self.current() == "Runtime health" {
                egui::ScrollArea::vertical().id_salt("observability_content")
                    .auto_shrink([false, false]).show(ui, |ui| self.observability_overview(ui, ctx));
                return;
            }
            if !self.raw_view && self.current() == "Service health" {
                self.log_workspace(ui, ctx);
                return;
            }
            if !self.raw_view && self.render_insight(ui, ctx) {
                return;
            }
            let form_first = matches!(self.current(), "Projects" | "Knowledge" | "Settings" | "Project config" | "Models & search" | "Model configuration" | "Model inventory" | "Resident inventory" | "Ollama management" | "Search runtimes" | "Optimization"
                | "Vision review" | "Benchmark" | "Agent setup" | "Client integrations" | "Settings — activity mode"
                | "Search workspaces" | "Project and diagnostics archives" | "Changes & commits" | "Approved actions" | "Maintenance" | "Instruction compression" | "Updates" | "Async jobs" | "Work orders" | "Commands");
            let workspace_key = egui::Id::unique(("workspace_panel", self.scope_id, self.current()));
            let mut show_workspace = ctx.data_mut(|data| data.get_temp::<bool>(workspace_key)).unwrap_or(form_first);
            if self.shell.open_plan_editor { self.shell.expanded_actions = true; }
            if form_first && !self.shell.expanded_actions && !self.workspace_mode_in_heading() {
                ui.horizontal_wrapped(|ui| {
                    if theme::tab(ui, translations::text(self.locale, "Workspace"), show_workspace).clicked() {
                        show_workspace = true;
                        self.raw_view = false;
                    }
                    if theme::tab(ui, translations::text(self.locale, "Results"), !show_workspace).clicked() { show_workspace = false; }
                    if !show_workspace {
                        ui.small(translations::text(self.locale, if self.snapshot.is_some() { "Latest response in this workspace" } else { "No result loaded yet" }));
                    } else if self.snapshot.is_some() && self.snapshot_view != self.current() && self.snapshot_view != "Operator catalog" {
                        theme::badge(ui, translations::text(self.locale, "Result ready"), theme::accent(ui));
                        if ui.small_button(translations::text(self.locale, "View result")).clicked() { show_workspace = false; }
                    }
                    if matches!(self.current(), "Async jobs" | "Work orders" | "Commands" | "Models & search") {
                        let previous = self.metrics_period.clone();
                        egui::ComboBox::from_label(translations::text(self.locale, "Metrics period")).selected_text(translations::text(self.locale, if self.metrics_period == "process" { "Since restart" } else { "Last 30 days" })).show_ui(ui, |ui| {
                            ui.selectable_value(&mut self.metrics_period, "process".into(), translations::text(self.locale, "Since restart"));
                            ui.selectable_value(&mut self.metrics_period, "window".into(), translations::text(self.locale, "Last 30 days"));
                        });
                        if self.metrics_period != previous { self.clear_response(); self.refresh(ctx); }
                    }
                });
                ctx.data_mut(|data| data.insert_temp(workspace_key, show_workspace));
                ui.add_space(10.0);
            }
            if self.shell.expanded_actions || (form_first && show_workspace && !self.raw_view) {
                if self.shell.expanded_actions {
                    ui.horizontal_wrapped(|ui| {
                        if theme::quiet_button(ui, translations::text(self.locale, "Back to results")).on_hover_text(translations::text(self.locale, "Keep your edits and return to results · Esc")).clicked() {
                            self.shell.expanded_actions = false;
                        } else {
                            self.plan_review_action(ui);
                        }
                    });
                }
                egui::ScrollArea::vertical().id_salt(("workspace_content", self.page, self.view))
                    .auto_shrink([false, false]).show(ui, |ui| {
                        ui.add_enabled_ui(self.can_edit_context(), |ui| self.operations(ui, ctx));
                    });
                self.shell.open_plan_editor = false;
                return;
            }
            let has_controls = !matches!(self.current(), "Models & search" | "Hardware" | "GPU" | "Model inventory" | "Resident inventory" | "Telemetry report" | "Model statistics" | "Execution profiles" | "Cache layers" | "Agent statistics" | "Execution routes" | "Laya" | "Laya capture" | "Active requests" | "Scheduler queue" | "Scheduler running" | "Session briefing" | "Plan board" | "Diagnostics");
            if !form_first && !self.is_task_result() && has_controls && self.current() != "Tasks" {
                ui.add_enabled_ui(self.can_edit_context(), |ui| {
                    theme::card(ui).inner_margin(12).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            theme::section(ui, translations::text(self.locale, "ACTIONS"));
                            if ui.small_button(translations::text(self.locale, "Expand workspace")).on_hover_text(translations::text(self.locale, "Open all controls with more room. Your result and edits are kept.")).clicked() {
                                self.shell.expanded_actions = true;
                            }
                            if matches!(self.current(), "Requests" | "Async jobs" | "Work orders" | "Commands" | "Process sessions" | "Recent errors" | "Runtime health" | "Models & search" | "Model statistics" | "Execution profiles" | "Cache layers" | "Agent statistics" | "Execution routes" | "Laya" | "Laya capture") {
                                let previous = self.metrics_period.clone();
                                egui::ComboBox::from_label(translations::text(self.locale, "Metrics period")).selected_text(translations::text(self.locale, if self.metrics_period == "process" { "Since restart" } else { "Last 30 days" })).show_ui(ui, |ui| {
                                    ui.selectable_value(&mut self.metrics_period, "process".into(), translations::text(self.locale, "Since restart"));
                                    ui.selectable_value(&mut self.metrics_period, "window".into(), translations::text(self.locale, "Last 30 days"));
                                });
                                if self.metrics_period != previous { self.clear_response(); self.refresh(ctx); }
                            }
                        });
                        let height = (ui.available_height() * 0.32).clamp(80.0, 180.0);
                        egui::ScrollArea::vertical().id_salt(("view_controls", self.page, self.view))
                            .max_height(height).auto_shrink([false, true]).show(ui, |ui| self.operations(ui, ctx));
                    });
                });
            }
            ui.add_space(8.0);
            if !form_first && !has_controls && matches!(self.current(), "Models & search" | "Telemetry report" | "Model statistics" | "Execution profiles" | "Cache layers" | "Agent statistics" | "Execution routes" | "Laya" | "Laya capture") {
                ui.horizontal_wrapped(|ui| {
                    let previous = self.metrics_period.clone();
                    egui::ComboBox::from_label(translations::text(self.locale, "Metrics period")).selected_text(translations::text(self.locale, if self.metrics_period == "process" { "Since restart" } else { "Last 30 days" })).show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.metrics_period, "process".into(), translations::text(self.locale, "Since restart"));
                        ui.selectable_value(&mut self.metrics_period, "window".into(), translations::text(self.locale, "Last 30 days"));
                    });
                    if self.metrics_period != previous { self.clear_response(); self.refresh(ctx); }
                });
            }
            if self.current() == "Active requests" {
                ui.vertical(|ui| {
                    ui.small(translations::text(self.locale, "Across all projects"));
                    ui.checkbox(&mut self.active_requests_follow, translations::text(self.locale, "Follow live"))
                        .on_hover_text(translations::text(
                            self.locale,
                            "Refresh every two seconds while this window is focused and idle.",
                        ));
                });
                let mut next_offset = None;
                if self.snapshot_view == "Active requests" && self.response_error.is_none() && self.service != Some(false) {
                    if let Some(snapshot) = self.snapshot.as_ref().filter(|snapshot| {
                        snapshot["snapshot_stale"] != true
                            && snapshot["snapshot_warming"] != true
                            && snapshot["outcome_unknown"] != true
                            && snapshot["hub_online"] != false
                            && snapshot["observability"]["enabled"] != false
                            && snapshot["observability"]["active_requests_offset"].as_u64().is_some()
                            && snapshot["dependency_status"]["telemetry.summary"]["stale"] != true
                            && snapshot["dependency_status"]["telemetry.summary"]["degraded"] != true
                    }) {
                        if let (Some(total), Some(rows)) = (
                            snapshot.pointer("/observability/active_request_count").and_then(Value::as_u64),
                            snapshot.pointer("/observability/active_requests").and_then(Value::as_array),
                        ) {
                            let running = translations::text(self.locale, "Running now");
                            if u64::try_from(rows.len()).ok() == Some(total) {
                                ui.small(format!("{running}: {total}"));
                            } else {
                                let on_this_page = translations::text(self.locale, "On this page");
                                ui.small(format!("{running}: {total} · {on_this_page}: {}", rows.len()));
                            }
                            let more = snapshot["observability"]["active_requests_has_more"] == true;
                            if let Some(offset) = snapshot["observability"]["active_requests_offset"].as_u64().filter(|offset| *offset > 0 || more) {
                                let page_offset_next = offset.checked_add(24).filter(|next| *next <= 1_000_000);
                                let can_page = self.can_edit_context()
                                    && !self.operations.iter().any(|operation| operation.label == "Active requests");
                                if rows.is_empty() && offset > 0 {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.label(format!("{} {}", translations::text(self.locale, "Page"), offset / 24 + 1));
                                        ui.label(translations::text(self.locale, "Activity changed; this page is empty."));
                                        if ui.add_enabled(can_page, egui::Button::new(translations::text(self.locale, "Return to page 1"))).clicked() {
                                            next_offset = Some(0);
                                        }
                                    });
                                } else {
                                    ui.horizontal(|ui| {
                                        ui.label(format!("{} {}", translations::text(self.locale, "Page"), offset / 24 + 1));
                                        if ui.add_enabled(offset > 0 && can_page, egui::Button::new(translations::text(self.locale, "Previous"))).clicked() {
                                            next_offset = Some(offset.saturating_sub(24) as usize);
                                        }
                                        if ui.add_enabled(more && page_offset_next.is_some() && can_page, egui::Button::new(translations::text(self.locale, "Next"))).clicked() {
                                            next_offset = page_offset_next.map(|offset| offset as usize);
                                        }
                                    });
                                }
                                ui.small(translations::text(self.locale, "Requests may move between pages as activity changes. Filter searches the loaded page only."));
                            }
                        }
                    }
                }
                if let Some(offset) = next_offset {
                    self.active_requests_offset = offset;
                    self.refresh(ctx);
                }
            }
            let has_inventory = self.current() == "Plan board"
                || self.snapshot.as_ref().is_some_and(|snapshot| records::records(self.current(), snapshot).is_some());
            if (has_inventory && !self.is_task_result() && self.current() != "Tasks") || self.raw_view {
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Filter"));
                let filter_hint = translations::text(self.locale, if self.current() == "Plan board" { "Search task, plan, blocker or next step…" } else { "Filter this view…" });
                let response = ui.add(egui::TextEdit::singleline(&mut self.filter)
                    .hint_text(filter_hint).desired_width(240.0)).labelled_by(label.id);
                if self.can_edit_context() && ctx.input_mut(|i| i.consume_key(egui::Modifiers::COMMAND, egui::Key::F)) { response.request_focus(); }
                if response.changed() { self.refilter(); }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if self.current() == "Plan board" && theme::primary_button(ui, translations::text(self.locale, "Manage plans")).on_hover_text(translations::text(self.locale, "Create or edit a plan and its tasks")).clicked() { self.shell.expanded_actions = true; }
                    if self.current() == "Agent event stream" { ui.checkbox(&mut self.auto_live, translations::text(self.locale, "Follow live")); }
                });
            });
            }
            egui::ScrollArea::vertical().id_salt(("results_content", self.page, self.view))
                .auto_shrink([false, false]).show(ui, |ui| {
            if self.current() == "Tasks" && !self.is_task_result() {
                ui.add_enabled_ui(self.can_edit_context(), |ui| self.operations(ui, ctx));
                ui.add_space(8.0);
            }
            if self.render_diagnostic_result(ui, ctx) {
                return;
            }
            if self.render_archive_result(ui, ctx) {
                return;
            }
            if self.render_model_comparison(ui, ctx) {
                return;
            }
            if self.render_benchmark_result(ui, ctx) {
                return;
            }
            if self.render_model_evaluation(ui) {
                return;
            }
            self.render_laya_capture_summary(ui);
            if self.snapshot_view == "Operator catalog" && !self.raw_view {
                ui.small(translations::text(self.locale, "Actions are ready. Choose an action above to view its result."));
                return;
            }
            if self.render_task_result(ui, ctx) {
                return;
            }
            if self.snapshot.is_none() && self.response_error.is_none()
                && (self.current() != "Tasks" || self.is_task_result()) {
                ui.add_space(16.0);
                if self.current_read_is_pending() {
                    ui.horizontal(|ui| { ui.spinner(); ui.label(translations::text(self.locale, "Loading current state…")); });
                } else {
                    theme::empty_state(ui, translations::text(self.locale, "No data loaded"), translations::text(self.locale, "Use Refresh to load data for this view."));
                }
            }
            if self.current() == "Instruction compression" && self.snapshot_view == "Instruction review" && !self.raw_view {
                if let Some(receipt) = self.snapshot.as_ref() {
                    ui.heading(translations::text(self.locale, "Exact staged instruction review"));
                    ui.label(format!("{} {}", translations::text(self.locale, "Source:"), records::display(&receipt["source"])));
                    ui.label(format!("{} {} — {} B → {} B", translations::text(self.locale, "State:"), records::display(&receipt["status"]),
                        records::display(&receipt["original_bytes"]), records::display(&receipt["candidate_bytes"])));
                    ui.small(format!("{} {}", translations::text(self.locale, "Manifest SHA-256:"), records::display(&receipt["manifest_sha256"])));
                    ui.small(translations::text(self.locale, "Local semantic review is advisory. Compare actual text before approving; no new inference occurs on apply."));
                    let narrow = ui.available_width() < 760.0;
                    let render_text = |ui: &mut egui::Ui, key: &str, heading: &str, copy_label: &str| {
                        ui.heading(heading);
                        let text = receipt[key].as_str().unwrap_or("");
                        if ui.button(copy_label).clicked() { ui.ctx().copy_text(text.to_owned()); }
                        let lines: Vec<&str> = text.lines().collect();
                        let row_height = ui.text_style_height(&egui::TextStyle::Monospace) + 3.0;
                        egui::ScrollArea::both().id_salt(("instruction_review", key))
                            .max_height(if narrow { 160.0 } else { 320.0 })
                            .show_rows(ui, row_height, lines.len(), |ui, range| {
                                for line in range {
                                    ui.add(egui::Label::new(egui::RichText::new(lines[line]).monospace())
                                        .wrap_mode(egui::TextWrapMode::Extend));
                                }
                            });
                    };
                    if narrow {
                        render_text(ui, "original", translations::text(self.locale, "Original"), translations::text(self.locale, "Copy original text"));
                        ui.separator();
                        render_text(ui, "candidate", translations::text(self.locale, "Candidate"), translations::text(self.locale, "Copy candidate text"));
                    } else {
                        ui.columns(2, |columns| {
                            render_text(&mut columns[0], "original", translations::text(self.locale, "Original"), translations::text(self.locale, "Copy original text"));
                            render_text(&mut columns[1], "candidate", translations::text(self.locale, "Candidate"), translations::text(self.locale, "Copy candidate text"));
                        });
                    }
                }
                return;
            }
            if self.snapshot_view == "Trace content" {
                if let Some(page) = self.snapshot.as_ref().and_then(|response| response.get("content_page")) {
                    ui.label(format!("{} {} · {} {} · {} {} · {} {} · {} {}", translations::text(self.locale, "Stored content:"),
                        page["field"], translations::text(self.locale, "offset"), page["offset"], translations::text(self.locale, "next"),
                        page["next_offset"], translations::text(self.locale, "more"), page["has_more"], translations::text(self.locale, "storage truncated"), page["storage_truncated"]));
                    if page["has_more"] == true && ui.button(translations::text(self.locale, "Use next content offset")).clicked() {
                        if let Some(offset) = page["next_offset"].as_i64() { self.trace_content_offset = offset; }
                    }
                    match page["text"].as_str() {
                        Some(text) if !text.is_empty() => {
                            if ui.button(translations::text(self.locale, "Copy sensitive content")).clicked() { ui.ctx().copy_text(text.to_owned()); }
                            ui.add(egui::Label::new(egui::RichText::new(text).monospace()).wrap());
                        }
                        Some("") if page["total_chars"] == 0 => {
                            ui.label(translations::text(self.locale, "No captured characters in this field."));
                        }
                        _ => {
                            ui.label(translations::text(self.locale, "Stored content unavailable"));
                        }
                    }
                    return;
                }
            }
            if !self.raw_view && self.snapshot_view == self.current() {
                if let Some(snapshot) = &self.snapshot {
                    open_filtered_requests = summary::render(
                        ui,
                        self.current(),
                        snapshot,
                        &mut self.selected_pricing_profile,
                        &mut self.request_period,
                        self.locale,
                    );
                    if self.current() == "Overview" {
                        summary::render_live_telemetry(
                            ui,
                            &self.live_telemetry_samples,
                            self.auto_probe,
                            self.locale,
                        );
                    }
                    if self.current() == "Plan board" {
                        let can_select = self.can_edit_context();
                        let board = ui.push_id(("plan_board_scope", self.scope_id), |ui| {
                            work_board::render(ui, snapshot, self.locale, &mut self.board_filter,
                                &mut self.filter, &mut self.board_compact, can_select)
                        }).inner;
                        if let Some(out) = board {
                            if out.query_changed { self.refilter(); }
                            if let Some(card) = out.selected {
                                if self.select_plan_target(
                                    card["plan_id"].as_str().unwrap_or(""),
                                    card["task_id"].as_str().unwrap_or(""),
                                    card["plan_file_revision"].as_str().unwrap_or(""),
                                ) {
                                    self.record_detail = Some(card);
                                    self.submit(ctx, "Plan detail".into(), request("plan_detail", json!({"root":self.repo,"id":self.entity})));
                                }
                            }
                            return;
                        }
                    }
                    if self.current() == "Search workspaces" {
                        ui.label(translations::text(self.locale, "Read-only inventory. Unknown status is not proof of a missing index. No automatic removal."));
                        egui::ComboBox::from_label(translations::text(self.locale, "Workspace availability"))
                            .selected_text(match self.workspace_availability_filter.as_str() {
                                "available" => translations::text(self.locale, "Available"),
                                "missing" => translations::text(self.locale, "Reported missing"),
                                "unverified" => translations::text(self.locale, "Unverified"),
                                "unknown" => translations::text(self.locale, "Root unknown"),
                                _ => translations::text(self.locale, "All root states"),
                            })
                            .show_ui(ui, |ui| {
                                for (value, label) in [
                                    ("", translations::text(self.locale, "All root states")),
                                    ("available", translations::text(self.locale, "Available")),
                                    ("missing", translations::text(self.locale, "Reported missing")),
                                    ("unverified", translations::text(self.locale, "Unverified")),
                                    ("unknown", translations::text(self.locale, "Root unknown")),
                                ] {
                                    ui.selectable_value(
                                        &mut self.workspace_availability_filter,
                                        value.into(),
                                        label,
                                    );
                                }
                            });
                        ui.horizontal_wrapped(|ui| {
                            if ui.button(translations::text(self.locale, "Review indexes")).clicked() {
                                self.record_detail = records::workspace_review(snapshot);
                            }
                            review_raster = ui
                                .add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, "Review raster with vision")))
                                .clicked();
                        });
                    }
                    if self.current() == "Endpoint analytics" { ui.label(translations::text(self.locale, "Endpoint and MCP calls do not prove model execution. Select an explicit repository to scope counts.")); }
                    if let Some(table) = records::records(self.current(), snapshot) {
                        let loaded_count = table.values.len();
                        let needle = self.filter.to_lowercase();
                        let mut filtered: Vec<&Value> = table.values.into_iter().filter(|item|
                            needle.is_empty() || item.to_string().to_lowercase().contains(&needle)).collect();
                        if self.current() == "Endpoint analytics" {
                            filtered.retain(|item| {
                                records::endpoint_matches(item, &self.endpoint_scope)
                                    && records::endpoint_type_matches(item, &self.endpoint_type)
                            });
                            records::sort_records(&mut filtered, &self.endpoint_sort, self.endpoint_desc);
                        }
                        if self.current() == "Search workspaces" {
                            filtered.retain(|item| {
                                records::workspace_matches_availability(
                                    item,
                                    &self.workspace_availability_filter,
                                )
                            });
                        }
                        if self.current() == "Requests" {
                            let now_epoch_seconds = if self.request_period.is_empty() {
                                None
                            } else {
                                std::time::SystemTime::now()
                                    .duration_since(std::time::UNIX_EPOCH)
                                    .ok()
                                    .map(|duration| duration.as_secs_f64())
                            };
                            filtered.retain(|item| {
                                records::request_matches(item, &self.request_status, &self.request_action)
                                    && (self.request_period.is_empty()
                                        || now_epoch_seconds.is_some_and(|now| {
                                            records::request_period_matches(item, &self.request_period, now)
                                        }))
                            });
                            records::sort_records(&mut filtered, &self.request_sort, self.request_desc);
                        }
                        if self.current() == "Agent event stream" {
                            filtered.retain(|item| {
                                records::event_matches_filters(
                                    item,
                                    &self.event_kind_filter,
                                    &self.event_severity_filter,
                                    &self.event_source_filter,
                                )
                            });
                        }
                        if self.current() == "Trace index" {
                            filtered.retain(|item| records::trace_matches(item, &self.trace_query));
                            records::sort_trace_records(&mut filtered, &self.trace_sort);
                            let matched = filtered.first().filter(|item| {
                                filtered.len() == 1
                                    && snapshot["total"] == 1
                                    && !self.trace_request_id.is_empty()
                                    && item["request_id"].as_str() == Some(self.trace_request_id.as_str())
                            });
                            if let Some(id) = matched.and_then(|item| linked_trace(item)) {
                                ui.horizontal_wrapped(|ui| {
                                    for (label, field) in [("Read retained input", "request"), ("Read retained output", "output")] {
                                        if ui.add_enabled(can_navigate, egui::Button::new(translations::text(self.locale, label))).clicked() {
                                            open_task_payload = Some((id.to_owned(), field));
                                        }
                                    }
                                });
                            }
                        }
                        ui.horizontal_wrapped(|ui| {
                            ui.label(egui::RichText::new(translations::text(self.locale, if self.current() == "Tasks" { "Tasks" } else { "Records" })).size(13.0).strong());
                            ui.small(if filtered.len() == loaded_count {
                                format!("{} {}", loaded_count, translations::text(self.locale, "loaded"))
                            } else {
                                format!("{} {} {} {}", filtered.len(), translations::text(self.locale, "shown of"), loaded_count, translations::text(self.locale, "loaded"))
                            });
                            ui.add(egui::Label::new(egui::RichText::new(translations::text(self.locale, "Select to open details")).size(12.0).color(theme::muted(ui))).truncate());
                        });
                        if snapshot["success"] == true && !table.present {
                            ui.colored_label(
                                ui.visuals().warn_fg_color,
                                translations::text(self.locale, "Response did not include the expected record collection."),
                            );
                        }
                        if self.current() == "Plans" && snapshot["count"].as_u64().zip(snapshot["desktop_list_limit"].as_u64())
                            .is_some_and(|(count, limit)| count >= limit) {
                            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "Plan list reached its bound. Narrow the server search or increase the limit."));
                        }
                        if filtered.is_empty() && table.present {
                            let mut clear_search = false;
                            let mut clear_task_search = false;
                            let task_inventory = self.current() == "Tasks";
                            let task_search_active = !self.task_query.trim().is_empty() || !self.task_status.is_empty();
                            theme::card(ui).show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.label(theme::title(if task_inventory {
                                    if task_search_active || loaded_count > 0 { translations::text(self.locale, "No tasks match this search") } else { translations::text(self.locale, "Start with a clear outcome") }
                                } else if loaded_count == 0 { translations::text(self.locale, "No records returned") } else { translations::text(self.locale, "No matching records") }, 18.0));
                                ui.label(if task_inventory && !task_search_active && loaded_count == 0 {
                                    translations::text(self.locale, "Choose New task to describe what you want to achieve and how you will check the result.")
                                } else if task_inventory {
                                    translations::text(self.locale, "Try a different goal, choose another state, or clear the search.")
                                } else if loaded_count == 0 {
                                    translations::text(self.locale, "This request returned an empty list. Review the search and filters, or refresh for current data.")
                                } else {
                                    translations::text(self.locale, "The loaded records do not match the current filters. Adjust the search to see more.")
                                });
                                ui.horizontal_wrapped(|ui| {
                                    if !self.filter.is_empty() && ui.button(translations::text(self.locale, "Clear text filter")).clicked() { clear_search = true; }
                                    if task_inventory {
                                        if task_search_active && ui.add_enabled(!self.task_inventory_loading(), egui::Button::new(translations::text(self.locale, "Clear task search"))).clicked() { clear_task_search = true; }
                                    } else if ui.button(translations::text(self.locale, "Review actions & filters")).clicked() { self.shell.expanded_actions = true; }
                                });
                            });
                            if clear_search { self.filter.clear(); self.refilter(); }
                            if clear_task_search {
                                self.task_query.clear(); self.task_status.clear(); self.task_offset = 0; self.task_back.clear();
                                self.clear_response(); self.refresh(ctx);
                            }
                            return;
                        }
                        let mut selected = if self.current() == "Tasks" {
                            Self::task_inventory_cards(ui, self.locale, &filtered, self.can_edit_context())
                        } else { None };
                        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                            .ok().map(|duration| duration.as_secs_f64());
                        if self.current() != "Tasks" {
                        let columns: &[&str] = match self.current() {
                            "Requests" => &["action", "outcome", "duration_ms"],
                            "Active requests" => &["action", "age_ms"],
                            _ => table.columns,
                        };
                        let request_table = matches!(self.current(), "Requests" | "Active requests");
                        let column_spacing = 10.0;
                        let width_scale = if request_table {
                            let preferred_width = columns.iter().map(|column| records::column_width(column)).sum::<f32>();
                            let gaps = column_spacing * columns.len().saturating_sub(1) as f32;
                            ((ui.available_width() - gaps) / preferred_width).clamp(0.35, 1.0)
                        } else { 1.0 };
                        let column_width = |column: &str| records::column_width(column) * width_scale;
                        egui::ScrollArea::horizontal().id_salt("records").show(ui, |ui| {
                            ui.horizontal(|ui| {
                                if request_table { ui.spacing_mut().item_spacing.x = column_spacing; }
                                for column in columns {
                                    let label = records::localized_column_label(self.locale, column);
                                    ui.add_sized(
                                        [column_width(column), 32.0],
                                        egui::Label::new(
                                            egui::RichText::new(&label)
                                            .size(11.0)
                                            .strong()
                                            .color(theme::muted(ui)),
                                        ).truncate(),
                                    )
                                    .on_hover_text(label);
                                }
                            });
                            ui.separator();
                            let height = 40.0;
                            egui::ScrollArea::vertical().id_salt("records_rows").show_rows(ui, height, filtered.len(), |ui, range| {
                                for index in range {
                                    let item = filtered[index];
                                    let displayed = inspector::sanitized_record(item);
                                    let background = ui.painter().add(egui::Shape::Noop);
                                    let row_response = ui.horizontal(|ui| {
                                        ui.spacing_mut().item_spacing.x = column_spacing;
                                        for (col, field) in columns.iter().enumerate() {
                                            let value = if self.current() == "Requests" && *field == "outcome" {
                                                records::request_outcome(item)
                                            } else if self.current() == "Search workspaces" && *field == "root_availability" {
                                                records::workspace_availability(item).to_owned()
                                            } else if self.current() == "Search workspaces" && *field == "project" && item["project"].is_null() {
                                                match item["registration_status"].as_str() {
                                                    Some("unregistered") => translations::text(self.locale, "Unregistered index"),
                                                    _ => translations::text(self.locale, "Project unknown"),
                                                }.to_owned()
                                            } else if self.current() == "Trace index" {
                                                records::display(&trace::sanitize(records::field(item, field)))
                                            } else {
                                                records::display(records::field(&displayed, field))
                                            };
                                            let width = column_width(field);
                                            let presented = if request_table && *field == "action" {
                                                self.request_action_title(item["action"].as_str().unwrap_or(""))
                                            } else if request_table && *field == "outcome" {
                                                translations::text(self.locale, records::request_outcome_label(item)).to_owned()
                                            } else if matches!(*field, "request_id" | "trace_id")
                                                && value.is_ascii() && value.len() > 19
                                            {
                                                format!("{}…{}", &value[..8], &value[value.len() - 8..])
                                            } else {
                                                records::relative_time(field, records::field(&displayed, field), now)
                                                    .unwrap_or_else(|| value.clone())
                                            };
                                            if col == 0 {
                                                let enabled = self.can_edit_context();
                                                let response = ui.add_enabled_ui(enabled, |ui| ui.add_sized([width, height], egui::Button::new(egui::RichText::new(&presented).color(theme::accent(ui))).frame(false).truncate())).inner.on_hover_text(&value);
                                                if matches!(*field, "request_id" | "trace_id") {
                                                    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, &value));
                                                }
                                                if response.clicked() { selected = Some(item.clone()); }
                                            } else if request_table && *field == "outcome" {
                                                let text = egui::RichText::new(&presented).color(theme::state_color(ui, records::request_outcome_label(item))).strong().size(12.0);
                                                ui.add_sized([width, height], egui::Label::new(text).truncate()).on_hover_text(&value);
                                            } else if matches!(*field, "state" | "status" | "outcome" | "health" | "root_availability") {
                                                ui.allocate_ui_with_layout(egui::vec2(width, height), egui::Layout::left_to_right(egui::Align::Center), |ui| {
                                                    theme::badge(ui, &presented, theme::state_color(ui, &value)).on_hover_text(&value);
                                                });
                                            } else {
                                                let text = if field.contains("duration") || field.contains("latency") || field.ends_with("_ms") || field.ends_with("_count") {
                                                    egui::RichText::new(&presented).monospace().size(12.0)
                                                } else { egui::RichText::new(&presented).size(13.0) };
                                                ui.add_sized([width, height], egui::Label::new(text).truncate()).on_hover_text(&value);
                                            }
                                        }
                                    }).response;
                                    let hovered = ui.rect_contains_pointer(row_response.rect);
                                    if hovered || index % 2 == 0 {
                                        ui.painter().set(background, egui::Shape::rect_filled(row_response.rect.expand2(egui::vec2(0.0, 3.0)), 5.0,
                                            if hovered { ui.visuals().selection.bg_fill } else { ui.visuals().faint_bg_color }));
                                    }
                                }
                            });
                        });
                        }
                        if let Some(item) = selected {
                            if self.current() == "Trace index" {
                                if let Some(trace_id) = records::selection_id("Trace index", &item) {
                                    self.open_linked_trace(ctx, trace_id.to_owned());
                                    return;
                                }
                            }
                            if self.current() == "Plans" {
                                if self.select_plan_target(
                                    records::selection_id("Plans", &item).unwrap_or(""), "",
                                    item["file_revision"].as_str().unwrap_or(""),
                                ) {
                                    self.record_detail = Some(item);
                                    self.submit(ctx, "Plan detail".into(), request("plan_detail", json!({"root":self.repo,"id":self.entity})));
                                }
                                return;
                            }
                            if let Some(id) = records::selection_id(self.current(), &item) {
                                if matches!(self.current(), "Tasks" | "Run history") && !self.select_task_target(id) { return; }
                                if self.entity != id { self.task_contract_revision.clear(); self.history_cursor = 0; self.trace_cursor = 0; self.trace_before = 0; self.trace_content_offset = 0; }
                                self.entity = id.to_owned();
                            } else if matches!(self.current(), "Requests" | "Active requests") {
                                self.entity.clear();
                            }
                            if self.current() == "Tasks" {
                                self.record_detail = None;
                                self.open_selected_task(ctx);
                                return;
                            }
                            if self.current() == "Run history" {
                                self.record_detail = None;
                                self.open_selected_task_run(ctx);
                                return;
                            }
                            if self.current() == "Memory" {
                                let id = item["record_id"].as_str().filter(|_| item["scope"].as_str() == Some(self.memory_scope.as_str())).unwrap_or("");
                                if self.memory_record_id != id { self.reason.clear(); }
                                self.memory_record_id = id.to_owned();
                            }
                            if self.current() == "File leases" {
                                self.lease_owner = item["owner"].as_str().unwrap_or("").to_owned();
                            }
                            if self.current() == "Semaphores" {
                                self.semaphore = item["name"].as_str().unwrap_or("").to_owned();
                                self.lease_owner.clear();
                                self.entity.clear();
                            }
                            self.record_detail = Some(if self.current() == "Trace index" { trace::sanitize(&item) } else { item });
                        }
                        return;
                    }
                }
            }
            if !self.raw_view {
                // These views already render their dedicated visual summary above.
                // The complete response remains available under View options.
                if self.snapshot_view == self.current() && matches!(self.current(),
                    "Runtime health" | "Hardware" | "GPU" | "Models & search" | "Telemetry report" | "Laya" | "Session briefing") {
                    return;
                }
                if let Some(snapshot) = self.snapshot.as_ref() {
                    egui::ScrollArea::vertical().id_salt("response_summary").show(ui, |ui| {
                        inspector::render_record(ui, self.locale, &self.snapshot_view, snapshot);
                    });
                }
                return;
            }
            let row_height = ui.text_style_height(&egui::TextStyle::Body) + 8.0;
            egui::ScrollArea::vertical().id_salt("response").show_rows(ui, row_height, self.visible.len(), |ui, range| {
                for pos in range {
                    let index = self.visible[pos];
                    let row = &self.rows[index];
                    ui.horizontal(|ui| {
                        let path: String = row.path.chars().take(100).collect();
                        let preview: String = row.value.chars().take(180).collect();
                        if ui.selectable_label(self.detail == Some(index), path).clicked() { self.detail = Some(index); }
                        ui.label(preview.replace(['\n', '\r'], " "));
                    });
                }
            });
            });
        });
        if review_raster {
            self.open_raster_review(ctx);
        }
        if open_filtered_requests {
            if let Some((page, view)) = view_destination("Requests") {
                if self.navigate(page, view) {
                    self.refresh(ctx);
                }
            }
        }
        if close_record_detail {
            self.record_detail = None;
        }
        if edit_plan_details {
            self.record_detail = None;
            self.shell.open_plan_editor = true;
        }
        if open_telemetry_settings {
            self.open_telemetry_settings(ctx);
        }
        if let Some(root) = open_project {
            self.open_project(ctx, root);
        } else if let Some(id) = open_trace {
            if self.open_linked_trace(ctx, id) {
                self.record_detail = None;
            }
        } else if let Some((id, field)) = open_task_payload {
            if self.open_linked_trace_content(id, field) {
                self.record_detail = None;
            }
        } else if let Some(request_id) = open_request_trace {
            if self.open_request_trace_search(ctx, request_id) {
                self.record_detail = None;
            }
        } else if let Some(request_id) = open_request_logs {
            self.open_request_logs(ctx, &request_id);
        }
        if let Some(index) = self.detail {
            let mut open = true;
            if let Some(row) = self.rows.get(index) {
                egui::Window::new(translations::text(self.locale, "Field detail"))
                    .open(&mut open)
                    .resizable(true)
                    .show(ctx, |ui| {
                        ui.label(&row.path);
                        if ui
                            .button(translations::text(self.locale, "Copy value"))
                            .clicked()
                        {
                            ui.ctx().copy_text(row.value.clone());
                        }
                        egui::ScrollArea::both().show(ui, |ui| {
                            ui.label(&row.value);
                        });
                    });
            }
            if !open {
                self.detail = None;
            }
        }
        self.shell_dialogs(ctx);
        if self.pending.is_some() {
            let mut decision = None;
            egui::Window::new(translations::text(self.locale, "Confirm operation")).collapsible(false).resizable(true).default_width(550.0).show(ctx, |ui| {
                ui.label(&self.pending.as_ref().unwrap().label);
                let payload = &self.pending.as_ref().unwrap().payload;
                let reading_trace = payload["op"] == "trace_content";
                ui.label(translations::text(self.locale, if reading_trace {
                    "Display the selected retained content. It may contain sensitive data."
                } else {
                    "This operation may change Hub state. Verify the selected repository and target."
                }));
                let args = &payload["args"];
                let max_height = (ctx.input(|i| i.content_rect().height()) * 0.5).max(120.0);
                egui::ScrollArea::vertical().max_height(max_height).show(ui, |ui| {
                    for (key, value) in confirmation_items(payload) {
                        ui.label(format!("{key}: {value}"));
                    }
                    if let Some(changes) = args["settings"].as_object() {
                        for (key, value) in changes { ui.label(format!("{key}: {value}")); }
                    }
                    if let Some(fields) = args["fields"].as_object() {
                        ui.collapsing(translations::text(self.locale, "Reviewed operator parameters"), |ui| {
                            for (key, value) in fields { ui.label(format!("{key}: {value}")); }
                        });
                    }
                    if payload["op"] == "change_transaction" {
                        ui.collapsing(translations::text(self.locale, "Exact reviewed Git transaction"), |ui| {
                            for key in ["expected_tree", "expected_change_set_id", "operation_id", "paths", "hunk_ids", "message", "sequence", "record", "allow_mixed_staged", "verification_manifest"] {
                                if let Some(value) = args.get(key).filter(|value| !value.is_null()) {
                                    ui.label(key);
                                    ui.monospace(serde_json::to_string_pretty(value).unwrap_or_default());
                                }
                            }
                        });
                    }
                });
                if !reading_trace {
                    ui.small(translations::text(self.locale, "Escape cancels without applying changes."));
                }
                ui.horizontal(|ui| {
                    if ui.button(translations::text(self.locale, "Cancel")).clicked() { decision = Some(false); }
                    if ui.button(translations::text(self.locale, "Confirm")).clicked() { decision = Some(true); }
                });
            });
            if let Some(accepted) = decision {
                if let Some(pending) = self.pending.take() {
                    if accepted {
                        self.changes.confirmed(&pending.label);
                        self.submit(ctx, pending.label, pending.payload);
                    }
                }
            }
        }
        if self.installation_open {
            let mut open = true;
            let mut apply = false;
            egui::Window::new(translations::text(self.locale, "Hub installation")).open(&mut open).show(ctx, |ui| {
                if self.installation_error.is_some() {
                    ui.strong(translations::text(self.locale, "Hub installation not found"));
                    ui.label(translations::text(self.locale, "Choose a trusted Hub checkout folder, then retry the connection."));
                    if let Some(details) = &self.installation_error {
                        ui.collapsing(translations::text(self.locale, "Technical details"), |ui| { ui.monospace(details); });
                    }
                }
                let root_label = ui.label(translations::text(self.locale, "Trusted Hub checkout (contains tools/hubctl.py)"));
                ui.text_edit_singleline(&mut self.root_input).labelled_by(root_label.id);
                if ui.button(translations::text(self.locale, "Choose Hub folder…")).clicked() {
                    if let Some(path) = rfd::FileDialog::new().pick_folder() {
                        self.root_input = path.to_string_lossy().into_owned();
                    }
                }
                let python_label = ui.label(translations::text(self.locale, "Python interpreter used by that Hub installation"));
                ui.text_edit_singleline(&mut self.python_input).labelled_by(python_label.id);
                let config_label = ui.label(translations::text(self.locale, "Config path (optional)"));
                ui.text_edit_singleline(&mut self.config_input).labelled_by(config_label.id);
                ui.label(translations::text(self.locale, "Only select installations and interpreters you trust. No credentials are saved by this GUI."));
                if ui.add_enabled(!self.root_input.trim().is_empty(), egui::Button::new(translations::text(self.locale, if self.installation_error.is_some() { "Retry connection" } else { "Apply for this session" }))).clicked() { apply = true; }
            });
            if apply {
                self.request_workspace_transition(
                    ctx,
                    drafts::Transition::Installation {
                        root: self.root_input.clone(),
                        python: self.python_input.clone(),
                        config: self.config_input.clone(),
                    },
                );
                open = self.installation_open;
            }
            self.installation_open = open;
        }
        self.draft_dialogs(ctx);
    }
}

impl eframe::App for Desktop {
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if single_instance::take_restore_request(ctx) {
            self.hide_on_first_paint = false;
            tray::show_main_window(ctx);
        }
        self.handle_tray_commands(ctx);
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let previous_locale = self.locale;
        self.render_ui(ui);
        if self.locale != previous_locale {
            if let Some(tray) = &mut self.tray {
                if tray.set_locale(self.locale).is_err() {
                    self.tray_status_warning = true;
                }
            }
        }
    }

    fn save(&mut self, storage: &mut dyn eframe::Storage) {
        save_pricing_profile(storage, &self.selected_pricing_profile);
        save_startup_preference(storage, self.start_at_login);
        self.locale.save(storage);
        self.shell.save(storage);
    }
}

#[cfg(test)]
mod event_follow_tests {
    use super::*;

    #[test]
    fn plan_record_leads_with_the_task_and_opens_its_exact_draft() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/plan-detail-fixture".into();
        (app.page, app.view) = view_destination("Plan board").unwrap();
        app.entity = "selected_plan".into();
        app.plan_task = "selected_card".into();
        let title = "Review the published workflow";
        let task = json!({
            "id": "selected_card",
            "title": title,
            "description": "Check the desktop plan workflow.",
            "next_action": "Run its scoped verification."
        });
        let response = json!({"success":true,"file_revision":"revision-a","plan":{
            "id":"selected_plan","title":"Desktop plan","tasks":{"selected_card":task}
        }});
        app.plan_draft = PlanDraft::from_response(&response, "selected_plan", "selected_card");
        assert!(app.plan_draft.is_some());
        app.record_detail = Some(task);
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 600.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(&mut app, vec![]);
        let output = render(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let bounds = |label| {
            tree.nodes
                .iter()
                .find(|(_, node)| node.label() == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        let edit = bounds("Edit details in workspace");
        assert!(output.shapes.iter().any(|entry| {
            let egui::Shape::Text(text) = &entry.shape else {
                return false;
            };
            let bounds = text.galley.rect.translate(text.pos.to_vec2());
            text.galley.text() == title
                && entry.clip_rect.contains_rect(bounds)
                && f64::from(bounds.max.y) < edit.y0
        }));
        let pos = egui::pos2(
            ((edit.x0 + edit.x1) / 2.0) as f32,
            ((edit.y0 + edit.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            render(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert!(app.record_detail.is_none() && app.shell.open_plan_editor);
        assert_eq!(app.entity, "selected_plan");
        assert_eq!(app.plan_task, "selected_card");
        assert!(app.plan_draft.is_some() && app.pending.is_none() && app.operations.is_empty());
    }

    #[test]
    fn tray_startup_hides_only_on_the_first_ui_pass() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.hide_on_first_paint = true;

        for expected_hide in [true, false] {
            let output =
                crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| app.render_ui(ui));
            let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
            assert_eq!(
                commands.contains(&egui::ViewportCommand::Visible(false)),
                expected_hide
            );
        }
    }

    #[test]
    fn missing_install_probe_uses_one_recovery_prompt_and_clears_stale_results() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.installation_prompted = false;
        app.response_error = Some(feedback::Failure::new("Projects", "old error"));
        app.report_missing_install("missing root details");

        assert!(app.installation_open);
        assert!(app.installation_prompted);
        assert!(app.installation_error.as_deref() == Some("missing root details"));
        assert!(app.response_error.is_none());

        app.installation_open = false;
        app.report_missing_install("updated root details");
        assert!(
            !app.installation_open,
            "do not reopen a dismissed prompt every probe"
        );
        assert!(app.installation_error.as_deref() == Some("updated root details"));
    }

    #[test]
    fn missing_install_recovery_is_actionable_without_duplicate_footer_status() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = std::path::PathBuf::new();
        app.installation_error = app.install.root_error();
        app.installation_open = true;

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 700.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        assert!(app.installation_open);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Choose Hub folder…"), "{labels:?}");
        assert!(labels.contains(&"Retry connection"));
        assert!(labels.contains(&"Technical details"));
        assert!(labels.contains(&"Hub installation not found"));
        assert!(
            !labels.contains(&"Choose folder"),
            "the footer recovery action is suppressed while the dialog is open"
        );
    }

    #[test]
    fn tray_failure_keeps_an_accessible_persistent_warning_and_explicit_exit() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.drafts.tray_unavailable_close_warning = true;
        let (tx, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "read:active-requests".into(),
            conflict_scope: app.repo.clone(),
            label: "Active requests".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        app.sync_busy();

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 700.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(
            labels
                .iter()
                .any(|label| label.contains("System tray unavailable")),
            "{labels:?}"
        );
        assert!(labels.contains(&"Exit desktop"), "{labels:?}");
        let exit = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some("Exit desktop"))
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing Exit desktop button: {labels:?}"));
        let exit_pos = egui::pos2(
            ((exit.x0 + exit.x1) / 2.0) as f32,
            ((exit.y0 + exit.y1) / 2.0) as f32,
        );
        let mut last_output = None;
        for pressed in [true, false] {
            last_output = Some(crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    events: vec![
                        egui::Event::PointerMoved(exit_pos),
                        egui::Event::PointerButton {
                            pos: exit_pos,
                            button: egui::PointerButton::Primary,
                            pressed,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            ));
        }
        assert!(
            last_output.unwrap().viewport_output[&egui::ViewportId::ROOT]
                .commands
                .contains(&egui::ViewportCommand::Close)
        );
        assert_eq!(app.busy.as_deref(), Some("Active requests"));
        assert_eq!(
            app.operations.len(),
            1,
            "explicit exit does not cancel work"
        );
        drop(tx);
    }

    #[test]
    fn tray_failure_warning_and_exit_action_use_czech_copy() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = settings::Locale::Czech;
        app.drafts.tray_unavailable_close_warning = true;

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 700.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();

        assert!(
            labels
                .iter()
                .any(|label| label.contains("Systémová lišta není k dispozici")),
            "{labels:?}"
        );
        assert!(labels.contains(&"Ukončit desktop"), "{labels:?}");
    }

    #[test]
    fn tray_status_worker_failure_has_persistent_localized_diagnostic() {
        for (locale, expected) in [
            (
                settings::Locale::English,
                "Tray status updates failed. The tray icon and its actions remain available.",
            ),
            (
                settings::Locale::Czech,
                "Aktualizace stavu na liště selhala. Ikona i její akce zůstávají dostupné.",
            ),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            app.tray_status_warning = true;

            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let input = || egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1000.0, 700.0),
                )),
                ..Default::default()
            };
            let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();

            assert!(labels.contains(&expected), "{labels:?}");
        }
    }

    #[test]
    fn missing_install_recovery_uses_czech_copy_when_selected() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = settings::Locale::Czech;
        app.install.root = std::path::PathBuf::new();
        app.installation_error = app.install.root_error();
        app.installation_open = true;

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1000.0, 700.0),
            )),
            ..Default::default()
        };
        let _ = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Vybrat složku Hubu…"), "{labels:?}");
        assert!(labels.contains(&"Zkusit připojení znovu"));
        assert!(labels.contains(&"Technické podrobnosti"));
        assert!(labels.contains(&"Instalaci Hubu se nepodařilo najít"));
    }

    #[test]
    fn window_catalog_translates_common_workspace_and_empty_state_copy() {
        for (english, czech) in [
            ("Workspace", "Pracovní prostor"),
            ("Metrics period", "Období metrik"),
            ("No data loaded", "Nejsou načtena žádná data"),
            ("No matching records", "Žádné odpovídající záznamy"),
            ("Confirm operation", "Potvrdit operaci"),
            ("Select registered project…", "Vybrat registrovaný projekt…"),
            ("Manage projects", "Spravovat projekty"),
        ] {
            assert_eq!(translations::text(settings::Locale::Czech, english), czech);
        }
    }

    #[test]
    fn raster_review_prefills_a_prompt_without_overwriting_existing_text() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Vision review").unwrap();
        app.snapshot = Some(json!({"success": true, "artifacts": []}));
        let ctx = egui::Context::default();

        app.open_raster_review(&ctx);
        assert!(app.prompt.contains("raster diagram"));
        app.prompt = "Ask only about the labels".into();
        app.open_raster_review(&ctx);

        assert_eq!(app.prompt, "Ask only about the labels");
        assert!(app.pending.is_none() && app.operations.is_empty());
    }

    #[test]
    fn confirmed_trace_content_is_visible_without_a_second_reveal_step() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Trace index").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Trace content".into();

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        for (text, expected) in [
            ("retained task input", "retained task input"),
            ("", "No captured characters in this field."),
        ] {
            app.snapshot = Some(json!({
                "success":true,
                "content_page":{"field":"request","offset":0,"total_chars":text.len(),"text":text}
            }));
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = tree
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            assert!(labels.contains(&expected));
            assert_eq!(labels.contains(&"Copy sensitive content"), !text.is_empty());
            assert!(!labels.contains(&"Reveal raw stored content (sensitive)"));
        }
    }

    #[test]
    fn disabled_trace_index_explains_the_gate_and_loads_telemetry_settings() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = PathBuf::from("/nonexistent-telemetry-link-test-installation");
        let (page, view) = view_destination("Trace index").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Trace index".into();
        app.snapshot = Some(json!({"success":true,"enabled":false,"items":[],"total":0}));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(&mut app, vec![]);
        let tree = render(&mut app, vec![])
            .platform_output
            .accesskit_update
            .unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Detailed telemetry is off"));
        assert!(!labels.contains(&"No records returned"));
        let button = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label() == Some("Open telemetry settings")
                    && node.role() == egui::accesskit::Role::Button)
                    .then(|| node.bounds().unwrap())
            })
            .unwrap();
        let pos = egui::pos2(
            ((button.x0 + button.x1) / 2.0) as f32,
            ((button.y0 + button.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            render(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert_eq!(app.current(), "Settings");
        assert_eq!(app.shell.telemetry_focus_view, Some(app.view_id));
        assert!(app.operations.iter().any(|op| op.label == "Settings"));
    }

    #[test]
    fn selected_record_replaces_workspace_with_readable_details() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Activity").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Activity".into();
        app.snapshot = Some(json!({
            "success":true,
            "events":[{"seq":41,"kind":"event","agent":"codex","action":"local_ai_task","success":true,"duration_ms":12}]
        }));
        app.record_detail = Some(json!({
            "seq":41,
            "kind":"event",
            "agent":"codex",
            "action":"local_ai_task",
            "input":"retained task input",
            "output":"retained task output"
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let render = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1600.0, 900.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let output = render(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Back to Activity"));
        assert!(labels.contains(&"retained task input"));
        assert!(labels.contains(&"retained task output"));
        assert!(!labels.contains(&"Read task input"));
        assert!(!labels.contains(&"Read task output"));
        assert!(!labels.contains(&"Records"));

        let bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Back to Activity"))
                .then(|| node.bounds().unwrap())
            })
            .unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = render(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        let output = render(&mut app, vec![]);
        assert!(
            app.record_detail.is_none(),
            "Back action should close record detail"
        );
        assert_eq!(app.current(), "Activity");
        assert_eq!(app.snapshot.as_ref().unwrap()["events"][0]["seq"], 41);
        let _ = output;
    }

    #[test]
    fn task_payload_actions_are_directly_available_from_activity_detail() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Activity").unwrap();
        assert!(app.navigate(page, view));
        app.record_detail = Some(json!({
            "seq":42,
            "kind":"event",
            "agent":"codex",
            "action":"local_ai_task",
            "trace_id":"trace-task-42"
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 800.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Read task input"));
        assert!(labels.contains(&"Read task output"));
        assert!(labels.contains(&"Open trace for input/output"));

        let bounds = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Read task input"))
                .then(|| node.bounds().unwrap())
            })
            .unwrap();
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 800.0),
                    )),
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
                |ui| app.render_ui(ui),
            );
        }
        assert_eq!(app.current(), "Trace index");
        assert_eq!(app.trace_content_field, "request");
        let pending = app.pending.as_ref().expect("explicit content confirmation");
        assert_eq!(pending.label, "Read locally retained task input");
        assert_eq!(pending.payload["args"]["field"], "request");

        let mut output_app = Desktop::new();
        output_app.auto_probe = false;
        let (page, view) = view_destination("Activity").unwrap();
        assert!(output_app.navigate(page, view));
        assert!(output_app.open_linked_trace_content("trace-task-42".into(), "output"));
        assert_eq!(output_app.trace_content_field, "output");
        assert_eq!(
            output_app.pending.as_ref().unwrap().payload["args"]["field"],
            "output"
        );
    }

    #[test]
    fn a_background_read_does_not_make_another_view_look_like_it_is_loading() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Endpoint analytics").unwrap();
        app.navigate(page, view);
        let (_sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "test:requests".into(),
            conflict_scope: app.repo.clone(),
            label: "Requests".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        app.latest_view_read = Some((app.scope_id, app.view_id.wrapping_sub(1), 1));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"No data loaded"));
        assert!(!labels.contains(&"Loading current state…"));
    }

    #[test]
    fn summary_only_views_keep_period_selection_without_an_inventory_filter() {
        for target in ["Telemetry report", "Laya"] {
            for loaded in [false, true] {
                let mut app = Desktop::new();
                app.auto_probe = false;
                app.service = Some(true);
                let (page, view) = view_destination(target).unwrap();
                app.navigate(page, view);
                if loaded {
                    app.snapshot_view = target.into();
                    app.snapshot = Some(json!({
                        "success":true,
                        "observability":{"data_available":true,"scope":"process"}
                    }));
                }
                let ctx = egui::Context::default();
                theme::install(&ctx);
                ctx.enable_accesskit();
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 500.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let tree = output.platform_output.accesskit_update.unwrap();
                let period = tree
                    .nodes
                    .iter()
                    .map(|(_, node)| node)
                    .find(|node| {
                        node.role() == egui::accesskit::Role::ComboBox
                            && node.value() == Some("Since restart")
                    })
                    .unwrap_or_else(|| panic!("{target} lost Metrics period; loaded={loaded}"));
                assert!(!period.is_disabled());
                assert!(!period.labelled_by().is_empty());
                let bounds = period.bounds().unwrap();
                assert!(bounds.x0 >= 0.0 && bounds.x1 <= 800.0 && bounds.y1 <= 500.0);
                assert!(tree.nodes.iter().any(|(_, node)| {
                    node.label().or_else(|| node.value()) == Some("Metrics period")
                }));
                assert!(!tree
                    .nodes
                    .iter()
                    .any(|(_, node)| { node.label().or_else(|| node.value()) == Some("Filter") }));
                assert!(!app.raw_view);
                assert!(app.operations.is_empty());
            }
        }
    }

    #[test]
    fn workspace_tab_exits_technical_results_and_preserves_project_draft() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let (page, view) = view_destination("Project config").unwrap();
        app.navigate(page, view);
        app.project_config_baseline = Some(json!({}));
        app.project_config_exclude_paths = "keep-this-draft".into();
        app.project_config_revision = "a".repeat(64);
        app.snapshot_view = "Project config".into();
        app.snapshot = Some(json!({"success":true}));
        app.raw_view = true;
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(800.0, 500.0),
        ));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some("Workspace"))
                    .then(|| node.bounds().unwrap())
            })
            .expect("Workspace selector remains accessible above technical results");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) * 0.5) as f32,
            ((bounds.y0 + bounds.y1) * 0.5) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect,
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
                |ui| app.render_ui(ui),
            );
        }
        assert!(
            !app.raw_view,
            "Workspace must reopen the form after technical inspection"
        );
        assert_eq!(app.project_config_exclude_paths, "keep-this-draft");
        assert_eq!(app.project_config_revision, "a".repeat(64));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn board_cards_stack_vertically_inside_separate_columns() {
        for (width, height) in [(1200.0, 1000.0), (800.0, 500.0)] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.repo = "/repo".into();
            let (page, view) = view_destination("Plan board").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Plan board".into();
            app.snapshot = Some(json!({"success":true,"columns":{
                "planned":[{"title":"First planned card"},{"title":"Second planned card"}],
                "blocked":[{"title":"Blocked card"}]
            }}));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, height),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let tree = output.platform_output.accesskit_update.unwrap();
            let bounds = |label| {
                tree.nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(label))
                        .then(|| node.bounds().unwrap())
                    })
                    .expect("Board card is accessible")
            };
            let first = bounds("First planned card");
            let second = bounds("Second planned card");
            let blocked = bounds("Blocked card");
            assert!((first.x0 - second.x0).abs() < 1.0);
            assert!(
                second.y0 >= first.y1,
                "Cards must not overlap or share a row"
            );
            assert!(blocked.x0 > first.x1, "States occupy separate columns");
            assert!(
                second.y1 < f64::from(height) - 24.0,
                "The compact window must leave space for task content: {second:?}, window {width}x{height}"
            );
        }
    }

    #[test]
    fn overview_drilldowns_do_not_escape_pending_confirmation() {
        for (root, drilldown) in [("", "Active now"), ("/repo", "Active API requests")] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.repo = root.into();
            app.busy = Some("Loading Overview".into());
            let payload = request("write", json!({}));
            app.pending = Some(Pending {
                label: "Review write".into(),
                payload: payload.clone(),
            });
            app.snapshot_view = "Overview".into();
            app.snapshot = Some(serde_json::json!({"success": true}));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let screen_rect = Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1400.0, 1000.0),
            ));
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let bounds = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.role() == egui::accesskit::Role::Button
                        && node.label() == Some(drilldown))
                    .then(|| node.bounds().unwrap())
                })
                .unwrap_or_else(|| panic!("Overview drilldown {drilldown} should be accessible"));
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect,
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
                    |ui| app.render_ui(ui),
                );
            }
            assert_eq!(
                app.current(),
                "Overview",
                "{drilldown} escaped confirmation"
            );
            assert_eq!(app.repo, root);
            assert_eq!(app.busy.as_deref(), Some("Loading Overview"));
            let pending = app.pending.as_ref().expect("Confirmation must remain open");
            assert_eq!(pending.label, "Review write");
            assert_eq!(pending.payload, payload);
            assert!(
                app.operations.is_empty(),
                "{drilldown} dispatched an operation"
            );
            assert!(app.background_results.is_empty());
        }
    }

    #[test]
    fn escape_cancels_pending_confirmation_without_dispatch() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.pending = Some(Pending {
            label: "Delete project".into(),
            payload: request("project", serde_json::json!({"confirmed": true})),
        });
        let ctx = egui::Context::default();

        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                events: vec![egui::Event::Key {
                    key: egui::Key::Escape,
                    physical_key: Some(egui::Key::Escape),
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                }],
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );

        assert!(app.pending.is_none());
        assert!(app.busy.is_none());
        assert!(app.operations.is_empty());
        assert_eq!(app.status, "Operation cancelled before dispatch.");
    }

    #[test]
    fn ui_async_close_without_tray_is_vetoed_while_operation_is_busy() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (tx, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "mutation:lifecycle:\"restart\"".into(),
            conflict_scope: app.repo.clone(),
            label: "Restart Hub".into(),
            mutating: true,
            lifecycle_restart: true,
            receiver,
        });
        app.sync_busy();
        let ctx = egui::Context::default();
        let mut input = egui::RawInput::default();
        input
            .viewports
            .get_mut(&egui::ViewportId::ROOT)
            .unwrap()
            .events
            .push(egui::ViewportEvent::Close);

        let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        assert!(output.viewport_output[&egui::ViewportId::ROOT]
            .commands
            .contains(&egui::ViewportCommand::CancelClose));
        assert_eq!(app.busy.as_deref(), Some("Restart Hub"));
        assert_eq!(app.operations.len(), 1, "close must not claim cancellation");
        assert!(app.drafts.tray_unavailable_close_warning);
        drop(tx);
    }

    #[test]
    fn project_inventory_paging_responds_to_next_and_previous_clicks() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Projects").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Projects".into();
        app.snapshot = Some(json!({
            "success": true,
            "enabled": true,
            "paused": false,
            "projects": (0..101).map(|index| json!({
                "root": format!("/project-{index:03}"),
                "project": format!("Project {index:03}"),
                "status": "ready",
                "phase": "rag"
            })).collect::<Vec<_>>()
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let screen_rect = Some(egui::Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(1400.0, 1600.0),
        ));
        let input = egui::RawInput {
            screen_rect,
            ..Default::default()
        };
        let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let next = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button && node.label() == Some("Next page"))
                    .then(|| node.bounds().unwrap())
            })
            .expect("Next page button should be accessible");
        let click = |ctx: &egui::Context, app: &mut Desktop, bounds: egui::accesskit::Rect| {
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let pointer = |pressed| egui::Event::PointerButton {
                pos,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: egui::Modifiers::NONE,
            };
            let down = egui::RawInput {
                screen_rect,
                events: vec![egui::Event::PointerMoved(pos), pointer(true)],
                ..Default::default()
            };
            let _ = crate::run_ui_frame(ctx, down, |ui| app.render_ui(ui));
            let up = egui::RawInput {
                screen_rect,
                events: vec![egui::Event::PointerMoved(pos), pointer(false)],
                ..Default::default()
            };
            let _ = crate::run_ui_frame(ctx, up, |ui| app.render_ui(ui));
        };

        click(&ctx, &mut app, next);
        assert_eq!(app.project_page, 1, "Next page click advances inventory");

        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let previous = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Previous page"))
                .then(|| node.bounds().unwrap())
            })
            .expect("Previous page button should be accessible");
        click(&ctx, &mut app, previous);
        assert_eq!(
            app.project_page, 0,
            "Previous page click returns to first page"
        );
    }

    #[test]
    fn endpoint_analytics_exposes_latency_and_traffic_benchmarks() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Endpoint analytics").unwrap();
        app.page = page;
        app.view = view;
        app.snapshot_view = "Endpoint analytics".into();
        app.snapshot = Some(json!({"items":[
            {"name":"http.read","type":"endpoint","calls":10,"success_rate":99.0,
             "p50_ms":10.0,"p95_ms":20.0,"p99_ms":30.0},
            {"name":"mcp.unknown","type":"mcp","calls":2,"p95_ms":5.0}
        ]}));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1400.0, 1000.0),
                )),
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashSet<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect();
        assert!(labels.contains("Latency · highest p95"));
        assert!(labels.contains("Traffic · most calls"));
        assert!(labels.contains("HTTP · http.read"));
        assert!(labels.iter().any(|label| label.contains("success unknown")));
    }

    #[test]
    fn stop_and_restart_require_explicit_lifecycle_confirmation() {
        for action in ["stop", "restart"] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.lifecycle(&egui::Context::default(), action);

            let pending = app.pending.expect("lifecycle action needs confirmation");
            assert!(pending.label.to_lowercase().contains(action));
            assert!(pending.label.contains("may interrupt active work"));
            assert_eq!(pending.payload["op"], "lifecycle");
            assert_eq!(pending.payload["args"]["action"], action);
            assert_eq!(pending.payload["args"]["confirmed"], true);
            assert!(app.busy.is_none(), "dispatch waits for user confirmation");
        }
    }

    #[test]
    fn task_contract_inputs_expose_accesskit_names() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let (page, view) = view_destination("Tasks").unwrap();
        app.navigate(page, view);
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        app.shell.expanded_actions = true;
        ctx.data_mut(|data| {
            data.insert_temp(
                egui::Id::unique(("task_contract_composer", app.scope_id, &app.entity)),
                true,
            )
        });

        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashMap<_, _> = update
            .nodes
            .iter()
            .filter_map(|(id, node)| node.value().map(|value| (*id, value.to_owned())))
            .collect();
        let input_names: Vec<_> = update
            .nodes
            .iter()
            .filter(|(_, node)| {
                matches!(
                    node.role(),
                    egui::accesskit::Role::TextInput | egui::accesskit::Role::MultilineTextInput
                )
            })
            .flat_map(|(_, node)| node.labelled_by().iter())
            .filter_map(|id| labels.get(id))
            .map(String::as_str)
            .collect();

        assert!(
            input_names.contains(&"Goal"),
            "input names: {input_names:?}"
        );
        assert!(
            input_names.contains(&"Acceptance criteria (one per line)"),
            "input names: {input_names:?}"
        );
        assert!(
            input_names.contains(&"SLO profile (optional JSON object)"),
            "input names: {input_names:?}"
        );
    }

    #[test]
    fn project_config_inputs_expose_accesskit_names() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let (page, view) = view_destination("Project config").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Project config".into();
        app.snapshot = Some(serde_json::json!({"success":true,"sources":[]}));
        app.project_config_baseline = Some(serde_json::json!({
            "exclude_paths": [], "force_include_paths": [], "model_profile": "balanced"
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: std::collections::HashMap<_, _> = update
            .nodes
            .iter()
            .filter_map(|(id, node)| node.value().map(|value| (*id, value.to_owned())))
            .collect();
        let input_names: Vec<_> = update
            .nodes
            .iter()
            .filter(|(_, node)| {
                matches!(
                    node.role(),
                    egui::accesskit::Role::TextInput | egui::accesskit::Role::MultilineTextInput
                )
            })
            .flat_map(|(_, node)| node.labelled_by().iter())
            .filter_map(|id| labels.get(id))
            .map(String::as_str)
            .collect();

        assert!(input_names.contains(&"Excluded paths"));
        assert!(input_names.contains(&"Always include"));
    }

    #[test]
    fn instruction_review_copy_controls_identify_their_content_at_each_width() {
        for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.repo = "/repo".into();
            let (page, view) = view_destination("Instruction compression").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Instruction review".into();
            app.snapshot = Some(
                json!({"success":true,"source":"Notes.md","status":"reviewed", "original_bytes":15,"candidate_bytes":11,"manifest_sha256":"fixture-digest","original":"Original sample","candidate":"New sample"}),
            );
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            ctx.data_mut(|data| {
                data.insert_temp(
                    egui::Id::unique(("workspace_panel", app.scope_id, app.current())),
                    false,
                )
            });
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let labels: Vec<_> = update
                .nodes
                .iter()
                .filter(|(_, node)| node.role() == egui::accesskit::Role::Button)
                .filter_map(|(_, node)| node.label())
                .collect();
            for expected in ["Copy original text", "Copy candidate text"] {
                assert_eq!(
                    labels.iter().filter(|label| **label == expected).count(),
                    1,
                    "Expected one {expected} at {size:?}, buttons: {labels:?}"
                );
            }
            assert!(!labels.contains(&"Copy text"));
            let bounds = |expected: &str| {
                update
                    .nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(expected))
                        .then(|| node.bounds().unwrap())
                    })
                    .unwrap()
            };
            let original = bounds("Copy original text");
            let candidate = bounds("Copy candidate text");
            assert!(original.x0 >= 0.0 && original.x1 <= size.x as f64);
            assert!(candidate.x0 >= 0.0 && candidate.x1 <= size.x as f64);
            if size.x == 800.0 {
                assert!(
                    (candidate.x0 - original.x0).abs() < 5.0 && candidate.y0 > original.y1,
                    "Narrow comparison must stack the reviewed texts: {original:?} {candidate:?}"
                );
            } else {
                assert!(
                    candidate.x0 > original.x1 && (candidate.y0 - original.y0).abs() < 5.0,
                    "Wide comparison should put texts side by side: {original:?} {candidate:?}"
                );
            }
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn request_table_shows_localized_operation_failure_before_http_details() {
        for (locale, action_title, outcome) in [
            (settings::Locale::English, "Hub status", "Failed"),
            (settings::Locale::Czech, "Stav Hubu", "Selhalo"),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            let (page, view) = view_destination("Requests").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Requests".into();
            app.snapshot = Some(json!({
                "timeline": [{
                    "request_id": "request-1",
                    "action": "local_ai_status",
                    "success": false,
                    "status_code": 200
                }]
            }));

            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 760.0),
                )),
                ..Default::default()
            };
            let output = crate::run_ui_frame(&ctx, input, |ui| app.render_ui(ui));
            let update = output.platform_output.accesskit_update.unwrap();
            let text: Vec<_> = update
                .nodes
                .iter()
                .flat_map(|(_, node)| [node.label(), node.value()])
                .flatten()
                .collect();
            assert!(text.contains(&action_title));
            assert!(text.contains(&outcome));
            assert!(!text.contains(&"request-1"));
            assert!(!text.contains(&"Failed · HTTP 200"));
        }
    }

    #[test]
    fn request_filters_apply_to_loaded_timeline_rows_before_render() {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let mut app = Desktop::new();
        app.auto_probe = false;
        let (page, view) = view_destination("Requests").unwrap();
        app.navigate(page, view);
        app.snapshot_view = "Requests".into();
        app.request_status = "failed".into();
        app.request_action = "read".into();
        app.request_period = "3600".into();
        app.snapshot = Some(json!({
            "timeline": [
                {"request_id":"failed-read-recent","action":"read","success":false,"status_code":503,"created_at":now - 10,"duration_ms":171},
                {"request_id":"success-read-recent","action":"read","success":true,"status_code":200,"created_at":now - 10,"duration_ms":172},
                {"request_id":"failed-write-recent","action":"write","success":false,"status_code":503,"created_at":now - 10,"duration_ms":173},
                {"request_id":"failed-read-old","action":"read","success":false,"status_code":503,"created_at":now - 3_601,"duration_ms":174}
            ]
        }));

        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
        let update = output.platform_output.accesskit_update.unwrap();
        let visible: Vec<_> = update
            .nodes
            .iter()
            .flat_map(|(_, node)| [node.label(), node.value()])
            .flatten()
            .collect();

        assert!(visible.contains(&"171"));
        assert!(!visible.contains(&"172"));
        assert!(!visible.contains(&"173"));
        assert!(!visible.contains(&"174"));
    }

    #[test]
    fn request_table_distinguishes_missing_collection_from_empty_results() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));

        for (response, expected) in [
            (
                json!({"success":true}),
                "Response did not include the expected record collection.",
            ),
            (json!({"success":true,"timeline":[]}), "No records returned"),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            let (page, view) = view_destination("Requests").unwrap();
            app.navigate(page, view);
            app.snapshot_view = "Requests".into();
            app.snapshot = Some(response);

            let output = crate::run_ui_frame(&ctx, Default::default(), |ui| app.render_ui(ui));
            let update = output.platform_output.accesskit_update.unwrap();
            assert!(
                update.nodes.iter().any(|(_, node)| {
                    node.label() == Some(expected) || node.value() == Some(expected)
                }),
                "expected visible state {expected:?}"
            );
        }
    }

    #[test]
    fn rendered_native_views_name_every_interactive_control() {
        for locale in [settings::Locale::English, settings::Locale::Czech] {
            for size in [egui::vec2(800.0, 500.0), egui::vec2(1200.0, 760.0)] {
                for appearance in [settings::Appearance::Light, settings::Appearance::Dark] {
                    assert_accessible_views(size, appearance, locale);
                }
            }
        }
    }

    fn assert_accessible_views(
        size: egui::Vec2,
        appearance: settings::Appearance,
        locale: settings::Locale,
    ) {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.appearance = appearance;
        app.locale = locale;
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.set_theme(appearance.preference());
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));

        for (page, (_, views)) in PAGES.iter().enumerate() {
            for (view, title) in views.iter().enumerate() {
                app.navigate(page, view);
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                );
                let update = output.platform_output.accesskit_update.unwrap();
                let unnamed: Vec<_> = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        matches!(
                            node.role(),
                            egui::accesskit::Role::Button
                                | egui::accesskit::Role::CheckBox
                                | egui::accesskit::Role::TextInput
                                | egui::accesskit::Role::MultilineTextInput
                                | egui::accesskit::Role::ComboBox
                        ) && node.labelled_by().is_empty()
                            && node.label().is_none_or(str::is_empty)
                    })
                    .map(|(_, node)| (node.role(), node.label().unwrap_or_default().to_owned()))
                    .collect();
                let unlabelled_inputs: Vec<_> = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        matches!(
                            node.role(),
                            egui::accesskit::Role::TextInput
                                | egui::accesskit::Role::MultilineTextInput
                        ) && node.labelled_by().is_empty()
                    })
                    .map(|(_, node)| (node.role(), node.label().unwrap_or_default().to_owned()))
                    .collect();
                assert!(
                    unnamed.is_empty(),
                    "{title} has unnamed controls at {size:?} in {}: {unnamed:?}",
                    appearance.label()
                );
                assert!(
                    unlabelled_inputs.is_empty(),
                    "{title} has text inputs without linked labels at {size:?} in {}: {unlabelled_inputs:?}",
                    appearance.label()
                );
            }
        }
    }

    #[test]
    fn live_sse_follow_is_opt_in_and_pauses_when_unfocused() {
        let mut app = Desktop::new();
        let (page, view) = view_destination("Agent event stream").unwrap();
        app.navigate(page, view);
        app.auto_probe = false;
        app.last_live = Instant::now() - Duration::from_secs(2);
        let ctx = egui::Context::default();

        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(app.busy.is_none(), "live SSE must be opt-in");

        app.auto_live = true;
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: false,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(app.busy.is_none(), "unfocused windows must pause live SSE");
    }

    #[test]
    fn activity_follow_is_opt_in_and_pauses_when_unfocused() {
        let mut app = Desktop::new();
        let (page, view) = view_destination("Activity").unwrap();
        app.navigate(page, view);
        app.auto_probe = false;
        app.last_live = Instant::now() - Duration::from_secs(2);
        let ctx = egui::Context::default();

        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(app.busy.is_none(), "Activity follow must be opt-in");

        app.activity_follow = true;
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: false,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );
        assert!(
            app.busy.is_none(),
            "unfocused windows must pause Activity follow"
        );
    }

    #[test]
    fn active_request_pager_requires_a_fresh_snapshot_and_another_page() {
        let mut app = Desktop::new();
        let (page, view) = view_destination("Active requests").unwrap();
        app.navigate(page, view);
        app.auto_probe = false;
        app.service = Some(true);
        app.snapshot_view = "Active requests".into();
        app.snapshot = Some(json!({
            "observability": {
                "enabled": true,
                "active_request_count": 30,
                "active_requests": [{"request_id":"request-24"}, {"request_id":"request-25"}],
                "active_requests_offset": 24,
                "active_requests_has_more": false
            },
            "dependency_status": {"telemetry.summary": {"stale": false, "degraded": false}}
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let input = || egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1200.0, 800.0),
            )),
            ..Default::default()
        };
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let labels = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = labels
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(
            labels
                .iter()
                .any(|label| label.contains("Running now: 30 · On this page: 2")),
            "{labels:?}"
        );
        assert!(labels.contains(&"Page 2"), "{labels:?}");
        assert!(labels.contains(&"Previous"), "{labels:?}");
        assert!(labels.contains(&"Next"), "{labels:?}");

        app.snapshot.as_mut().unwrap()["observability"]["active_requests_offset"] = json!(999_984);
        app.snapshot.as_mut().unwrap()["observability"]["active_requests_has_more"] = json!(true);
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        let next = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some("Next"))
            .map(|(_, node)| node)
            .expect("Next page button");
        assert!(
            next.is_disabled(),
            "Next must not exceed the API offset bound"
        );

        for (stale, enabled) in [(true, true), (false, false)] {
            app.snapshot.as_mut().unwrap()["snapshot_stale"] = json!(stale);
            app.snapshot.as_mut().unwrap()["observability"]["enabled"] = json!(enabled);
            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            assert!(tree.nodes.iter().all(|(_, node)| {
                !node.label().or_else(|| node.value()).is_some_and(|text| {
                    text.starts_with("Running now:") || matches!(text, "Previous" | "Next")
                })
            }));
        }

        for (total, loaded, has_more) in [(0, 0, false), (5, 5, false), (25, 24, true)] {
            app.snapshot.as_mut().unwrap()["observability"] = json!({
                "enabled": true,
                "active_request_count": total,
                "active_requests": (0..loaded).map(|id| json!({"request_id": id.to_string()})).collect::<Vec<_>>(),
                "active_requests_offset": 0,
                "active_requests_has_more": has_more
            });
            let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
            let tree = output.platform_output.accesskit_update.unwrap();
            let summary = if total == loaded {
                format!("Running now: {total}")
            } else {
                format!("Running now: {total} · On this page: {loaded}")
            };
            assert_eq!(
                tree.nodes
                    .iter()
                    .filter(|(_, node)| {
                        node.role() == egui::Role::Label
                            && node.label().or_else(|| node.value()) == Some(&summary)
                    })
                    .count(),
                1,
                "one authoritative request summary for {total} active requests"
            );
            assert_eq!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some("Page 1")),
                has_more,
                "pager visibility for {total} active requests"
            );
            assert_eq!(
                tree.nodes
                    .iter()
                    .any(|(_, node)| node.label() == Some("Next") && !node.is_disabled()),
                has_more,
                "next page availability for {total} active requests"
            );
            if total == 0 {
                assert!(
                    !tree.nodes.iter().any(|(_, node)| {
                        node.label().or_else(|| node.value())
                            == Some("Activity changed; this page is empty.")
                    }),
                    "page one must keep its authoritative zero-count state"
                );
            }
        }
        app.snapshot.as_mut().unwrap()["observability"] = json!({
            "enabled": true,
            "active_request_count": 10,
            "active_requests": [],
            "active_requests_offset": 24,
            "active_requests_has_more": false
        });
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(
            tree.nodes
                .iter()
                .any(|(_, node)| node.label().or_else(|| node.value()) == Some("Page 2")),
            "page 2 accessible text missing"
        );
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Activity changed; this page is empty.")
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Return to page 1") && !node.is_disabled()
        }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("No active requests")
        }));
        assert!(
            app.operations.is_empty(),
            "Rendering a page must not dispatch requests"
        );

        app.snapshot.as_mut().unwrap()["observability"] = json!({
            "enabled": true,
            "active_request_count": 0,
            "active_requests": [],
            "active_requests_offset": 48,
            "active_requests_has_more": false
        });
        let output = crate::run_ui_frame(&ctx, input(), |ui| app.render_ui(ui));
        let tree = output.platform_output.accesskit_update.unwrap();
        assert!(tree
            .nodes
            .iter()
            .any(|(_, node)| { node.label().or_else(|| node.value()) == Some("Page 3") }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Activity changed; this page is empty.")
        }));
        assert!(tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Return to page 1") && !node.is_disabled()
        }));
        assert!(!tree.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("No active requests")
        }));
        assert!(app.operations.is_empty(), "recovery stays manual");

        let return_bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label().or_else(|| node.value()) == Some("Return to page 1"))
            .and_then(|(_, node)| node.bounds())
            .expect("Return to page 1 button bounds");
        let pos = egui::pos2(
            ((return_bounds.x0 + return_bounds.x1) / 2.0) as f32,
            ((return_bounds.y0 + return_bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 800.0),
                    )),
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
                |ui| app.render_ui(ui),
            );
        }
        let request = app.current_read_request();
        let (expected_key, expected_mutating) = request_operation_key(&request);
        assert_eq!(app.active_requests_offset, 0);
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], 0);
        assert_eq!(request["args"]["limit"], 24);
        assert!(!expected_mutating);
        assert_eq!(app.operations.len(), 1, "button and live follow coalesce");
        assert_eq!(app.operations[0].label, "Active requests");
        assert_eq!(app.operations[0].key, expected_key);
        assert!(!app.operations[0].mutating);
    }

    #[test]
    fn active_request_page_one_click_does_not_duplicate_due_follow() {
        let mut app = Desktop::new();
        let (page, view) = view_destination("Active requests").unwrap();
        assert!(app.navigate(page, view));
        app.auto_probe = false;
        app.active_requests_follow = true;
        app.service = Some(true);
        app.snapshot_view = "Active requests".into();
        app.snapshot = Some(json!({
            "observability": {
                "enabled": true,
                "active_request_count": 25,
                "active_requests": [],
                "active_requests_offset": 24,
                "active_requests_has_more": false
            },
            "dependency_status": {"telemetry.summary": {"stale": false, "degraded": false}}
        }));

        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let input = |events| egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1200.0, 800.0),
            )),
            focused: true,
            events,
            ..Default::default()
        };
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(&ctx, input(events), |ui| app.render_ui(ui))
        };

        let initial = frame(&mut app, vec![]);
        let tree = initial.platform_output.accesskit_update.unwrap();
        let button = tree
            .nodes
            .iter()
            .find(|(_, node)| node.label() == Some("Return to page 1"))
            .expect("Return to page 1 button");
        assert!(!button.1.is_disabled());
        let bounds = button.1.bounds().expect("Return to page 1 bounds");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );

        let timer = egui::Id::unique("active_requests_auto_refresh");
        ctx.data_mut(|data| data.insert_temp(timer, Instant::now() + Duration::from_secs(60)));
        for pressed in [true, false] {
            frame(
                &mut app,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }

        ctx.data_mut(|data| data.insert_temp(timer, Instant::now() - Duration::from_secs(3)));
        frame(&mut app, vec![]);

        let request = app.current_read_request();
        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], 0);
        assert_eq!(request["args"]["limit"], 24);
        assert_eq!(app.active_requests_offset, 0);
        assert_eq!(
            app.operations.len(),
            1,
            "due follow must not duplicate the click read"
        );
        assert_eq!(app.operations[0].label, "Active requests");
        assert!(!app.operations[0].mutating);
    }

    #[test]
    fn active_requests_auto_refresh_is_focused_idle_and_keeps_the_current_read_page() {
        let mut app = Desktop::new();
        assert!(app.active_requests_follow, "follow live defaults on");
        app.auto_probe = false;
        app.install.root = PathBuf::from("/nonexistent-active-requests-refresh-test-installation");
        let ctx = egui::Context::default();
        let timer = egui::Id::unique("active_requests_auto_refresh");
        ctx.data_mut(|data| {
            data.insert_temp(timer, Instant::now() - Duration::from_secs(3));
        });
        let frame = |app: &mut Desktop, focused| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    focused,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };

        assert_ne!(app.current(), "Active requests");
        frame(&mut app, true);
        assert!(
            app.operations.is_empty(),
            "other views must not auto-refresh"
        );

        let (page, view) = view_destination("Active requests").unwrap();
        assert!(app.navigate(page, view));
        app.active_requests_offset = 24;
        frame(&mut app, false);
        assert!(app.operations.is_empty(), "unfocused refresh must pause");

        app.busy = Some("Existing read".into());
        frame(&mut app, true);
        assert!(app.operations.is_empty(), "refresh must wait while busy");

        app.busy = None;
        frame(&mut app, true);
        assert_eq!(app.operations.len(), 1);
        let operation = &app.operations[0];
        let request = app.current_read_request();
        assert!(!operation.mutating, "automatic refresh must stay read-only");
        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["view"], "Active requests");
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], 24);
        assert_eq!(request["args"]["limit"], 24);
        assert_eq!(operation.key, crate::request_operation_key(&request).0);

        let request_count = app.next_request_id;
        frame(&mut app, true);
        assert_eq!(
            app.next_request_id, request_count,
            "same interval must not dispatch another read"
        );
        assert!(
            app.operations.len() <= 1,
            "same interval must not leave duplicate reads pending"
        );
        assert!(app.deferred_read_refresh.is_none());

        let mut disabled = Desktop::new();
        disabled.auto_probe = false;
        disabled.active_requests_follow = false;
        disabled.install.root =
            PathBuf::from("/nonexistent-active-requests-refresh-disabled-test-installation");
        let (page, view) = view_destination("Active requests").unwrap();
        assert!(disabled.navigate(page, view));
        let disabled_ctx = egui::Context::default();
        disabled_ctx.data_mut(|data| {
            data.insert_temp(timer, Instant::now() - Duration::from_secs(3));
        });
        crate::run_ui_frame(
            &disabled_ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| disabled.render_ui(ui),
        );
        assert!(
            disabled.operations.is_empty(),
            "disabled Follow live must pause refresh"
        );
    }

    #[test]
    fn due_active_requests_follow_precedes_due_generic_probe() {
        let mut app = Desktop::new();
        app.install.root = PathBuf::from("/nonexistent-active-requests-priority-test-installation");
        app.service = Some(true);
        app.last_probe = Instant::now() - Duration::from_secs(31);
        let (page, view) = view_destination("Active requests").unwrap();
        assert!(app.navigate(page, view));

        let ctx = egui::Context::default();
        let timer = egui::Id::unique("active_requests_auto_refresh");
        ctx.data_mut(|data| {
            data.insert_temp(timer, Instant::now() - Duration::from_secs(3));
        });
        crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: true,
                ..Default::default()
            },
            |ui| app.render_ui(ui),
        );

        assert_eq!(app.operations.len(), 1, "only one read should be submitted");
        assert_eq!(app.operations[0].label, "Active requests");
        assert!(!app.operations[0].mutating);
        let request = app.current_read_request();
        assert_eq!(request["op"], "read");
        assert_eq!(request["args"]["view"], "Active requests");
        assert_eq!(request["args"]["period"], "process");
        assert_eq!(request["args"]["offset"], app.active_requests_offset);
        assert_eq!(request["args"]["limit"], 24);
    }
}
