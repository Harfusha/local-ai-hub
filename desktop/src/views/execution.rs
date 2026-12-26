use super::*;
#[path = "i18n/execution.rs"]
mod translations;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Part {
    Status,
    Problems,
    Contract,
    Publish,
    Finish,
}

fn valid_id(id: &str) -> bool {
    !id.is_empty() && id.trim() == id
}

fn matches_execution(snapshot: &Value, id: &str) -> bool {
    valid_id(id)
        && snapshot["success"] == true
        && snapshot["completion"]["task_id"].as_str() == Some(id)
        && snapshot["completion"]["execution"].is_object()
}

#[derive(Debug, PartialEq, Eq)]
struct PlanPage {
    first: i64,
    last: i64,
    total: i64,
    previous: Option<i64>,
    next: Option<i64>,
}

fn checked_plan_page(
    offset: i64, total: i64, rows: usize, has_more: bool, next_offset: Option<i64>,
    requested: i64, read_ready: bool,
) -> Option<PlanPage> {
    if !(0..=i32::MAX as i64).contains(&offset) || total < 0 || rows > 64 {
        return None;
    }
    let rows = rows as i64;
    let remaining = total.saturating_sub(offset).min(64).max(0);
    let end = offset + rows;
    if rows != remaining || has_more != (end < total)
        || next_offset != has_more.then_some(end) {
        return None;
    }
    let current = read_ready && offset == requested;
    Some(PlanPage {
        first: if rows == 0 { 0 } else { offset + 1 },
        last: if rows == 0 { 0 } else { end },
        total,
        previous: (current && offset >= 64).then_some(offset.saturating_sub(64)),
        next: next_offset.filter(|&value| current && value <= i32::MAX as i64),
    })
}

fn plan_page(snapshot: &Value, id: &str, requested: i64, read_ready: bool) -> Option<PlanPage> {
    let execution = &snapshot["execution"];
    if snapshot["success"] != true || snapshot["plan_id"].as_str() != Some(id)
        || execution["execution_snapshot_id"].as_str().is_none_or(str::is_empty) {
        return None;
    }
    let page = &execution["task_page"];
    if page["limit"].as_i64() != Some(64) {
        return None;
    }
    let next_offset = match page.get("next_offset")? {
        Value::Null => None,
        value => Some(value.as_i64()?),
    };
    checked_plan_page(
        page["offset"].as_i64()?, page["total"].as_i64()?,
        execution["tasks"].as_array()?.len(), page["has_more"].as_bool()?, next_offset,
        requested, read_ready && execution["status"] == "snapshot",
    )
}

#[derive(Clone)]
pub(crate) struct State {
    part: Part,
    discard: bool,
    graph_reason: String,
    finish_reason: String,
    work_center_offset: i64,
    work_center_receipt_offset: i64,
    plan_task_offset: i64,
    graph_patch: String,
    steering_id: String,
    steering_spec_path: String,
    steering_spec_content: String,
    steering_criteria: String,
    steering_plan_revision: String,
    steering_spec_revision: String,
    steering_summary: String,
    steering_execution_patch: String,
    problem_id: String,
    problem_title: String,
    problem_criterion: String,
    share_problem: bool,
    disposition_id: String,
    disposition_decision_id: String,
    disposition_action: String,
    disposition_reason: String,
    disposition_reviewer: String,
    disposition_signature: String,
    publication_revision: String,
    publication_digest: String,
    publication_operation_id: String,
    publication_preview: Option<Value>,
}

impl Default for State {
    fn default() -> Self {
        Self {
            part: Part::Status,
            discard: false,
            graph_reason: String::new(),
            finish_reason: String::new(),
            work_center_offset: 0,
            work_center_receipt_offset: 0,
            plan_task_offset: 0,
            graph_patch: "{}".into(),
            steering_id: String::new(),
            steering_spec_path: String::new(),
            steering_spec_content: String::new(),
            steering_criteria: String::new(),
            steering_plan_revision: String::new(),
            steering_spec_revision: String::new(),
            steering_summary: String::new(),
            steering_execution_patch: String::new(),
            problem_id: String::new(),
            problem_title: String::new(),
            problem_criterion: String::new(),
            share_problem: false,
            disposition_id: String::new(),
            disposition_decision_id: String::new(),
            disposition_action: "defer".into(),
            disposition_reason: String::new(),
            disposition_reviewer: String::new(),
            disposition_signature: String::new(),
            publication_revision: String::new(),
            publication_digest: String::new(),
            publication_operation_id: String::new(),
            publication_preview: None,
        }
    }
}

impl State {
    pub(crate) fn reject_changed_page(
        &mut self,
        label: &str,
        previous_view: &str,
        previous: Option<&Value>,
        next: &Value,
    ) -> bool {
        if next["success"] != true {
            return false;
        }
        let identities: &[&str] = match label {
            "Plan execution" if self.plan_task_offset > 0 => &["/execution/execution_snapshot_id"],
            "Work Center" if self.work_center_offset > 0 || self.work_center_receipt_offset > 0 => {
                &[
                    "/completion/execution/obligation_page/snapshot_id",
                    "/receipt_history/snapshot_id",
                ]
            }
            _ => return false,
        };
        let unchanged = previous_view == label
            && previous.is_some_and(|old| {
                identities.iter().all(|identity| {
                    let old_id = old.pointer(identity).and_then(Value::as_str);
                    let new_id = next.pointer(identity).and_then(Value::as_str);
                    old_id.is_some() && old_id == new_id
                })
            });
        if unchanged {
            return false;
        }
        match label {
            "Plan execution" => self.plan_task_offset = 0,
            "Work Center" => {
                self.work_center_offset = 0;
                self.work_center_receipt_offset = 0;
            }
            _ => {}
        }
        true
    }

