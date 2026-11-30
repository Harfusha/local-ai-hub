use super::*;

#[derive(Clone)]
pub(crate) struct State {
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
        previous: Option<&Value>,
        next: &Value,
    ) -> bool {
        let (paging, identities): (bool, &[&str]) = match label {
            "Plan execution" if self.plan_task_offset > 0 => (
                self.snapshot_view == "Plan execution",
                &["/execution/execution_snapshot_id"],
            ),
            "Work Center" if self.work_center_offset > 0 || self.work_center_receipt_offset > 0 => {
                (
                    self.snapshot_view == "Work Center",
                    &[
                        "/completion/execution/obligation_page/snapshot_id",
                        "/receipt_history/snapshot_id",
                    ],
                )
            }
            _ => return false,
        };
        if !paging {
            return false;
        }
        let unchanged = previous.is_some_and(|old| {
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

    pub(crate) fn has_draft(&self) -> bool {
        (self.graph_patch != "{}" && !self.graph_patch.trim().is_empty())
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

fn plan_steering(
    root: &str,
    task_id: &str,
    steering_id: &str,
    spec_path: &str,
    spec_content: &str,
    criteria: &str,
    plan_revision: &str,
    spec_revision: &str,
    summary: &str,
    execution_patch: &str,
) -> Value {
    request(
        "execution_plan_steer",
        json!({
            "root": root, "id": task_id, "steering_id": steering_id,
            "spec_rel_path": spec_path, "spec_content": spec_content,
            "acceptance_criteria": criteria, "expected_revision": plan_revision,
            "expected_spec_revision": spec_revision, "summary": summary,
            "execution_patch": execution_patch, "confirmed": true,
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

fn problem_disposition(
    root: &str,
    task_id: &str,
    problem_id: &str,
    decision_id: &str,
    decision: &str,
    reason: &str,
    reviewer_id: &str,
    signature: &str,
) -> Value {
    request(
        "execution_problem_disposition",
        json!({
            "root": root, "id": task_id, "problem_id": problem_id,
            "decision_id": decision_id, "decision": decision, "reason": reason,
            "reviewer_id": reviewer_id, "signature": signature, "confirmed": true,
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
    pub(super) fn execution(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Work Center" {
            ui.label("Agent OS task ID");
            if ui.text_edit_singleline(&mut self.entity).changed() {
                self.execution = State::default();
                self.clear_response();
            }
            ui.horizontal(|ui| {
                if ui
                    .add_enabled(
                        !self.entity.trim().is_empty(),
                        egui::Button::new("Load / refresh task"),
                    )
                    .clicked()
                {
                    self.refresh(ctx);
                }
                if ui
                    .add_enabled(
                        !self.entity.trim().is_empty() && self.busy.is_none(),
                        egui::Button::new("View task history"),
                    )
                    .clicked()
                {
                    if let Some((page, view)) = view_destination("Agent event stream") {
                        self.stream_id = task_event_stream(&self.entity);
                        self.event_cursor = 0;
                        self.auto_live = false;
                        self.live_events.clear();
                        self.navigate(page, view);
                        self.refresh(ctx);
                    }
                }
            });
            let snapshot = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Work Center")
                .cloned()
                .unwrap_or(Value::Null);
            if !snapshot.is_null() {
                let requested = egui::ScrollArea::vertical()
                    .id_salt("work_center_projection")
                    .show(ui, |ui| crate::execution::render(ui, &snapshot))
                    .inner;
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
            self.work_center_mutations(ui, ctx, &snapshot);
        } else {
            ui.label("Repository plan ID");
            if ui
                .text_edit_singleline(&mut self.plan_execution_id)
                .changed()
            {
                self.execution.plan_task_offset = 0;
                self.clear_response();
            }
            if ui
                .add_enabled(
                    !self.plan_execution_id.trim().is_empty(),
                    egui::Button::new("Load / refresh plan execution"),
                )
                .clicked()
            {
                self.refresh(ctx);
            }
            let snapshot = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Plan execution")
                .cloned();
            if let Some(snapshot) = snapshot.as_ref() {
                crate::execution::render_plan(ui, snapshot);
                let page = &snapshot["execution"]["task_page"];
                let offset = self.execution.plan_task_offset;
                let total = page["total"].as_i64().unwrap_or(0);
                let has_more = page["has_more"].as_bool().unwrap_or(false);
                ui.horizontal(|ui| {
                    if ui
                        .add_enabled(offset >= 64, egui::Button::new("Previous 64 tasks"))
                        .clicked()
                    {
                        self.execution.plan_task_offset = offset.saturating_sub(64);
                        self.refresh(ctx);
                    }
                    if ui
                        .add_enabled(has_more, egui::Button::new("Next 64 tasks"))
                        .clicked()
                    {
                        self.execution.plan_task_offset =
                            offset.saturating_add(64).min(i32::MAX as i64);
                        self.refresh(ctx);
                    }
                    let first = if total == 0 { 0 } else { offset + 1 };
                    ui.label(format!(
                        "Tasks {first}–{} of {total}",
                        (offset + 64).min(total)
                    ));
                });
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
        ui.collapsing("Amend execution graph", |ui| {
            ui.small("Add obligations or strengthen metadata. Existing obligations, inventory, and prerequisites cannot be removed; changed proofs are invalidated by the Hub.");
            ui.label(format!("Current contract revision: {}", if revision > 0 { revision.to_string() } else { "unavailable; refresh before editing".into() }));
            ui.label("Graph amendment reason"); ui.text_edit_singleline(&mut self.reason);
            ui.label("Additive graph amendment JSON object"); ui.add(egui::TextEdit::multiline(&mut self.execution.graph_patch).desired_rows(5));
            let patch_is_object = serde_json::from_str::<Value>(&self.execution.graph_patch).is_ok_and(|value| value.is_object());
            if ui.add_enabled(revision > 0 && !task_id.trim().is_empty() && !self.reason.trim().is_empty() && patch_is_object,
                egui::Button::new("Revise graph (Hub validates)")).clicked() {
                self.confirm("Revise execution graph", graph_revision(&root, &task_id, revision, &self.reason, &self.execution.graph_patch));
            }
            ui.small("Plan-bound tasks require plan reconciliation; the Hub rejects standalone amendments.");
        });
        ui.collapsing("Reconcile plan-bound task contract", |ui| {
            ui.label("Stable steering ID");
            ui.text_edit_singleline(&mut self.execution.steering_id);
            ui.label("Repository-relative specification path and full updated content");
            ui.text_edit_singleline(&mut self.execution.steering_spec_path);
            ui.add(
                egui::TextEdit::multiline(&mut self.execution.steering_spec_content)
                    .desired_rows(6),
            );
            ui.label("Acceptance criteria (one per line)");
            ui.add(
                egui::TextEdit::multiline(&mut self.execution.steering_criteria).desired_rows(4),
            );
            ui.label("Expected plan SHA-256 revision");
            ui.text_edit_singleline(&mut self.execution.steering_plan_revision);
            ui.label("Expected specification SHA-256");
            ui.text_edit_singleline(&mut self.execution.steering_spec_revision);
            ui.label("Change summary and optional execution patch JSON object");
            ui.text_edit_singleline(&mut self.execution.steering_summary);
            ui.add(
                egui::TextEdit::multiline(&mut self.execution.steering_execution_patch)
                    .desired_rows(3),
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
                    egui::Button::new("Reconcile plan contract (Hub checks binding and CAS)"),
                )
                .clicked()
            {
                self.confirm(
                    "Reconcile plan contract",
                    plan_steering(
                        &root,
                        &task_id,
                        &self.execution.steering_id,
                        &self.execution.steering_spec_path,
                        &self.execution.steering_spec_content,
                        &self.execution.steering_criteria,
                        &self.execution.steering_plan_revision,
                        &self.execution.steering_spec_revision,
                        &self.execution.steering_summary,
                        &self.execution.steering_execution_patch,
                    ),
                );
            }
        });
        ui.collapsing("Report blocking problem", |ui| {
            ui.label("Unique problem ID");
            if ui
                .text_edit_singleline(&mut self.execution.problem_id)
                .changed()
            {
                self.execution.clear_publication_preview();
            }
            ui.label("Problem title");
            ui.text_edit_singleline(&mut self.execution.problem_title);
            ui.label("Affected criterion");
            ui.text_edit_singleline(&mut self.execution.problem_criterion);
            ui.checkbox(
                &mut self.execution.share_problem,
                "Share this problem with repository knowledge",
            );
            if ui
                .add_enabled(
                    !task_id.trim().is_empty()
                        && !self.execution.problem_id.trim().is_empty()
                        && !self.execution.problem_title.trim().is_empty()
                        && !self.execution.problem_criterion.trim().is_empty(),
                    egui::Button::new("Report problem"),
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
        });
        ui.collapsing("Record problem disposition", |ui| {
            ui.label("Problem ID");
            ui.text_edit_singleline(&mut self.execution.disposition_id);
            ui.label("Stable decision ID");
            ui.text_edit_singleline(&mut self.execution.disposition_decision_id);
            egui::ComboBox::from_id_salt("execution_problem_action")
                .selected_text(&self.execution.disposition_action)
                .show_ui(ui, |ui| {
                    for action in ["defer", "reject", "resolve"] {
                        ui.selectable_value(
                            &mut self.execution.disposition_action,
                            action.into(),
                            action,
                        );
                    }
                });
            ui.label("Reason");
            ui.text_edit_multiline(&mut self.execution.disposition_reason);
            ui.label("Reviewer identity and signature");
            ui.text_edit_singleline(&mut self.execution.disposition_reviewer);
            ui.text_edit_singleline(&mut self.execution.disposition_signature);
            let ready = !self.execution.disposition_id.trim().is_empty()
                && !self.execution.disposition_decision_id.trim().is_empty()
                && !self.execution.disposition_reason.trim().is_empty()
                && !self.execution.disposition_reviewer.trim().is_empty()
                && !self.execution.disposition_signature.trim().is_empty();
            if ui
                .add_enabled(ready, egui::Button::new("Record signed disposition"))
                .clicked()
            {
                self.confirm(
                    "Record execution problem disposition",
                    problem_disposition(
                        &root,
                        &task_id,
                        &self.execution.disposition_id,
                        &self.execution.disposition_decision_id,
                        &self.execution.disposition_action,
                        &self.execution.disposition_reason,
                        &self.execution.disposition_reviewer,
                        &self.execution.disposition_signature,
                    ),
                );
            }
        });
        ui.collapsing("Publish reviewed knowledge", |ui| {
            ui.label("Problem ID");
            if ui
                .text_edit_singleline(&mut self.execution.problem_id)
                .changed()
            {
                self.execution.clear_publication_preview();
            }
            ui.label("Expected knowledge revision");
            if ui
                .text_edit_singleline(&mut self.execution.publication_revision)
                .changed()
            {
                self.execution.clear_publication_preview();
            }
            if ui
                .add_enabled(
                    !task_id.trim().is_empty()
                        && !self.execution.problem_id.trim().is_empty()
                        && !self.execution.publication_revision.trim().is_empty(),
                    egui::Button::new("Preview publication"),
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
                    "Reviewed preview digest: {}",
                    preview["preview_digest"].as_str().unwrap_or("unavailable")
                ));
            }
            ui.label("Operation ID (stable for replay)");
            ui.text_edit_singleline(&mut self.execution.publication_operation_id);
            let digest_ready = self.execution.publication_digest.len() == 64
                && self
                    .execution
                    .publication_digest
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit());
            if ui
                .add_enabled(
                    digest_ready && !self.execution.publication_operation_id.trim().is_empty(),
                    egui::Button::new("Apply reviewed publication"),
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
        });
        let ready = self.snapshot_view == "Work Center" && completion_ready(snapshot);
        ui.label("Task action reason");
        ui.text_edit_singleline(&mut self.reason);
        ui.horizontal(|ui| {
            if ui.add_enabled(ready && !self.reason.trim().is_empty(), egui::Button::new("Complete task")).clicked() {
                self.confirm("Complete task", request("task", json!({"root":root,"id":task_id,"action":"complete","reason":self.reason,"confirmed":true})));
            }
            if ui.add_enabled(!task_id.trim().is_empty() && !self.reason.trim().is_empty(), egui::Button::new("Fail task")).clicked() {
                self.confirm("Fail task", request("task", json!({"root":root,"id":task_id,"action":"fail","reason":self.reason,"confirmed":true})));
            }
        });
    }
}