    fn reset_form(&mut self) {
        *self = Self {
            work_center_offset: self.work_center_offset,
            work_center_receipt_offset: self.work_center_receipt_offset,
            plan_task_offset: self.plan_task_offset,
            ..Self::default()
        };
    }

    pub(crate) fn has_draft(&self) -> bool {
        !self.graph_reason.is_empty()
            || !self.finish_reason.is_empty()
            || (self.graph_patch != "{}" && !self.graph_patch.trim().is_empty())
            || !self.steering_id.is_empty()
            || !self.steering_spec_path.is_empty()
            || !self.steering_spec_content.is_empty()
            || !self.steering_criteria.is_empty()
            || !self.steering_plan_revision.is_empty()
            || !self.steering_spec_revision.is_empty()
            || !self.steering_summary.is_empty()
            || !self.steering_execution_patch.is_empty()
            || !self.problem_id.is_empty()
            || !self.problem_title.is_empty()
            || !self.problem_criterion.is_empty()
            || self.share_problem
            || !self.disposition_id.is_empty()
            || !self.disposition_decision_id.is_empty()
            || self.disposition_action != "defer"
            || !self.disposition_reason.is_empty()
            || !self.disposition_reviewer.is_empty()
            || !self.disposition_signature.is_empty()
            || !self.publication_revision.is_empty()
            || !self.publication_digest.is_empty()
            || !self.publication_operation_id.is_empty()
    }

    pub(crate) fn estimated_bytes(&self) -> usize {
        [
            self.graph_patch.len(),
            self.graph_reason.len(),
            self.finish_reason.len(),
            self.steering_id.len(),
            self.steering_spec_path.len(),
            self.steering_spec_content.len(),
            self.steering_criteria.len(),
            self.steering_plan_revision.len(),
            self.steering_spec_revision.len(),
            self.steering_summary.len(),
            self.steering_execution_patch.len(),
            self.problem_id.len(),
            self.problem_title.len(),
            self.problem_criterion.len(),
            self.disposition_id.len(),
            self.disposition_decision_id.len(),
            self.disposition_action.len(),
            self.disposition_reason.len(),
            self.disposition_reviewer.len(),
            self.disposition_signature.len(),
            self.publication_revision.len(),
            self.publication_digest.len(),
            self.publication_operation_id.len(),
        ]
        .into_iter()
        .sum::<usize>()
            + self.publication_preview.as_ref().map_or(0, |value| {
                serde_json::to_vec(value).map_or(0, |bytes| bytes.len())
            })
    }

    pub(crate) fn request(&self, view: &str, root: &str, id: &str) -> Value {
        match view {
            "Work Center" => request(
                "execution_status",
                json!({
                    "view": view, "root": root, "id": id,
                    "obligation_offset": self.work_center_offset, "obligation_limit": 12,
                    "receipt_history_offset": self.work_center_receipt_offset,
                    "receipt_history_limit": 12,
                }),
            ),
            "Plan execution" => request(
                "execution_plan",
                json!({
                    "view": view, "root": root, "id": id,
                    "task_offset": self.plan_task_offset, "task_limit": 64,
                }),
            ),
            _ => request("read", json!({"view": view, "root": root, "id": id})),
        }
    }

    pub(crate) fn observe(&mut self, label: &str, value: &Value) {
        if label == "Knowledge publication preview" && value["success"] == true {
            self.publication_digest = value["preview_digest"].as_str().unwrap_or("").into();
            self.publication_preview = Some(value.clone());
        } else if label == "Apply knowledge publication" && value["success"] == true {
            self.clear_publication_preview();
        }
    }

    fn clear_publication_preview(&mut self) {
        self.publication_digest.clear();
        self.publication_operation_id.clear();
        self.publication_preview = None;
    }
}

pub(crate) fn result_view(label: &str) -> &str {
    if label == "Independent critic review" {
        "Work Center"
    } else {
        label
    }
}

fn task_event_stream(task_id: &str) -> String {
    format!("task:{}", task_id.trim())
}

fn graph_revision(root: &str, task_id: &str, revision: i64, reason: &str, patch: &str) -> Value {
    request(
        "execution_graph_revise",
        json!({
            "root": root, "id": task_id, "expected_revision": revision,
            "reason": reason, "patch": patch, "confirmed": true,
        }),
    )
}

fn plan_steering(root: &str, task_id: &str, state: &State) -> Value {
    request(
        "execution_plan_steer",
        json!({
            "root": root, "id": task_id, "steering_id": state.steering_id,
            "spec_rel_path": state.steering_spec_path, "spec_content": state.steering_spec_content,
            "acceptance_criteria": state.steering_criteria, "expected_revision": state.steering_plan_revision,
            "expected_spec_revision": state.steering_spec_revision, "summary": state.steering_summary,
            "execution_patch": state.steering_execution_patch, "confirmed": true,
        }),
    )
}

fn problem_report(
    root: &str,
    task_id: &str,
    id: &str,
    title: &str,
    criterion: &str,
    share: bool,
) -> Value {
    request(
        "execution_problem_report",
        json!({
            "root": root, "id": task_id, "problem_id": id, "title": title,
            "criterion": criterion, "share_repository": share, "confirmed": true,
        }),
    )
}

fn problem_disposition(root: &str, task_id: &str, state: &State) -> Value {
    request(
        "execution_problem_disposition",
        json!({
            "root": root, "id": task_id, "problem_id": state.disposition_id,
            "decision_id": state.disposition_decision_id, "decision": state.disposition_action,
            "reason": state.disposition_reason, "reviewer_id": state.disposition_reviewer,
            "signature": state.disposition_signature, "confirmed": true,
        }),
    )
}

fn knowledge_publication(
    root: &str,
    task_id: &str,
    problem_id: &str,
    expected_revision: &str,
    preview_digest: &str,
    operation_id: &str,
    apply: bool,
) -> Value {
    let mut args = json!({
        "root": root, "id": task_id, "problem_id": problem_id,
        "expected_revision": expected_revision, "action": if apply { "apply" } else { "preview" },
    });
    if apply {
        args["preview_digest"] = json!(preview_digest);
        args["operation_id"] = json!(operation_id);
        args["confirmed"] = json!(true);
    }
    request("execution_knowledge_publication", args)
}

fn completion_ready(snapshot: &Value) -> bool {
    snapshot["success"].as_bool() == Some(true)
        && snapshot["completion"]["complete"].as_bool() == Some(true)
        && snapshot["completion"]["execution"]["ready_for_completion_attempt"].as_bool()
            == Some(true)
}

impl Desktop {
    pub(crate) fn has_execution_status(&self) -> bool {
        self.current() == "Work Center" && self.snapshot_view == "Work Center"
            && !self.repo.trim().is_empty()
            && self.snapshot.as_ref().is_some_and(|value| matches_execution(value, &self.entity))
    }

    fn reset_execution_target(&mut self, task: bool) {
        if task {
            self.execution = State::default();
        } else {
            self.execution.plan_task_offset = 0;
        }
        self.view_id = self.view_id.wrapping_add(1);
        self.clear_response();
    }

    fn invalidate_execution_publication(&mut self) {
        self.execution.clear_publication_preview();
        self.view_id = self.view_id.wrapping_add(1);
    }

    pub(crate) fn open_execution_task(&mut self, ctx: &egui::Context) {
        let id = self.entity.clone();
        if self.repo.trim().is_empty() || !valid_id(&id) || !self.can_edit_context() {
            return;
        }
        let (page, view) = view_destination("Work Center").expect("work center");
        if !self.navigate(page, view) {
            return;
        }
        if self.entity != id {
            if self.execution.has_draft() {
                self.status = translations::text(self.locale, "Another task has a draft. Finish or discard it before switching tasks.").into();
                return;
            }
            self.reset_execution_target(true);
            self.entity = id;
        }
        self.refresh(ctx);
    }

    pub(crate) fn open_plan_execution(&mut self, ctx: &egui::Context, plan_id: &str) {
        if self.repo.trim().is_empty() || !valid_id(plan_id) || !self.can_navigate() {
            return;
        }
        let (page, view) = view_destination("Plan execution").expect("plan execution");
        if !self.navigate(page, view) {
            return;
        }
        if self.plan_execution_id != plan_id {
            self.plan_execution_id = plan_id.to_owned();
            // Plan editor drafts belong to coordination state and survive this read-only deep link.
            self.reset_execution_target(false);
        }
        self.refresh(ctx);
    }

    pub(super) fn execution(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.repo.trim().is_empty() {
            if theme::quiet_button(ui, translations::text(self.locale, "Choose project")).clicked() {
                self.select_registered_project();
            }
            return;
        }
        if self.current() == "Work Center" {
            let editable = self.can_edit_context();
            let dirty = self.execution.has_draft();
            let locale = self.locale;
            let t = |key| translations::text(locale, key);
            let had_task = valid_id(&self.entity);
            // Keep the same UI scope when typing creates the draft.
            ui.scope(|ui| {
                if dirty {
                    ui.horizontal_wrapped(|ui| {
                        if self.execution.discard {
                            ui.label(t("Discard edits on all tabs for this task?"));
                            if theme::quiet_button(ui, t("Keep editing")).clicked() {
                                self.execution.discard = false;
                            }
                            if ui.add_enabled(editable, egui::Button::new(t("Discard all edits"))).clicked() {
                                self.execution.reset_form();
                            }
                        } else {
                            ui.small(t("Finish or discard this draft to switch tasks."));
                            if theme::quiet_button(ui, t("Discard draft")).clicked() {
                                self.execution.discard = true;
                            }
                        }
                    });
                }
            });
            if had_task {
                let mut choose_task = false;
                ui.horizontal_wrapped(|ui| {
                    ui.small(t("Agent OS task ID"));
                    ui.add(
                        egui::Label::new(
                            egui::RichText::new(&self.entity).small().monospace(),
                        )
                        .truncate(),
                    )
                    .on_hover_text(&self.entity);
                    choose_task = theme::quiet_button(ui, t("Choose a task")).clicked();
                });
                if choose_task {
                    let (page, view) = view_destination("Tasks").expect("task list");
                    self.open_destination(ctx, page, view);
                    return;
                }
            } else {
                let choose = if self.entity.is_empty() {
                    theme::start_panel(ui, 2, t("Which task do you want to inspect?"),
                        t("Choose a task to review its progress, run history and live events."), t("Choose a task"))
                } else {
                    ui.colored_label(ui.visuals().error_fg_color, t("Remove spaces around the task ID."));
                    theme::primary_button(ui, t("Choose a task"))
                };
                if choose.clicked() {
                    let (page, view) = view_destination("Tasks").expect("task list");
                    self.open_destination(ctx, page, view);
                    return;
                }
            }
            let manual_id_label = if had_task {
                "Change task ID manually"
            } else {
                "Enter task ID manually"
            };
            let mut task_id_changed = false;
            egui::CollapsingHeader::new(translations::text(self.locale, manual_id_label))
                .id_salt(("work_center_id_manual", self.scope_id))
                .default_open(!self.entity.is_empty() && !had_task)
                .show(ui, |ui| {
                task_id_changed = ui
                    .add_enabled_ui(editable && !dirty, |ui| {
                        labelled_input(ui, t("Agent OS task ID"), &mut self.entity)
                    })
                    .inner
                    .changed();
                });
            if task_id_changed {
                self.reset_execution_target(true);
            }
            if !valid_id(&self.entity) {
                return;
            }
            let mut action = None;
            ui.add_enabled_ui(editable, |ui| {
                ui.horizontal_wrapped(|ui| {
                    for label in ["Load / refresh task", "View task history", "Live events"] {
                        if theme::quiet_button(ui, t(label)).clicked() {
                            action = Some(label);
                        }
                    }
                });
            });
            match action {
                Some("View task history") => {
                    self.open_execution_history(ctx);
                    return;
                }
                Some("Live events") => {
                    let stream = task_event_stream(&self.entity);
                    if let Some((page, view)) = view_destination("Agent event stream") {
                        if self.navigate(page, view) {
                            self.stream_id = stream;
                            self.event_cursor = 0;
                            self.auto_live = false;
                            self.live_events.clear();
                            self.refresh(ctx);
                        }
                    }
                    return;
                }
                Some(_) => {
                    self.refresh(ctx);
                    return;
                }
                None => {}
            }
            let Some(snapshot) = self.snapshot.clone().filter(|_| self.snapshot_view == "Work Center") else {
                if self.snapshot_view == "Knowledge publication preview" && self.execution.publication_preview.is_some() {
                    ui.label(t("Review the preview below. Reload the task to continue with publication."));
                }
                return;
            };
            if !matches_execution(&snapshot, &self.entity) {
                ui.colored_label(ui.visuals().warn_fg_color, t("Cannot verify the selected task. Reload its status."));
                return;
            }
            ui.horizontal_wrapped(|ui| {
                for (part, label) in [
                    (Part::Status, "Status"),
                    (Part::Problems, "Problems"),
                    (Part::Contract, "Contract"),
                    (Part::Publish, "Publication"),
                    (Part::Finish, "Finish task"),
                ] {
                    if theme::tab(ui, t(label), self.execution.part == part).clicked() {
                        self.execution.part = part;
                        self.execution.discard = false;
                    }
                }
            });
            ui.separator();
            if self.execution.part == Part::Status {
                let requested = crate::execution::render(ui, &snapshot, self.locale);
                if let Some(requested) = requested {
                    if let Some(offset) = requested.obligation_offset {
                        self.execution.work_center_offset = offset;
                        self.refresh(ctx);
                    }
                    if let Some(offset) = requested.receipt_history_offset {
                        self.execution.work_center_receipt_offset = offset;
                        self.refresh(ctx);
                    }
                    if requested.critic_review_requested {
                        self.execution.work_center_offset = 0;
                        self.execution.work_center_receipt_offset = 0;
                        self.submit(
                            ctx,
                            "Independent critic review".into(),
                            request(
                                "execution_critic_review",
                                json!({"root":self.repo,"id":self.entity}),
                            ),
                        );
                    }
                }
            }
            if self.execution.part != Part::Status {
                self.work_center_mutations(ui, ctx, &snapshot);
            }
        } else {
            let plan_id_valid = valid_id(&self.plan_execution_id);
            if plan_id_valid {
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "Repository plan ID"));
                    ui.add(egui::Label::new(egui::RichText::new(&self.plan_execution_id).small().monospace()).truncate())
                        .on_hover_text(&self.plan_execution_id);
                });
            }
            let choose = if self.plan_execution_id.is_empty() {
                theme::start_panel(ui, 2,
                    translations::text(self.locale, "Which plan do you want to inspect?"),
                    translations::text(self.locale, "Choose a plan to see its tasks and execution status."),
                    translations::text(self.locale, "Choose a plan")).clicked()
            } else if !plan_id_valid {
                ui.colored_label(ui.visuals().error_fg_color,
                    translations::text(self.locale, "Remove spaces around the repository plan ID."));
                theme::primary_button(ui, translations::text(self.locale, "Choose a plan")).clicked()
            } else { false };
            if choose {
                let (page, view) = view_destination("Plans").expect("plan list");
                self.open_destination(ctx, page, view);
                return;
            }
            let manual_id_label = if plan_id_valid { "Change plan ID manually" } else { "Enter plan ID manually" };
            let mut plan_id_changed = false;
            egui::CollapsingHeader::new(translations::text(self.locale, manual_id_label))
                .id_salt(("plan_execution_id_manual", self.scope_id))
                .default_open(!self.plan_execution_id.is_empty() && !plan_id_valid)
                .show(ui, |ui| {
                    plan_id_changed = labelled_input(ui, translations::text(self.locale, "Repository plan ID"), &mut self.plan_execution_id).changed();
                });
            if plan_id_changed { self.reset_execution_target(false); }
            let plan_id_valid = valid_id(&self.plan_execution_id);
            let mut load_plan = false;
            let mut choose_plan = false;
            if plan_id_valid {
                ui.horizontal_wrapped(|ui| {
                    load_plan = ui
                        .add(egui::Button::new(translations::text(
                            self.locale,
                            "Load / refresh plan execution",
                        )))
                        .clicked();
                    choose_plan = theme::quiet_button(
                        ui,
                        translations::text(self.locale, "Choose a plan"),
                    )
                    .clicked();
                });
            }
            if choose_plan {
                let (page, view) = view_destination("Plans").expect("plan list");
                self.open_destination(ctx, page, view);
                return;
            }
            if load_plan {
                self.refresh(ctx);
                return;
            }
            let snapshot = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Plan execution")
                .cloned();
            let pending = self.current_read_is_pending();
            if let Some(snapshot) = snapshot.as_ref() {
                if snapshot["plan_id"].as_str() != Some(self.plan_execution_id.as_str()) {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                        "Cannot verify the selected plan. Reload its status."));
                    return;
                }
                if snapshot["execution"]["status"] == "restricted_budget_exceeded" {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                        "Execution preview exceeds the restricted-mode budget. Switch to active mode to load the full preview."));
                    return;
                }
                crate::execution::render_plan(ui, snapshot, self.locale);
                let requested = self.execution.plan_task_offset;
                let ready = !pending && self.response_error.is_none() && self.service != Some(false);
                let page = plan_page(snapshot, &self.plan_execution_id, requested, ready);
                let page_valid = page.is_some();
                let mut target = None;
                ui.horizontal_wrapped(|ui| {
                    let previous = page.as_ref().and_then(|page| page.previous);
                    let next = page.as_ref().and_then(|page| page.next);
                    if ui.add_enabled(previous.is_some(), egui::Button::new(translations::text(self.locale, "Previous 64 tasks"))).clicked() {
                        target = previous;
                    }
                    if ui.add_enabled(next.is_some(), egui::Button::new(translations::text(self.locale, "Next 64 tasks"))).clicked() {
                        target = next;
                    }
                    if let Some(page) = page {
                        ui.label(translations::text(self.locale, "Tasks {first}–{} of {total}")
                            .replace("{first}", &page.first.to_string())
                            .replace("{}", &page.last.to_string())
                            .replace("{total}", &page.total.to_string()));
                    } else {
                        ui.small(translations::text(self.locale, "Task count unavailable"));
                    }
                });
                if let Some(target) = target {
                    self.execution.plan_task_offset = target;
                    self.refresh(ctx);
                } else if pending {
                    ui.small(translations::text(self.locale, "Loading requested task page; showing last reported rows."));
                } else if !ready || !page_valid || snapshot["execution"]["status"] != "snapshot"
                    || snapshot["execution"]["task_page"]["offset"].as_i64() != Some(requested) {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale,
                        "Requested task page unavailable. Refresh to retry; showing last reported rows."));
                }
            }
        }
    }

    fn work_center_mutations(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, snapshot: &Value) {
        let task_id = self.entity.clone();
        let root = self.repo.clone();
        let revision = snapshot
            .pointer("/completion/execution/contract_revision")
            .and_then(Value::as_i64)
            .unwrap_or(0);
        if self.execution.part == Part::Contract {
            ui.collapsing(translations::text(self.locale, "Amend execution graph"), |ui| {
                ui.small(translations::text(self.locale, "Add obligations or strengthen metadata. Existing obligations, inventory, and prerequisites cannot be removed; changed proofs are invalidated by the Hub."));
                ui.label(format!("{}: {}", translations::text(self.locale, "Current contract revision"), if revision > 0 { revision.to_string() } else { translations::text(self.locale, "unavailable; refresh before editing").into() }));
                labelled_input(ui, translations::text(self.locale, "Graph amendment reason"), &mut self.execution.graph_reason);
                labelled_multiline(ui, translations::text(self.locale, "Additive graph amendment JSON object"), &mut self.execution.graph_patch, 5);
                let patch_is_object = serde_json::from_str::<Value>(&self.execution.graph_patch).is_ok_and(|value| value.is_object());
                if ui.add_enabled(revision > 0 && !task_id.trim().is_empty() && !self.execution.graph_reason.trim().is_empty() && patch_is_object,
                    egui::Button::new(translations::text(self.locale, "Revise graph (Hub validates)"))).clicked() {
                    self.confirm("Revise execution graph", graph_revision(&root, &task_id, revision, &self.execution.graph_reason, &self.execution.graph_patch));
                }
                ui.small(translations::text(self.locale, "Plan-bound tasks require plan reconciliation; the Hub rejects standalone amendments."));
            });
            ui.collapsing(
                translations::text(self.locale, "Reconcile plan-bound task contract"),
                |ui| {
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Stable steering ID"),
                        &mut self.execution.steering_id,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Repository-relative specification path"),
                        &mut self.execution.steering_spec_path,
                    );
                    labelled_multiline(
                        ui,
                        translations::text(self.locale, "Full updated specification content"),
                        &mut self.execution.steering_spec_content,
                        6,
                    );
                    labelled_multiline(
                        ui,
                        translations::text(self.locale, "Acceptance criteria (one per line)"),
                        &mut self.execution.steering_criteria,
                        4,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Expected plan SHA-256 revision"),
                        &mut self.execution.steering_plan_revision,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Expected specification SHA-256"),
                        &mut self.execution.steering_spec_revision,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Change summary"),
                        &mut self.execution.steering_summary,
                    );
                    labelled_multiline(
                        ui,
                        translations::text(self.locale, "Optional execution patch JSON object"),
                        &mut self.execution.steering_execution_patch,
                        3,
                    );
                    let patch_ok = self.execution.steering_execution_patch.trim().is_empty()
                        || serde_json::from_str::<Value>(&self.execution.steering_execution_patch)
                            .is_ok_and(|value| value.is_object());
                    let ready = !task_id.trim().is_empty()
                        && !self.execution.steering_id.trim().is_empty()
                        && !self.execution.steering_spec_path.trim().is_empty()
                        && !self.execution.steering_spec_content.trim().is_empty()
                        && !self.execution.steering_criteria.trim().is_empty()
                        && !self.execution.steering_plan_revision.trim().is_empty()
                        && !self.execution.steering_spec_revision.trim().is_empty()
                        && !self.execution.steering_summary.trim().is_empty()
                        && patch_ok;
                    if ui
                        .add_enabled(
                            ready,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Reconcile plan contract (Hub checks binding and CAS)",
                            )),
                        )
                        .clicked()
                    {
                        self.confirm(
                            "Reconcile plan contract",
                            plan_steering(&root, &task_id, &self.execution),
                        );
                    }
                },
            );
            return;
        }
        if self.execution.part == Part::Problems {
            ui.collapsing(
                translations::text(self.locale, "Report blocking problem"),
                |ui| {
                    if labelled_input(
                        ui,
                        translations::text(self.locale, "Unique problem ID"),
                        &mut self.execution.problem_id,
                    )
                    .changed()
                    {
                        self.invalidate_execution_publication();
                    }
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Problem title"),
                        &mut self.execution.problem_title,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Affected criterion"),
                        &mut self.execution.problem_criterion,
                    );
                    ui.checkbox(
                        &mut self.execution.share_problem,
                        translations::text(self.locale, "Share this problem with repository knowledge"),
                    );
                    if ui
                        .add_enabled(
                            !task_id.trim().is_empty()
                                && !self.execution.problem_id.trim().is_empty()
                                && !self.execution.problem_title.trim().is_empty()
                                && !self.execution.problem_criterion.trim().is_empty(),
                            egui::Button::new(translations::text(self.locale, "Report problem")),
                        )
                        .clicked()
                    {
                        self.confirm(
                            "Report execution problem",
                            problem_report(
                                &root,
                                &task_id,
                                &self.execution.problem_id,
                                &self.execution.problem_title,
                                &self.execution.problem_criterion,
                                self.execution.share_problem,
                            ),
                        );
                    }
                },
            );
            ui.collapsing(
                translations::text(self.locale, "Record problem disposition"),
                |ui| {
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Problem ID"),
                        &mut self.execution.disposition_id,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Stable decision ID"),
                        &mut self.execution.disposition_decision_id,
                    );
                    egui::ComboBox::from_label(translations::text(self.locale, "Problem disposition"))
                        .selected_text(translations::disposition_action_label(
                            self.locale,
                            &self.execution.disposition_action,
                        ))
                        .show_ui(ui, |ui| {
                            for action in ["defer", "reject", "resume", "publish"] {
                                ui.selectable_value(
                                    &mut self.execution.disposition_action,
                                    action.into(),
                                    translations::disposition_action_label(self.locale, action),
                                );
                            }
                        });
                    labelled_multiline(
                        ui,
                        translations::text(self.locale, "Reason"),
                        &mut self.execution.disposition_reason,
                        3,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Reviewer identity"),
                        &mut self.execution.disposition_reviewer,
                    );
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Reviewer signature"),
                        &mut self.execution.disposition_signature,
                    );
                    let ready = !task_id.trim().is_empty()
                        && !self.execution.disposition_id.trim().is_empty()
                        && !self.execution.disposition_decision_id.trim().is_empty()
                        && !self.execution.disposition_reason.trim().is_empty()
                        && !self.execution.disposition_reviewer.trim().is_empty()
                        && !self.execution.disposition_signature.trim().is_empty();
                    if ui
                        .add_enabled(
                            ready,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Record signed disposition",
                            )),
                        )
                        .clicked()
                    {
                        self.confirm(
                            "Record execution problem disposition",
                            problem_disposition(&root, &task_id, &self.execution),
                        );
                    }
                },
            );
            return;
        }
        if self.execution.part == Part::Publish {
            ui.collapsing(
                translations::text(self.locale, "Publish reviewed knowledge"),
                |ui| {
                    if labelled_input(
                        ui,
                        translations::text(self.locale, "Problem ID"),
                        &mut self.execution.problem_id,
                    )
                    .changed()
                    {
                        self.invalidate_execution_publication();
                    }
                    if labelled_input(
                        ui,
                        translations::text(
                            self.locale,
                            "Expected knowledge revision (empty for a new file)",
                        ),
                        &mut self.execution.publication_revision,
                    )
                    .changed()
                    {
                        self.invalidate_execution_publication();
                    }
                    if ui
                        .add_enabled(
                            !task_id.trim().is_empty() && !self.execution.problem_id.trim().is_empty(),
                            egui::Button::new(translations::text(self.locale, "Preview publication")),
                        )
                        .clicked()
                    {
                        self.submit(
                            ctx,
                            "Knowledge publication preview".into(),
                            knowledge_publication(
                                &root,
                                &task_id,
                                &self.execution.problem_id,
                                &self.execution.publication_revision,
                                "",
                                "",
                                false,
                            ),
                        );
                    }
                    if let Some(preview) = &self.execution.publication_preview {
                        ui.label(format!(
                            "{}: {}",
                            translations::text(self.locale, "Reviewed preview digest"),
                            preview["preview_digest"].as_str().unwrap_or("unavailable")
                        ));
                    }
                    labelled_input(
                        ui,
                        translations::text(self.locale, "Operation ID (stable for replay)"),
                        &mut self.execution.publication_operation_id,
                    );
                    let digest_ready = self.execution.publication_digest.len() == 64
                        && self
                            .execution
                            .publication_digest
                            .bytes()
                            .all(|b| b.is_ascii_hexdigit());
                    if ui
                        .add_enabled(
                            digest_ready
                                && !task_id.trim().is_empty()
                                && !self.execution.problem_id.trim().is_empty()
                                && !self.execution.publication_operation_id.trim().is_empty(),
                            egui::Button::new(translations::text(
                                self.locale,
                                "Apply reviewed publication",
                            )),
                        )
                        .clicked()
                    {
                        self.confirm(
                            "Apply knowledge publication",
                            knowledge_publication(
                                &root,
                                &task_id,
                                &self.execution.problem_id,
                                &self.execution.publication_revision,
                                &self.execution.publication_digest,
                                &self.execution.publication_operation_id,
                                true,
                            ),
                        );
                    }
                },
            );
            return;
        }
        let ready = self.snapshot_view == "Work Center" && completion_ready(snapshot);
        if !ready {
            ui.label(translations::text(self.locale, "Completion is unavailable. Check outstanding requirements on Status."));
        }
        labelled_input(
            ui,
            translations::text(self.locale, "Task action reason"),
            &mut self.execution.finish_reason,
        );
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(ready && !self.execution.finish_reason.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Complete task"))).clicked() {
                self.confirm("Complete task", request("task", json!({"root":root,"id":task_id,"action":"complete","reason":self.execution.finish_reason,"confirmed":true})));
            }
            if ui.add_enabled(!task_id.trim().is_empty() && !self.execution.finish_reason.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Fail task"))).clicked() {
                self.confirm("Fail task", request("task", json!({"root":root,"id":task_id,"action":"fail","reason":self.execution.finish_reason,"confirmed":true})));
            }
        });
    }
}

#[cfg(test)]
mod integration_tests {
    use super::*;
    use crate::read_order_tests::{begin_read, finish_read};

    #[test]
    fn plan_page_keeps_reported_range_and_gates_next_until_matching_read() {
        let first = checked_plan_page(0, 130, 64, true, Some(64), 0, true).unwrap();
        assert_eq!((first.first, first.last, first.total), (1, 64, 130));
        assert_eq!((first.previous, first.next), (None, Some(64)));
        let retained = checked_plan_page(0, 130, 64, true, Some(64), 64, false).unwrap();
        assert_eq!((retained.first, retained.last, retained.total), (1, 64, 130));
        assert_eq!((retained.previous, retained.next), (None, None));
        let failed_or_wrong = checked_plan_page(0, 130, 64, true, Some(64), 64, true).unwrap();
        assert_eq!((failed_or_wrong.previous, failed_or_wrong.next), (None, None));
        let second = checked_plan_page(64, 130, 64, true, Some(128), 64, true).unwrap();
        assert_eq!((second.first, second.last, second.total), (65, 128, 130));
        assert_eq!((second.previous, second.next), (Some(0), Some(128)));
        let final_page = checked_plan_page(128, 130, 2, false, None, 128, true).unwrap();
        assert_eq!((final_page.first, final_page.last), (129, 130));
        assert_eq!((final_page.previous, final_page.next), (Some(64), None));
        assert!(checked_plan_page(0, 130, 64, true, Some(128), 0, true).is_none());
        assert!(checked_plan_page(64, 130, 1, true, Some(65), 64, true).is_none());
        let empty = checked_plan_page(0, 0, 0, false, None, 0, true).unwrap();
        assert_eq!((empty.first, empty.last, empty.total), (0, 0, 0));
    }

    #[test]
    fn plan_page_requires_exact_wire_identity_and_available_snapshot() {
        let mut result = json!({"success":true,"plan_id":"plan-a","execution":{
            "status":"snapshot","execution_snapshot_id":"receipt-a","tasks":[{},{}],
            "task_page":{"offset":64,"limit":64,"total":66,"has_more":false,"next_offset":null}}});
        let page = plan_page(&result, "plan-a", 64, true).unwrap();
        assert_eq!((page.first, page.last, page.previous, page.next), (65, 66, Some(0), None));
        assert!(plan_page(&result, "plan-b", 64, true).is_none());
        result["execution"]["status"] = json!("snapshot_changed");
        let changed = plan_page(&result, "plan-a", 64, true).unwrap();
        assert_eq!((changed.previous, changed.next), (None, None));
        result["execution"].as_object_mut().unwrap().remove("execution_snapshot_id");
        assert!(plan_page(&result, "plan-a", 64, true).is_none());
    }

    #[test]
    fn execution_pages_require_the_same_snapshot_and_restart_when_it_changes() {
        let first = json!({"success":true,"execution":{"execution_snapshot_id":"plan-a"}});
        let same = json!({"success":true,"execution":{"execution_snapshot_id":"plan-a"}});
        let changed = json!({"success":true,"execution":{"execution_snapshot_id":"plan-b"}});
        let mut state = State {
            plan_task_offset: 64,
            ..State::default()
        };
        assert!(!state.reject_changed_page(
            "Plan execution",
            "Plan execution",
            Some(&first),
            &same
        ));
        assert_eq!(state.plan_task_offset, 64);
        assert!(state.reject_changed_page(
            "Plan execution",
            "Plan execution",
            Some(&first),
            &changed
        ));
        assert_eq!(state.plan_task_offset, 0);
        state.plan_task_offset = 64;
        assert!(state.reject_changed_page("Plan execution", "", None, &same));
        assert_eq!(state.plan_task_offset, 0);

        let before = json!({"success":true,
            "completion":{"execution":{"obligation_page":{"snapshot_id":"obligations-a"}}},
            "receipt_history":{"snapshot_id":"receipts-a"}});
        let mut after = before.clone();
        after["receipt_history"]["snapshot_id"] = json!("receipts-b");
        state.work_center_offset = 12;
        state.work_center_receipt_offset = 24;
        assert!(state.reject_changed_page("Work Center", "Work Center", Some(&before), &after));
        assert_eq!(
            (state.work_center_offset, state.work_center_receipt_offset),
            (0, 0)
        );
    }

    #[test]
    fn work_center_requires_exact_reported_identity() {
        let value = json!({"success":true,"completion":{"task_id":"task-a","execution":{"contract_revision":3}}});
        assert!(matches_execution(&value, "task-a"));
        for id in ["task-b", "task-a ", ""] {
            assert!(!matches_execution(&value, id));
        }
        assert!(!matches_execution(&json!({"success":true,"completion":{"execution":{}}}), "task-a"));
    }

    #[test]
    fn work_center_protects_the_previous_task_when_following_a_different_run() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "fixture".into();
        (app.page, app.view) = view_destination("Work Center").unwrap();
        app.entity = "task-a".into();
        app.execution.graph_reason = "add requirement".into();
        app.execution.part = Part::Finish;
        app.execution.work_center_offset = 12;
        assert!(app.execution.finish_reason.is_empty());
        let (page, view) = view_destination("Run history").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "task-b".into();
        let before = app.next_request_id;
        app.open_execution_task(&egui::Context::default());
        assert_eq!(app.current(), "Work Center");
        assert_eq!(app.entity, "task-a");
        assert_eq!(app.execution.graph_reason, "add requirement");
        assert_eq!(app.next_request_id, before);
        app.execution.reset_form();
        assert!(!app.execution.has_draft());
        assert_eq!(app.execution.work_center_offset, 12);
    }

    #[test]
    fn selected_plan_deep_link_keeps_editor_draft_and_requests_only_that_plan() {
        let ctx = egui::Context::default();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "fixture".into();
        let (plans_page, plans_view) = view_destination("Plans").unwrap();
        assert!(app.navigate(plans_page, plans_view));
        app.entity = "plan_exact".into();
        let value = json!({"success":true,"file_revision":"rev1","plan":{
            "id":"plan_exact","title":"Release","description":"Drafted description",
            "tasks":{"task_ui":{"title":"Review","description":"Review the app","acceptance_criteria":["Useful UI"]}}}});
        let mut draft = crate::plan_draft::PlanDraft::from_response(&value, "plan_exact", "").unwrap();
        draft.edited.insert("description".into(), json!("Keep this draft"));
        app.plan_draft = Some(draft);
        app.open_plan_execution(&ctx, "plan_exact");
        assert_eq!(app.current(), "Plan execution");
        assert_eq!(app.plan_execution_id, "plan_exact");
        let request_key = &app.operations.last().unwrap().key;
        assert!(request_key.starts_with("execution_plan:"));
        assert!(request_key.contains("plan_exact") && request_key.contains("fixture"));
        assert!(app.navigate(plans_page, plans_view));
        assert_eq!(app.plan_draft.as_ref().unwrap().edited["description"], "Keep this draft");
    }

    #[test]
    fn late_task_status_cannot_enable_completion_for_another_task() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Work Center").unwrap();
        app.entity = "task-a".into();
        let pending = begin_read(
            &mut app,
            "Work Center",
            request("execution_status", json!({"id":"task-a"})),
        );
        app.entity = "task-b".into();
        app.reset_execution_target(true);
        finish_read(
            &mut app,
            &pending,
            Ok(json!({"success":true,"completion":{
            "complete":true,"execution":{"ready_for_completion_attempt":true}}})),
        );
        assert!(app.snapshot.is_none());
        assert!(app.background_results.contains_key(&pending.0));
    }

    #[test]
    fn a_late_knowledge_preview_cannot_authorize_changed_publication_inputs() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        let pending = begin_read(
            &mut app,
            "Knowledge publication preview",
            knowledge_publication("/repo", "task-a", "problem-a", "", "", "", false),
        );
        app.execution.problem_id = "problem-b".into();
        app.invalidate_execution_publication();
        finish_read(
            &mut app,
            &pending,
            Ok(json!({"success":true,"preview_digest":"a".repeat(64)})),
        );
        assert!(app.execution.publication_preview.is_none());
        assert!(app.execution.publication_digest.is_empty());
        assert!(app.background_results.contains_key(&pending.0));
    }

    #[test]
    fn critic_review_result_remains_visible_in_work_center() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = view_destination("Work Center").unwrap();
        let pending = begin_read(
            &mut app,
            "Independent critic review",
            request(
                "execution_critic_review",
                json!({"root":"/repo","id":"task-a"}),
            ),
        );
        let status = json!({"success":true,"completion":{
            "complete":true,"execution":{"ready_for_completion_attempt":true}}});
        finish_read(&mut app, &pending, Ok(status.clone()));
        assert_eq!(app.snapshot_view, "Work Center");
        assert_eq!(app.snapshot, Some(status));
        assert!(completion_ready(app.snapshot.as_ref().unwrap()));
    }
}
