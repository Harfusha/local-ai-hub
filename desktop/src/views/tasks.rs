use super::super::*;
use crate::drafts::TaskContractLists;

#[path = "i18n/tasks.rs"]
mod translations;

fn memory_record_enabled(scope: &str, repository_root: &str) -> bool {
    scope != "repository" && !repository_root.trim().is_empty()
}

fn memory_status_label(locale: crate::settings::Locale, status: &str) -> &'static str {
    let label = match status {
        "" => "Any status",
        "candidate" => "Candidate",
        "active" => "Active",
        "confirmed" => "Confirmed",
        "quarantined" => "Quarantined",
        "superseded" => "Superseded",
        "rejected" => "Rejected",
        "stale" => "Stale",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

fn incident_status_label(locale: crate::settings::Locale, status: &str) -> &'static str {
    let label = match status {
        "" => "All states",
        "unresolved" => "Unresolved",
        "resolved" => "Resolved",
        "ignored" => "Ignored",
        _ => "Unknown",
    };
    translations::text(locale, label)
}

fn task_inspection_menu(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    enabled: bool,
) -> Option<&'static str> {
    let mut target = None;
    ui.add_enabled_ui(enabled, |ui| {
        ui.menu_button(translations::text(locale, "Inspect"), |ui| {
            if ui
                .button(translations::text(locale, "Shared blackboard"))
                .clicked()
            {
                target = Some("Task blackboard");
                ui.close();
            }
            if ui
                .button(translations::text(locale, "Managed processes & output"))
                .clicked()
            {
                target = Some("Managed processes");
                ui.close();
            }
        });
    });
    target
}

fn advance_view_epoch(view_id: &mut u64) {
    *view_id = view_id.wrapping_add(1);
}

fn task_event_stream(task_id: &str) -> String {
    format!("task:{task_id}")
}

fn task_run_events_request(root: &str, task_id: &str, after: i64) -> Value {
    request(
        "event_page",
        json!({"root": root, "stream": task_event_stream(task_id), "after": after, "history": true}),
    )
}

fn plan_binding_request(
    root: &str,
    plan_id: &str,
    plan_task_id: &str,
    execution_task_id: &str,
    revision: &str,
) -> Value {
    request(
        "plan_bind_task",
        json!({"root": root, "id": plan_id, "task_id": plan_task_id,
            "execution_id": execution_task_id, "revision": revision, "confirmed": true}),
    )
}

fn vision_artifact_list_request(cursor: Option<Value>) -> Value {
    let mut args = json!({});
    if let Some(cursor) = cursor {
        args["cursor"] = cursor;
    }
    request("vision_artifact_list", args)
}

fn review_bundle_id(value: &Value) -> Option<&str> {
    let id = value["artifact_id"].as_str()?;
    (value["kind"] == "frontend-review-bundle"
        && id.len() == 28
        && id.starts_with("art_")
        && id[4..]
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)))
    .then_some(id)
}

fn review_bundle_ready(value: &Value) -> bool {
    value["review_ready"] == true && review_bundle_id(value).is_some()
}

fn event_trace_id(event: &Value) -> Option<&str> {
    linked_trace(event).or_else(|| event.get("payload").and_then(linked_trace))
}

fn event_request_id(event: &Value) -> Option<&str> {
    records::recovery_request_id(event)
        .or_else(|| event.get("payload").and_then(records::recovery_request_id))
}

fn safe_event_summary(text: &str) -> Option<String> {
    let text = text.trim();
    // Keep the exact event for navigation, but never project credentials from
    // free-form error/message strings into the default task timeline.
    if crate::inspector::sanitized_record(&json!(text)).as_str() != Some(text) {
        return None;
    }
    let lower = text.to_ascii_lowercase();
    if text.is_empty()
        || text
            .chars()
            .any(|character| matches!(character, '{' | '}' | '[' | ']' | '"'))
        || serde_json::from_str::<Value>(text).is_ok()
        || [
            "request_id",
            "request id",
            "trace_id",
            "trace id",
            "task_id",
            "task id",
            "execution_id",
            "execution id",
            "plan_id",
            "plan id",
            "id=",
            "id:",
        ]
        .iter()
        .any(|marker| lower.contains(marker))
    {
        return None;
    }
    let has_opaque_identifier = text
        .split(|c: char| !c.is_ascii_alphanumeric() && c != '_' && c != '-')
        .any(|token| {
            let token = token.to_ascii_lowercase();
            [
                "req_",
                "req-",
                "request_",
                "request-",
                "trace_",
                "trace-",
                "task_",
                "task-",
                "plan_",
                "plan-",
                "exec_",
                "exec-",
                "execution_",
                "execution-",
                "evt_",
                "evt-",
                "rcpt_",
                "rcpt-",
                "idemp_",
                "idemp-",
                "job_",
                "job-",
            ]
            .iter()
            .any(|prefix| token.starts_with(prefix))
                || (token.len() >= 16
                    && token.bytes().any(|byte| byte.is_ascii_digit())
                    && token.bytes().any(|byte| byte.is_ascii_alphabetic()))
                || (token.len() >= 8 && token.bytes().all(|byte| byte.is_ascii_digit()))
        });
    if has_opaque_identifier {
        return None;
    }
    let concise = text.split_whitespace().collect::<Vec<_>>().join(" ");
    Some(concise.chars().take(180).collect())
}

fn event_result_summary(event: &Value) -> Option<String> {
    [
        event["payload"]["error"]["message"].as_str(),
        event["payload"]["error"].as_str(),
        event["payload"]["message"].as_str(),
        event["payload"]["summary"].as_str(),
        event["payload"]["reason"].as_str(),
        event["payload"]["status"].as_str(),
        event["message"].as_str(),
        event["summary"].as_str(),
        event["reason"].as_str(),
        event["status"].as_str(),
    ]
    .into_iter()
    .flatten()
    .find_map(safe_event_summary)
}

fn receipt_outcome(locale: crate::settings::Locale, receipt: &Value) -> &'static str {
    match receipt.get("passed").and_then(Value::as_bool) {
        Some(true) => translations::text(locale, "Passing evidence"),
        Some(false) => translations::text(locale, "Evidence did not pass"),
        None => translations::text(locale, "Evidence outcome unavailable"),
    }
}

fn evidence_type_label(locale: crate::settings::Locale, evidence_type: &str) -> String {
    let label = match evidence_type {
        "source_review" => "Source review",
        "test" => "Test",
        "benchmark" => "Benchmark",
        _ => "Unknown evidence type",
    };
    translations::text(locale, label).into()
}

fn evidence_type_tooltip(locale: crate::settings::Locale, evidence_type: &str) -> String {
    if matches!(evidence_type, "source_review" | "test" | "benchmark") {
        evidence_type_label(locale, evidence_type)
    } else {
        format!(
            "{}\n{}: {evidence_type}",
            evidence_type_label(locale, evidence_type),
            translations::text(locale, "Raw evidence type")
        )
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum TaskResultKind {
    Contract,
    Events,
    Verification,
}

impl TaskResultKind {
    fn ui_label(self, locale: crate::settings::Locale) -> &'static str {
        translations::text(locale, self.label())
    }

    fn from_label(label: &str) -> Option<Self> {
        match label {
            "Inspect task contract" => Some(Self::Contract),
            "Run events" => Some(Self::Events),
            "Completion gate" => Some(Self::Verification),
            _ => None,
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Contract => "Contract",
            Self::Events => "Run history",
            Self::Verification => "Verification",
        }
    }

    fn request(self, root: &str, task_id: &str, after: i64) -> (&'static str, Value) {
        match self {
            Self::Contract => (
                "Inspect task contract",
                request("task", json!({"root":root,"id":task_id,"action":"get"})),
            ),
            Self::Events => ("Run events", task_run_events_request(root, task_id, after)),
            Self::Verification => (
                "Completion gate",
                request("task_gate", json!({"root":root,"id":task_id})),
            ),
        }
    }

    fn matches_task(self, snapshot: &Value, task_id: &str) -> bool {
        if task_id.is_empty() || snapshot["success"] != true {
            return false;
        }
        match self {
            Self::Contract => snapshot["task"]["task_id"].as_str() == Some(task_id),
            Self::Verification => snapshot["completion"]["task_id"].as_str() == Some(task_id),
            // Empty pages have no event identity. Their enclosing request and
            // scope fence are authoritative; any supplied identity must agree.
            Self::Events => snapshot["events"].as_array().is_some_and(|events| {
                let stream = task_event_stream(task_id);
                events
                    .iter()
                    .all(|event| event["stream_id"].as_str() == Some(stream.as_str()))
            }),
        }
    }
}

fn task_text(value: &Value, limit: usize) -> Option<String> {
    let safe = inspector::sanitized_record(value);
    let text = safe.as_str()?.trim();
    if text.is_empty() {
        return None;
    }
    let mut characters = text.chars();
    let mut result: String = characters.by_ref().take(limit).collect();
    if characters.next().is_some() {
        result.push_str("… [display shortened]");
    }
    Some(result)
}

fn task_title(locale: crate::settings::Locale, task: &Value) -> String {
    task_text(&task["contract"]["goal"], 180)
        .or_else(|| task_text(&task["goal"], 180))
        .unwrap_or_else(|| translations::text(locale, "Selected task").into())
}

pub(crate) fn task_state_label(locale: crate::settings::Locale, state: &str) -> String {
    let label = match state {
        "draft" => "Draft",
        "planned" => "Planned",
        "active" => "Active",
        "verifying" => "Verifying",
        "completed" => "Completed",
        "waiting" => "Waiting",
        "blocked" => "Blocked",
        "failed" => "Failed",
        "cancelled" => "Cancelled",
        "abandoned" => "Abandoned",
        _ => "Unknown status",
    };
    translations::text(locale, label).into()
}

fn task_state_tooltip(locale: crate::settings::Locale, state: &str) -> String {
    if matches!(
        state,
        "draft"
            | "planned"
            | "active"
            | "verifying"
            | "completed"
            | "waiting"
            | "blocked"
            | "failed"
            | "cancelled"
            | "abandoned"
    ) {
        task_state_label(locale, state)
    } else {
        format!(
            "{}\n{}: {state}",
            task_state_label(locale, state),
            translations::text(locale, "Raw status")
        )
    }
}

fn task_reported_status_label(locale: crate::settings::Locale, state: &str) -> String {
    format!(
        "{}: {}",
        translations::text(locale, "Reported status"),
        task_state_label(locale, state)
    )
}

fn task_inventory_text(ui: &mut egui::Ui, text: &str, heading: bool, rows: usize) {
    let mut font = if heading {
        egui::TextStyle::Heading
    } else {
        egui::TextStyle::Body
    }
    .resolve(ui.style());
    font.size = if heading { 15.0 } else { 12.0 };
    let color = if heading {
        ui.visuals().text_color()
    } else {
        theme::muted(ui)
    };
    let mut job = egui::text::LayoutJob::simple(text.to_owned(), font, color, ui.available_width());
    job.wrap.max_rows = rows;
    ui.add(egui::Label::new(job).wrap().selectable(false))
        .on_hover_text(text);
}

fn task_inventory_card_fields(task: &Value) -> Value {
    let goal = task
        .pointer("/contract/goal")
        .filter(|goal| goal.as_str().is_some_and(|text| !text.trim().is_empty()))
        .or_else(|| task.get("goal"));
    inspector::sanitized_record(&json!({
        "goal": goal,
        "status": task.get("status"),
        "owner": task.get("owner"),
        "updated_at": task.get("updated_at"),
        "next_action": task.get("next_action"),
        "checkpoint": {
            "next_action": task.pointer("/checkpoint/next_action"),
            "blockers": task.pointer("/checkpoint/blockers"),
        },
    }))
}

fn task_inventory_card(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    task: &Value,
    can_select: bool,
) -> egui::Response {
    let displayed = task_inventory_card_fields(task);
    let title = records::field(&displayed, "goal")
        .as_str()
        .filter(|text| !text.trim().is_empty())
        .unwrap_or(translations::text(locale, "Untitled task"));
    let state = records::field(&displayed, "status").as_str().unwrap_or("");
    let identity = records::selection_id("Tasks", task);
    let mut metadata = Vec::new();
    if let Some(owner) = displayed["owner"]
        .as_str()
        .filter(|owner| !owner.is_empty())
    {
        metadata.push(owner.to_owned());
    }
    let updated = records::field(&displayed, "updated_at");
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .map(|duration| duration.as_secs_f64());
    if let Some(relative) = records::relative_time("updated_at", updated, now) {
        metadata.push(format!(
            "{} {relative}",
            translations::text(locale, "Updated")
        ));
    } else if let Some(updated) = updated.as_str().filter(|value| !value.is_empty()) {
        metadata.push(format!(
            "{} {updated}",
            translations::text(locale, "Updated")
        ));
    }
    let next_step = displayed
        .pointer("/checkpoint/next_action")
        .and_then(Value::as_str)
        .filter(|text| !text.trim().is_empty())
        .or_else(|| {
            displayed["next_action"]
                .as_str()
                .filter(|text| !text.trim().is_empty())
        });
    let blocker = displayed
        .pointer("/checkpoint/blockers")
        .and_then(Value::as_array)
        .and_then(|blockers| {
            blockers
                .iter()
                .filter_map(Value::as_str)
                .find(|text| !text.trim().is_empty())
        });
    let mut tooltip = format!("{title}\n{}", task_state_tooltip(locale, state));
    if !metadata.is_empty() {
        tooltip.push('\n');
        tooltip.push_str(&metadata.join(" · "));
    }
    tooltip.push('\n');
    tooltip.push_str(translations::text(
        locale,
        "Open the task to review its contract, run history and verification.",
    ));
    ui.add_enabled_ui(can_select && identity.is_some(), |ui| {
        let background = ui.painter().add(egui::Shape::Noop);
        let frame = egui::Frame::new().inner_margin(12).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.spacing_mut().item_spacing.y = 5.0;
            task_inventory_text(ui, title, true, 2);
            theme::badge(
                ui,
                &task_state_label(locale, state),
                theme::state_color(ui, state),
            );
            if identity.is_none() {
                task_inventory_text(
                    ui,
                    translations::text(locale, "Reload tasks to open this item."),
                    false,
                    2,
                );
            } else if let Some(blocker) = blocker.filter(|_| state == "blocked") {
                task_inventory_text(
                    ui,
                    &format!("{} · {blocker}", translations::text(locale, "Waiting on")),
                    false,
                    2,
                );
            } else if let Some(next_step) = next_step {
                task_inventory_text(
                    ui,
                    &format!("{} · {next_step}", translations::text(locale, "Next")),
                    false,
                    2,
                );
            }
        });
        let response = ui.interact(
            frame.response.rect,
            ui.make_persistent_id("open_task_inventory_card"),
            egui::Sense::click(),
        );
        response
            .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), title));
        let active = response.hovered() || response.has_focus();
        ui.painter().set(
            background,
            egui::Shape::rect_filled(
                response.rect,
                10,
                if active {
                    ui.visuals().widgets.hovered.bg_fill
                } else {
                    ui.visuals().window_fill
                },
            ),
        );
        ui.painter().rect_stroke(
            response.rect,
            10,
            egui::Stroke::new(
                1.0,
                if active {
                    theme::accent(ui)
                } else {
                    ui.visuals().window_stroke.color
                },
            ),
            egui::StrokeKind::Inside,
        );
        response
            .on_hover_cursor(egui::CursorIcon::PointingHand)
            .on_hover_text(tooltip)
    })
    .inner
}

fn completion_outcome(
    locale: crate::settings::Locale,
    completion: &Value,
) -> (&'static str, &'static str, Option<bool>) {
    match completion["complete"].as_bool() {
        Some(true) => (
            translations::text(locale, "Completion gate satisfied"),
            translations::text(locale, "The Hub reports passing evidence for the required criteria. Task status is managed separately."),
            Some(true),
        ),
        Some(false) => (
            translations::text(locale, "Completion gate not satisfied"),
            translations::text(locale, "Resolve the missing or stale evidence, then check verification again."),
            Some(false),
        ),
        None => (
            translations::text(locale, "Verification not reported"),
            translations::text(locale, "The response does not contain a valid completion result."),
            None,
        ),
    }
}

fn render_observed_list(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &str,
    value: &Value,
    empty: &str,
) {
    ui.label(theme::title(title, 14.0));
    let Some(items) = value.as_array() else {
        ui.small(translations::text(
            locale,
            "Not reported in the loaded task.",
        ));
        return;
    };
    if items.is_empty() {
        ui.small(empty);
        return;
    }
    for (index, item) in items.iter().take(64).enumerate() {
        ui.horizontal_top(|ui| {
            ui.add_sized(
                [22.0, 20.0],
                egui::Label::new(
                    egui::RichText::new(format!("{:02}", index + 1))
                        .size(11.0)
                        .color(theme::muted(ui)),
                ),
            );
            ui.add(
                egui::Label::new(
                    task_text(item, 4_000)
                        .unwrap_or_else(|| translations::text(locale, "Entry unavailable").into()),
                )
                .wrap(),
            );
        });
        ui.add_space(3.0);
    }
    if items.len() > 64 {
        ui.small(format!(
            "{} {} {}",
            translations::text(locale, "Showing 64 of"),
            items.len(),
            translations::text(
                locale,
                "entries. Technical data contains the full response."
            ),
        ));
    }
}

fn render_contract_entries(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    title: &str,
    item_label: &str,
    items: &mut Vec<String>,
) {
    ui.push_id(title, |ui| {
        ui.label(theme::title(title, 13.0));
        let mut remove = None;
        for (index, entry) in items.iter_mut().enumerate() {
            ui.push_id(index, |ui| {
                let label = ui
                    .horizontal_wrapped(|ui| {
                        let label = ui.label(format!("{item_label} {}", index + 1));
                        if theme::quiet_button(ui, translations::text(locale, "Remove")).clicked() {
                            remove = Some(index);
                        }
                        label
                    })
                    .inner;
                ui.add(
                    egui::TextEdit::multiline(entry)
                        .desired_rows(2)
                        .desired_width(f32::INFINITY),
                )
                .labelled_by(label.id);
            });
        }
        if let Some(index) = remove {
            items.remove(index);
        }
        if theme::quiet_button(
            ui,
            &format!(
                "{} {}",
                translations::text(locale, "Add"),
                item_label.to_lowercase()
            ),
        )
        .clicked()
        {
            items.push(String::new());
        }
    });
}

fn task_editor_step(ui: &mut egui::Ui, number: &str, title: &str, detail: &str) {
    ui.horizontal_top(|ui| {
        theme::badge(ui, number, theme::accent(ui));
        ui.vertical(|ui| {
            ui.label(theme::title(title, 16.0));
            ui.add(
                egui::Label::new(
                    egui::RichText::new(detail)
                        .size(12.0)
                        .color(theme::muted(ui)),
                )
                .wrap(),
            );
        });
    });
    ui.add_space(10.0);
}

impl Desktop {
    /// A recorded link is valid only in the project where it was displayed.
    pub(crate) fn open_linked_task(
        &mut self,
        ctx: &egui::Context,
        root: &str,
        scope_id: u64,
        task_id: &str,
    ) -> bool {
        if root != self.repo || scope_id != self.scope_id || root.trim().is_empty() {
            self.status = translations::text(self.locale, "This task link belongs to a previous project selection. Reload its source in the current project.").into();
            return false;
        }
        if !self.can_navigate() || task_id.trim().is_empty() || task_id != task_id.trim() {
            return false;
        }
        let (_, payload) = TaskResultKind::Contract.request(root, task_id, 0);
        let (key, mutating) = request_operation_key(&payload);
        if self.operation_conflicts_in_scope(&key, mutating, root) {
            self.status = translations::text(
                self.locale,
                "A task contract is still loading. Try this link again after it finishes.",
            )
            .into();
            return false;
        }
        let (page, view) = view_destination("Tasks").expect("task view exists");
        if !self.navigate(page, view) || !self.select_task_target(task_id) {
            return false;
        }
        let before = self.next_request_id;
        // Exact task inspection does not inherit list search/status filters.
        self.open_selected_task(ctx);
        self.next_request_id != before
    }

    /// Carry an explicitly chosen clean plan task into the execution chooser.
    /// Ordinary navigation continues to restore each view's independent drafts.
    pub(crate) fn choose_plan_execution_task(
        &mut self,
        ctx: &egui::Context,
        root: &str,
        scope_id: u64,
        draft: PlanDraft,
    ) -> bool {
        if root != self.repo || scope_id != self.scope_id || root.trim().is_empty() {
            self.status = translations::text(self.locale, "This plan selection belongs to a previous project. Reload the plan before linking an execution task.").into();
            return false;
        }
        if !self.can_navigate()
            || !matches!(self.current(), "Plans" | "Plan board")
            || draft.task_id.is_empty()
            || !draft.matches(&self.entity, &self.plan_task, &self.revision)
            || !draft.patch().is_empty()
            || !self.plan_draft.as_ref().is_some_and(|current| {
                current.matches(&draft.plan_id, &draft.task_id, &draft.revision)
                    && current.patch().is_empty()
            })
        {
            self.status = translations::text(self.locale, "Save or restore the selected plan task and load its current revision before linking an execution task.").into();
            return false;
        }
        let payload = request(
            "task_page",
            json!({
                "root": root, "offset":0, "limit":100,
                "status":"", "query":"", "include_counts":false
            }),
        );
        let (key, mutating) = request_operation_key(&payload);
        if self.operation_conflicts_in_scope(&key, mutating, root) {
            self.status = translations::text(
                self.locale,
                "The task list is still loading. Try choosing an execution task after it finishes.",
            )
            .into();
            return false;
        }
        let (page, view) = view_destination("Tasks").expect("task view exists");
        if !self.navigate(page, view) {
            return false;
        }
        if self.task_form_dirty() {
            self.status = translations::text(
                self.locale,
                "Save or discard your task draft before choosing an execution task for this plan.",
            )
            .into();
            self.shell.open_plan_editor = true;
            return false;
        }
        if self
            .plan_draft
            .as_ref()
            .is_some_and(|current| !current.patch().is_empty())
        {
            self.status = translations::text(
                self.locale,
                "Review your retained plan draft before choosing another plan task.",
            )
            .into();
            self.shell.drafts_open = true;
            return false;
        }
        if !self.select_task_target("") {
            return false;
        }
        self.plan_task = draft.task_id.clone();
        self.revision = draft.revision.clone();
        self.plan_draft = Some(draft);
        self.task_query.clear();
        self.task_status.clear();
        self.task_offset = 0;
        self.task_back.clear();
        self.task_limit = 100;
        self.filter.clear();
        self.clear_response();
        self.submit(ctx, "Tasks".into(), payload);
        true
    }

    fn plan_binding_blocker(&self, draft: &PlanDraft) -> Option<&'static str> {
        if !self.can_edit_context() {
            return Some("Resolve the open prompt before binding an execution task.");
        }
        if draft.revision.is_empty() || self.revision != draft.revision {
            return Some("Return to the plan task to reload its current revision before binding.");
        }
        if !draft.patch().is_empty() {
            return Some("Save or discard the plan task draft before binding.");
        }
        if self.task_form_dirty() {
            return Some(
                "Save or discard the execution task draft before binding its persisted contract.",
            );
        }

        let matches_saved_contract = !self.repo.trim().is_empty()
            && !self.entity.trim().is_empty()
            && !draft.task_id.is_empty()
            && draft.execution_graph().is_some_and(|graph| {
                self.task_contract_lists.as_ref().is_some_and(|lists| {
                    let task = &lists.observed_task;
                    task["task_id"].as_str() == Some(self.entity.as_str())
                        && task["context"]["session_id"]
                            .as_str()
                            .is_some_and(|session| !session.is_empty())
                        && task["contract"]["acceptance_criteria"]
                            == json!(draft.acceptance_criteria())
                        && task["contract"]["slo_profile"]["verified_execution"] == graph
                })
            });
        (!matches_saved_contract).then_some(
            "Load a saved task with a session, matching criteria and the same execution graph.",
        )
    }

    fn draft_execution_from_plan(&mut self, draft: &PlanDraft) -> bool {
        if self.repo.trim().is_empty()
            || !draft.patch().is_empty()
            || self.revision != draft.revision
            || self.task_form_dirty()
        {
            self.status = translations::text(self.locale, "Save or discard your task draft and reload the selected plan before preparing execution.").into();
            return false;
        }
        let Some(graph) = draft.execution_graph() else {
            self.status = translations::text(self.locale, "Add explicit evidence types to the plan's acceptance criteria before creating an execution task.").into();
            return false;
        };
        if !self.select_task_target("") {
            return false;
        }
        self.goal = draft.original["title"].as_str().unwrap_or_default().into();
        self.description = draft.original["description"]
            .as_str()
            .unwrap_or_default()
            .into();
        self.criteria = draft.acceptance_criteria().join("\n");
        self.task_slo = serde_json::to_string_pretty(&json!({"verified_execution":graph}))
            .expect("An observed JSON graph serializes");
        self.task_contract_lists = Some(TaskContractLists {
            observed_task: Value::Null,
            criteria: draft.acceptance_criteria().to_vec(),
            non_goals: Vec::new(),
            constraints: Vec::new(),
        });
        let timestamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        self.task_session = format!("desktop-plan-{}-{timestamp:x}", std::process::id());
        self.shell.open_plan_editor = true;
        self.status = translations::text(
            self.locale,
            "Execution draft prepared from the saved plan. Review it before creating the task.",
        )
        .into();
        true
    }

    /// Open the chosen row as a workspace instead of an auxiliary JSON dialog.
    /// The caller must select the exact task through `select_task_target` first.
    pub(crate) fn open_selected_task(&mut self, ctx: &egui::Context) {
        self.open_task_result(ctx, TaskResultKind::Contract, 0);
    }

    pub(crate) fn open_selected_task_run(&mut self, ctx: &egui::Context) {
        self.open_task_result(ctx, TaskResultKind::Events, 0);
    }

    fn open_task_result(&mut self, ctx: &egui::Context, kind: TaskResultKind, after: i64) {
        if !self.can_edit_context() || self.repo.trim().is_empty() || self.entity.is_empty() {
            return;
        }
        let (label, payload) = kind.request(&self.repo, &self.entity, after);
        let (key, mutating) = request_operation_key(&payload);
        if self.operation_conflicts_in_scope(&key, mutating, &self.repo) {
            self.status = translations::text(self.locale, "{label} is still loading. The current section was kept; try again after it finishes.").replace("{label}", translations::text(self.locale, label));
            return;
        }
        // Rapidly changing sections cannot let a slower earlier read replace
        // the newly selected section. Pending writes keep their own receipts.
        advance_view_epoch(&mut self.view_id);
        self.clear_response();
        self.snapshot_view = label.into();
        self.shell.expanded_actions = false;
        self.shell.open_plan_editor = false;
        if kind == TaskResultKind::Events {
            self.history_cursor = after;
        }
        self.submit(ctx, label.into(), payload);
    }

    fn observed_selected_task(&self) -> Option<Value> {
        let exact = |task: &&Value| task["task_id"].as_str() == Some(self.entity.as_str());
        self.snapshot
            .as_ref()
            .filter(|snapshot| snapshot["success"] == true)
            .and_then(|snapshot| snapshot.get("task"))
            .filter(exact)
            .or_else(|| {
                self.task_contract_lists
                    .as_ref()
                    .map(|lists| &lists.observed_task)
                    .filter(exact)
            })
            .or_else(|| {
                self.view_cache
                    .iter()
                    .rev()
                    .filter(|(scope, view, cached)| {
                        *scope == self.scope_id
                            && matches!(view.as_str(), "Tasks" | "Run history")
                            && cached.entity == self.entity
                    })
                    .find_map(|(_, _, cached)| {
                        cached
                            .task_form
                            .lists
                            .as_ref()
                            .map(|lists| &lists.observed_task)
                            .filter(exact)
                    })
            })
            .map(inspector::sanitized_record)
    }

    /// Draw readable task results in the main content area. The shell retains
    /// ownership of the technical-response toggle and surrounding page layout.
    pub(crate) fn render_task_result(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        if self.raw_view || !matches!(self.current(), "Tasks" | "Run history") {
            return false;
        }
        let Some(kind) = TaskResultKind::from_label(&self.snapshot_view) else {
            return false;
        };
        let snapshot = self.snapshot.clone();
        let task = self.observed_selected_task();
        let mut destination = None;
        let mut inspection = None;
        let mut back_to_list = false;
        let compact = ctx.input(|input| input.content_rect().height() < 650.0);
        ui.scope(|ui| {
            ui.set_min_width(ui.available_width());
            if compact {
                ui.spacing_mut().button_padding.x = 8.0;
                ui.spacing_mut().item_spacing.x = 6.0;
            }
            let title = task.as_ref().map(|task| task_title(self.locale, task)).unwrap_or_else(|| translations::text(self.locale, "Selected task").into());
            if compact {
                let compact_title = title.split_whitespace().collect::<Vec<_>>().join(" ");
                ui.horizontal(|ui| {
                    if ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Back to task list"))).inner.clicked() {
                        back_to_list = true;
                    }
                    inspection = task_inspection_menu(ui, self.locale, self.can_navigate() && !self.entity.is_empty());
                    ui.add(egui::Label::new(theme::title(compact_title, 18.0))
                        .truncate()).on_hover_text(&title);
                });
            } else {
                ui.horizontal_wrapped(|ui| {
                    if ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "Back to task list"))).inner.clicked() {
                        back_to_list = true;
                    }
                    inspection = task_inspection_menu(ui, self.locale, self.can_navigate() && !self.entity.is_empty());
                });
                ui.add(egui::Label::new(theme::title(&title, 24.0)).wrap());
            }
            if let Some(task) = &task {
                ui.horizontal_wrapped(|ui| {
                    if let Some(status) = task_text(&task["status"], 80) {
                        // Keep the same concise context at compact heights.
                        if compact {
                            ui.label(task_reported_status_label(self.locale, &status))
                                .on_hover_text(task_state_tooltip(self.locale, &status));
                        } else {
                            let color = match status.as_str() {
                                "completed" | "done" => theme::status_color(ui, Some(true)),
                                "failed" => ui.visuals().error_fg_color,
                                "blocked" => ui.visuals().warn_fg_color,
                                "active" | "verifying" => theme::accent(ui),
                                _ => theme::muted(ui),
                            };
                            theme::badge(
                                ui,
                                &task_reported_status_label(self.locale, &status),
                                color,
                            )
                            .on_hover_text(task_state_tooltip(self.locale, &status));
                        }
                    }
                    if compact {
                        if kind != TaskResultKind::Contract {
                            ui.small(translations::text(self.locale, "Last loaded contract"));
                        }
                    } else {
                        if let Some(phase) = task_text(&task["checkpoint"]["phase"], 100) {
                            ui.small(format!("{}: {phase}", translations::text(self.locale, "Phase")));
                        }
                        if let Some(owner) = task_text(&task["owner"], 100) {
                            ui.small(format!("{}: {owner}", translations::text(self.locale, "Owner")));
                        }
                    }
                });
                if !compact && kind != TaskResultKind::Contract {
                    ui.small(translations::text(self.locale, "Task context is from its last loaded contract."));
                }
                if task["stale"] == true {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The task heartbeat has expired. Refresh its contract before relying on its execution status."));
                }
            } else {
                ui.small(translations::text(self.locale, "Open Contract to load this task's goal and current status."));
            }
            ui.add_space(if compact { 2.0 } else { 4.0 });
            let mut binding_blocker = None;
            ui.horizontal_wrapped(|ui| {
                for target in [TaskResultKind::Contract, TaskResultKind::Events, TaskResultKind::Verification] {
                    if ui.add_enabled_ui(self.can_edit_context() && !self.entity.is_empty(),
                        |ui| theme::tab(ui, target.ui_label(self.locale), kind == target)).inner.clicked() {
                        destination = Some(target);
                    }
                }
                if kind == TaskResultKind::Contract && self.current() == "Tasks"
                    && ui.add_enabled_ui(self.can_edit_context() && !self.task_contract_revision.is_empty(),
                        |ui| theme::quiet_button(ui, translations::text(self.locale, "Edit contract"))).inner.clicked() {
                    self.shell.open_plan_editor = true;
                }
                if let Some(draft) = self.plan_draft.as_ref().filter(|draft| self.current() == "Tasks" && !draft.task_id.is_empty()).cloned() {
                    let title = task_text(&draft.original["title"], 240).unwrap_or_else(|| translations::text(self.locale, "Selected plan task").into());
                    let plan_title = task_text(&json!(draft.display_title(self.locale)), 160).unwrap_or_else(|| translations::text(self.locale, "Selected plan").into());
                    binding_blocker = self.plan_binding_blocker(&draft);
                    if ui.add_enabled_ui(binding_blocker.is_none(),
                        |ui| theme::quiet_button(ui, translations::text(self.locale, "Link to plan task"))).inner
                        .on_hover_text(format!("{plan_title} / {title}"))
                        .clicked() {
                        self.confirm(translations::text(self.locale, "Bind execution task"), plan_binding_request(&self.repo,
                            &draft.plan_id, &draft.task_id, &self.entity, &draft.revision));
                    }
                }
                if ui.add_enabled_ui(self.can_edit_context(), |ui| theme::quiet_button(ui, translations::text(self.locale, "More actions"))).inner.clicked() {
                    self.shell.expanded_actions = true;
                }
            });
            if let Some(reason) = binding_blocker {
                ui.small(translations::text(self.locale, reason));
            }
        });
        if let Some(target) = inspection {
            self.open_task_observability(ctx, target);
            return true;
        }
        if back_to_list {
            let payload = self.task_inventory_request();
            let (key, mutating) = request_operation_key(&payload);
            if self.operation_conflicts_in_scope(&key, mutating, &self.repo) {
                self.status = translations::text(self.locale, "The task list is still loading. The current section was kept; try again after it finishes.").into();
                return true;
            }
            advance_view_epoch(&mut self.view_id);
            self.clear_response();
            self.submit(ctx, self.current().into(), payload);
            return true;
        }
        if let Some(destination) = destination {
            self.open_task_result(ctx, destination, 0);
            return true;
        }
        ui.add_space(10.0);
        let Some(snapshot) = snapshot else {
            if self.current_read_is_pending() {
                let loading = match kind {
                    TaskResultKind::Contract => {
                        translations::text(self.locale, "Loading contract…")
                    }
                    TaskResultKind::Events => {
                        translations::text(self.locale, "Loading run history…")
                    }
                    TaskResultKind::Verification => {
                        translations::text(self.locale, "Loading verification…")
                    }
                };
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(loading);
                });
            } else if self.response_error.is_none() {
                theme::empty_state(
                    ui,
                    translations::text(self.locale, "No result loaded"),
                    translations::text(self.locale, "Open a section to load the selected task."),
                );
            }
            return true;
        };
        if snapshot["success"] != true {
            inspector::render_record(ui, self.locale, "Task request", &snapshot);
            return true;
        }
        if !kind.matches_task(&snapshot, &self.entity) {
            ui.colored_label(ui.visuals().warn_fg_color,
                translations::text(self.locale, "This response does not identify the selected task. Reopen the section to load matching data."));
            return true;
        }
        egui::ScrollArea::vertical()
            .id_salt(("task_workspace", kind.label(), &self.entity))
            .auto_shrink([false, false])
            .show(ui, |ui| match kind {
                TaskResultKind::Contract => Self::render_task_contract_result(
                    ui,
                    self.locale,
                    &snapshot["task"],
                    &self.entity,
                ),
                TaskResultKind::Events => self.render_run_events(ui, ctx),
                TaskResultKind::Verification => self.render_completion_gate(ui, ctx),
            });
        true
    }

    fn render_task_contract_result(
        ui: &mut egui::Ui,
        locale: crate::settings::Locale,
        task: &Value,
        task_id: &str,
    ) {
        let task = inspector::sanitized_record(task);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.label(theme::title(translations::text(locale, "Next step"), 17.0));
                if ui
                    .small_button(translations::text(locale, "Copy task ID"))
                    .clicked()
                {
                    ui.ctx().copy_text(task_id.to_owned());
                }
            });
            ui.add(
                egui::Label::new(
                    task_text(&task["checkpoint"]["next_action"], 4_000).unwrap_or_else(|| {
                        translations::text(locale, "No next step has been recorded yet.").into()
                    }),
                )
                .wrap(),
            );
            if task["checkpoint"]["blockers"]
                .as_array()
                .is_some_and(|items| !items.is_empty())
            {
                ui.add_space(6.0);
                theme::badge(
                    ui,
                    translations::text(locale, "Needs attention"),
                    ui.visuals().warn_fg_color,
                );
                render_observed_list(
                    ui,
                    locale,
                    translations::text(locale, "Recorded blockers"),
                    &task["checkpoint"]["blockers"],
                    translations::text(locale, "No blockers recorded."),
                );
            }
        });
        ui.add_space(10.0);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(theme::title(translations::text(locale, "Goal & acceptance"), 18.0));
            ui.add(egui::Label::new(task_text(&task["contract"]["goal"], 8_000)
                .unwrap_or_else(|| translations::text(locale, "Goal unavailable.").into())).wrap());
            if let Some(description) = task_text(&task["contract"]["description"], 8_000) {
                ui.add_space(4.0);
                ui.add(egui::Label::new(description).wrap());
            }
            ui.add_space(8.0);
            render_observed_list(ui, locale, translations::text(locale, "Acceptance criteria"), &task["contract"]["acceptance_criteria"],
                translations::text(locale, "No acceptance criteria were reported."));
            ui.add_space(6.0);
            ui.small(translations::text(locale, "Task status alone does not establish verification. Open Verification to inspect current completion evidence."));
        });
        ui.add_space(10.0);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::section_heading(
                ui,
                translations::text(locale, "Scope & constraints"),
                translations::text(locale, "Boundaries recorded in this task contract."),
            );
            ui.horizontal_wrapped(|ui| {
                for (field, label) in [
                    ("scope", translations::text(locale, "Scope")),
                    ("risk_profile", translations::text(locale, "Risk profile")),
                ] {
                    if let Some(text) = task_text(&task["contract"][field], 100) {
                        theme::badge(ui, &format!("{label}: {text}"), theme::muted(ui));
                    }
                }
            });
            ui.add_space(6.0);
            render_observed_list(
                ui,
                locale,
                translations::text(locale, "Non-goals"),
                &task["contract"]["non_goals"],
                translations::text(locale, "None recorded."),
            );
            ui.add_space(6.0);
            render_observed_list(
                ui,
                locale,
                translations::text(locale, "Constraints"),
                &task["contract"]["constraints"],
                translations::text(locale, "None recorded."),
            );
        });
    }

    fn render_task_workflow(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.entity.is_empty() {
            ui.small(translations::text(self.locale, "Choose a task to review its contract, inspect verification evidence, or change its status."));
            return;
        }
        theme::card(ui).show(ui, |ui| {
            theme::section_heading(ui, translations::text(self.locale, "Selected task"), translations::text(self.locale, "Review its contract, evidence and next action."));
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(!self.repo.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Inspect task contract"))).clicked() {
                    self.open_selected_task(ctx);
                }
                if ui.add_enabled(!self.repo.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Check completion receipts"))).clicked() {
                    self.open_task_result(ctx, TaskResultKind::Verification, 0);
                }
            });
            ui.collapsing(translations::text(self.locale, "Change task status"), |ui| {
                let label = ui.label(translations::text(self.locale, "Reason for this change"));
                ui.add(egui::TextEdit::multiline(&mut self.reason).desired_rows(2)
                    .hint_text(translations::text(self.locale, "Describe what changed and why"))
                    .desired_width(f32::INFINITY)).labelled_by(label.id);
                let enabled = !self.repo.trim().is_empty() && !self.reason.trim().is_empty();
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_label(translations::text(self.locale, "Move to"))
                        .selected_text(task_state_label(self.locale, &self.task_target))
                        .show_ui(ui, |ui| {
                        for state in ["active", "verifying", "blocked", "planned", "waiting", "cancelled", "abandoned"] {
                            ui.selectable_value(
                                &mut self.task_target,
                                state.into(),
                                task_state_label(self.locale, state),
                            );
                        }
                    });
                    if ui.add_enabled(enabled, egui::Button::new(translations::text(self.locale, "Change status"))).clicked() {
                        self.confirm(translations::text(self.locale, "Transition"), request("task", json!({"root": self.repo, "id": self.entity,
                            "reason": self.reason, "status": self.task_target, "action": "transition", "confirmed": true})));
                    }
                });
                ui.small(translations::text(self.locale, "Completion requires the Hub to verify current evidence for every acceptance criterion."));
                ui.horizontal_wrapped(|ui| {
                    for (title, label, action) in [(translations::text(self.locale, "Complete"), translations::text(self.locale, "Complete verified task"), "complete"), (translations::text(self.locale, "Fail"), translations::text(self.locale, "Mark task as failed"), "fail")] {
                        if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                            self.confirm(translations::text(self.locale, title), request("task", json!({"root": self.repo, "id": self.entity,
                                "reason": self.reason, "action": action, "confirmed": true})));
                        }
                    }
                });
                if self.reason.trim().is_empty() { ui.small(translations::text(self.locale, "Enter a reason to enable a status change.")); }
            });
        });
    }

    fn render_run_events(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let Some(snapshot) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Run events")
            .cloned()
        else {
            return;
        };
        theme::section_heading(
            ui,
            translations::text(self.locale, "Run and verification events"),
            translations::text(
                self.locale,
                "Follow recorded work and open the evidence behind each step.",
            ),
        );
        let events = snapshot["events"].as_array().cloned().unwrap_or_default();
        let next = snapshot["next_seq"].as_i64();
        let has_more = snapshot["has_more"].as_bool();
        ui.horizontal_wrapped(|ui| {
            ui.label(format!(
                "{} {}",
                events.len(),
                translations::text(self.locale, "events on this page")
            ));
            ui.small(format!(
                "{}: {} · {}",
                translations::text(self.locale, "Next sequence"),
                next.map(|value| value.to_string())
                    .unwrap_or_else(|| "—".into()),
                match has_more {
                    Some(true) => translations::text(self.locale, "More events available"),
                    Some(false) => translations::text(self.locale, "End of retained page history"),
                    None => translations::text(self.locale, "More events not reported"),
                }
            ));
        });
        let mut load_after = None;
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    self.can_edit_context() && self.history_cursor > 0,
                    egui::Button::new(translations::text(self.locale, "First event page")),
                )
                .clicked()
            {
                load_after = Some(0);
            }
            if ui
                .add_enabled(
                    self.can_edit_context()
                        && has_more == Some(true)
                        && next.is_some_and(|next| next > self.history_cursor),
                    egui::Button::new(translations::text(self.locale, "Next event page")),
                )
                .clicked()
            {
                load_after = next;
            }
        });
        if let Some(after) = load_after {
            self.open_task_result(ctx, TaskResultKind::Events, after);
            return;
        }
        if snapshot["retention_gap_metadata_available"] != true {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "History completeness is not established; retention metadata is unavailable.",
                ),
            );
        }
        if snapshot["cursor_reset"] == true {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "The Hub reset the event cursor to retained history.",
                ),
            );
        }
        if let Some(gaps) = snapshot["gap_ranges"]
            .as_array()
            .filter(|gaps| !gaps.is_empty())
        {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                format!(
                    "{} {}",
                    gaps.len(),
                    translations::text(self.locale, "retention gap(s) reported in event history.")
                ),
            );
            for gap in gaps.iter().take(8) {
                if let (Some(from), Some(to)) = (gap["from_seq"].as_u64(), gap["to_seq"].as_u64()) {
                    ui.small(format!(
                        "{} {from}–{to}",
                        translations::text(self.locale, "Missing sequences")
                    ));
                }
            }
        }
        ui.add_space(8.0);
        if events.is_empty() {
            theme::empty_state(
                ui,
                translations::text(self.locale, "No retained events for this task stream."),
                translations::text(
                    self.locale,
                    "Refresh this section after the task records another event.",
                ),
            );
        }
        for (index, event) in events.iter().take(100).enumerate() {
            let kind = task_text(&event["kind"], 100)
                .unwrap_or_else(|| translations::text(self.locale, "Event").into());
            let seq = event["seq"].as_u64();
            let outcome = match event["payload"]["success"].as_bool() {
                Some(true) => translations::text(self.locale, "Reported success"),
                Some(false) => translations::text(self.locale, "Reported failure"),
                None => translations::text(self.locale, "Outcome not reported"),
            };
            let trace_id = event_trace_id(event).map(str::to_owned);
            let request_id = event_request_id(event).map(str::to_owned);
            let mut open_trace = false;
            let mut open_request = false;
            ui.push_id(("task_event", index), |ui| theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.strong(kind);
                    if let Some(seq) = seq {
                        ui.label(format!("{} {seq}", translations::text(self.locale, "Event")));
                    }
                    let color = if event["payload"]["success"] == false { ui.visuals().error_fg_color }
                        else { theme::status_color(ui, event["payload"]["success"].as_bool()) };
                    theme::badge(ui, outcome, color);
                });
                if let Some(summary) = event_result_summary(event) {
                    ui.label(summary);
                } else {
                    ui.small(translations::text(self.locale, "No safe concise summary available; structured or identifier-like content is hidden."));
                }
                ui.horizontal_wrapped(|ui| {
                    if trace_id.is_some()
                        && ui
                            .add_enabled(
                                self.can_navigate(),
                                egui::Button::new(translations::text(self.locale, "Open linked trace")),
                            )
                            .clicked()
                    {
                        open_trace = true;
                    }
                    if request_id.is_some()
                        && ui
                            .add_enabled(
                                self.can_navigate(),
                                egui::Button::new(translations::text(self.locale, "Find trace for related request")),
                            )
                            .clicked()
                    {
                        open_request = true;
                    }
                    if trace_id.is_none() && request_id.is_none() {
                        ui.small(translations::text(self.locale, "No trace or request link is recorded for this event."));
                    }
                });
            }));
            ui.add_space(6.0);
            if open_trace {
                if let Some(trace_id) = trace_id {
                    self.open_linked_trace(ctx, trace_id);
                    return;
                }
            }
            if open_request {
                if let Some(request_id) = request_id {
                    self.open_request_trace_search(ctx, request_id);
                    return;
                }
            }
        }
        if events.len() > 100 {
            ui.small(format!(
                "{} 100 {} {} {}",
                translations::text(self.locale, "Showing"),
                translations::text(self.locale, "of"),
                events.len(),
                translations::text(
                    self.locale,
                    "returned events. Technical data contains the full response."
                ),
            ));
        }
    }

    fn render_completion_gate(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let Some(completion) = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Completion gate")
            .and_then(|snapshot| snapshot.get("completion"))
            .cloned()
        else {
            return;
        };
        let completion = inspector::sanitized_record(&completion);
        let (label, explanation, complete) = completion_outcome(self.locale, &completion);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.heading(translations::text(self.locale, "Completion verification"));
            theme::badge(
                ui,
                label,
                if complete == Some(true) {
                    theme::status_color(ui, Some(true))
                } else {
                    ui.visuals().warn_fg_color
                },
            );
            ui.add(egui::Label::new(explanation).wrap());
            ui.add_space(6.0);
            ui.horizontal_wrapped(|ui| {
                for (key, label) in [
                    (
                        "satisfied_criteria",
                        translations::text(self.locale, "Satisfied"),
                    ),
                    (
                        "unsatisfied_criteria",
                        translations::text(self.locale, "Missing evidence"),
                    ),
                    (
                        "stale_criteria",
                        translations::text(self.locale, "Stale evidence"),
                    ),
                ] {
                    let count = completion[key]
                        .as_array()
                        .map(|items| items.len().to_string())
                        .unwrap_or_else(|| "—".into());
                    let color = match key {
                        "satisfied_criteria" => theme::status_color(ui, Some(true)),
                        "unsatisfied_criteria" => ui.visuals().error_fg_color,
                        _ => ui.visuals().warn_fg_color,
                    };
                    theme::badge(ui, &format!("{label}: {count}"), color);
                }
            });
            ui.small(translations::text(
                self.locale,
                "— means the count was not reported.",
            ));
        });
        ui.add_space(8.0);
        for (key, title) in [
            (
                "satisfied_criteria",
                translations::text(self.locale, "Satisfied criteria"),
            ),
            (
                "unsatisfied_criteria",
                translations::text(self.locale, "Unsatisfied criteria"),
            ),
            (
                "stale_criteria",
                translations::text(self.locale, "Stale criteria"),
            ),
        ] {
            if let Some(criteria) = completion[key].as_array().filter(|items| !items.is_empty()) {
                ui.push_id(("completion_criteria", key), |ui| {
                    theme::card(ui).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.small(format!(
                            "{} {}",
                            criteria.len(),
                            translations::text(self.locale, "recorded")
                        ));
                        render_observed_list(
                            ui,
                            self.locale,
                            translations::text(self.locale, title),
                            &completion[key],
                            translations::text(self.locale, "None reported."),
                        );
                    })
                });
                ui.add_space(8.0);
            }
        }
        let receipts = completion["receipts"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        ui.add_space(8.0);
        ui.heading(match completion["receipts"].as_array() {
            Some(receipts) => format!(
                "{} ({})",
                translations::text(self.locale, "Verification receipts"),
                receipts.len()
            ),
            None => translations::text(self.locale, "Verification receipts · details unavailable")
                .into(),
        });
        if receipts.is_empty() {
            ui.small(if completion["receipts"].is_array() {
                translations::text(self.locale, "No verification receipts were returned. Run the required checks through the execution workflow, then check verification again.")
            } else {
                translations::text(self.locale, "Receipt details were not reported in this response.")
            });
        }
        for (index, receipt) in receipts.iter().take(100).enumerate() {
            let trace_id = linked_trace(receipt)
                .or_else(|| receipt.get("details").and_then(linked_trace))
                .map(str::to_owned);
            let request_id = records::recovery_request_id(receipt)
                .or_else(|| {
                    receipt
                        .get("details")
                        .and_then(records::recovery_request_id)
                })
                .map(str::to_owned);
            let mut open_trace = false;
            let mut open_request = false;
            ui.push_id(("task_receipt", index), |ui| {
                theme::card(ui).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.strong(task_text(&receipt["criterion"], 4_000).unwrap_or_else(|| {
                        translations::text(self.locale, "Criterion unavailable").into()
                    }));
                    let outcome = receipt_outcome(self.locale, receipt);
                    let color = if receipt["passed"] == false {
                        ui.visuals().error_fg_color
                    } else {
                        theme::status_color(ui, receipt["passed"].as_bool())
                    };
                    theme::badge(ui, outcome, color);
                    if let Some(kind) = task_text(&receipt["evidence_type"], 100) {
                        ui.small(format!(
                            "{}: {}",
                            translations::text(self.locale, "Evidence"),
                            evidence_type_label(self.locale, &kind)
                        ))
                        .on_hover_text(evidence_type_tooltip(self.locale, &kind));
                    }
                    ui.horizontal_wrapped(|ui| {
                        if trace_id.is_some()
                            && ui
                                .add_enabled(
                                    self.can_navigate(),
                                    egui::Button::new(translations::text(
                                        self.locale,
                                        "Open verification trace",
                                    )),
                                )
                                .clicked()
                        {
                            open_trace = true;
                        }
                        if request_id.is_some()
                            && ui
                                .add_enabled(
                                    self.can_navigate(),
                                    egui::Button::new(translations::text(
                                        self.locale,
                                        "Find verification request",
                                    )),
                                )
                                .clicked()
                        {
                            open_request = true;
                        }
                        if trace_id.is_none() && request_id.is_none() {
                            ui.small(translations::text(
                                self.locale,
                                "No trace or request link is recorded for this receipt.",
                            ));
                        }
                    });
                })
            });
            ui.add_space(6.0);
            if open_trace {
                if let Some(trace_id) = trace_id {
                    self.open_linked_trace(ctx, trace_id);
                    return;
                }
            }
            if open_request {
                if let Some(request_id) = request_id {
                    self.open_request_trace_search(ctx, request_id);
                    return;
                }
            }
        }
        if receipts.len() > 100 {
            ui.small(format!(
                "{} 100 {} {} {}",
                translations::text(self.locale, "Showing"),
                translations::text(self.locale, "of"),
                receipts.len(),
                translations::text(
                    self.locale,
                    "receipts. Technical data contains the full response."
                ),
            ));
        }
    }

    fn task_composer_id(&self) -> egui::Id {
        egui::Id::unique(("task_contract_composer", self.scope_id, &self.entity))
    }

    pub(crate) fn task_inventory_request(&self) -> Value {
        let mut args = json!({
            "root":self.repo, "offset":self.task_offset, "limit":self.task_limit,
            "status":self.task_status, "query":self.task_query, "include_counts":false
        });
        if self.current() == "Run history" {
            args["history"] = Value::Bool(true);
        }
        request("task_page", args)
    }

    pub(crate) fn task_inventory_loading(&self) -> bool {
        let payload = self.task_inventory_request();
        let (key, mutating) = request_operation_key(&payload);
        self.inventory_prefetch_pending()
            || self.operation_conflicts_in_scope(&key, mutating, &self.repo)
    }

    /// Returns the original record so the caller keeps its exact scoped
    /// selection and request contract. Filtering and page counts stay with
    /// the inventory that supplied these rows.
    pub(crate) fn task_inventory_cards(
        ui: &mut egui::Ui,
        locale: crate::settings::Locale,
        records: &[&Value],
        can_select: bool,
    ) -> Option<Value> {
        let columns = if ui.available_width() >= 900.0 { 2 } else { 1 };
        let mut selected = None;
        for (row, group) in records.chunks(columns).enumerate() {
            ui.columns(columns, |columns| {
                for (column, task) in group.iter().enumerate() {
                    let response = columns[column]
                        .push_id(
                            (
                                "task_inventory",
                                records::selection_id("Tasks", task),
                                row,
                                column,
                            ),
                            |ui| task_inventory_card(ui, locale, task, can_select),
                        )
                        .inner;
                    if response.clicked() {
                        selected = Some((*task).clone());
                    }
                }
            });
            ui.add_space(2.0);
        }
        selected
    }

    fn task_primary_actions(&mut self, ui: &mut egui::Ui) {
        let dirty = self.task_form_dirty();
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled_ui(
                    self.can_edit_context() && (!dirty || self.entity.is_empty()),
                    |ui| theme::primary_button(ui, translations::text(self.locale, "New task")),
                )
                .inner
                .on_disabled_hover_text(translations::text(
                    self.locale,
                    "Resume your current task draft to save or discard its edits first.",
                ))
                .clicked()
                && self.select_task_target("")
            {
                ui.data_mut(|data| data.insert_temp(self.task_composer_id(), true));
                self.shell.expanded_actions = true;
                self.shell.open_plan_editor = true;
            }
            if (dirty || !self.task_contract_revision.is_empty())
                && theme::quiet_button(
                    ui,
                    if dirty {
                        translations::text(self.locale, "Resume task draft")
                    } else {
                        translations::text(self.locale, "Edit selected task contract")
                    },
                )
                .clicked()
            {
                ui.data_mut(|data| data.insert_temp(self.task_composer_id(), true));
                self.shell.expanded_actions = true;
                self.shell.open_plan_editor = true;
            }
        });
    }

    fn render_task_editor_outcome(
        &mut self,
        ui: &mut egui::Ui,
        lists: &mut Option<TaskContractLists>,
    ) {
        task_editor_step(
            ui,
            "01",
            translations::text(self.locale, "Define the outcome"),
            translations::text(
                self.locale,
                "What should be true when this task is finished?",
            ),
        );
        let label = ui.label(translations::text(self.locale, "Goal"));
        ui.add(
            egui::TextEdit::multiline(&mut self.goal)
                .desired_rows(3)
                .hint_text(translations::text(
                    self.locale,
                    "Describe the result you want to achieve",
                ))
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
        ui.add_space(8.0);
        let label = ui.label(translations::text(self.locale, "Description"));
        ui.add(
            egui::TextEdit::multiline(&mut self.description)
                .desired_rows(3)
                .hint_text(translations::text(
                    self.locale,
                    "Optional context, background or useful references",
                ))
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
        ui.add_space(22.0);
        ui.separator();
        ui.add_space(14.0);
        task_editor_step(
            ui,
            "02",
            translations::text(self.locale, "Set the acceptance criteria"),
            translations::text(
                self.locale,
                "Describe the checks that will prove the outcome is complete.",
            ),
        );
        if let Some(lists) = lists.as_mut() {
            render_contract_entries(
                ui,
                self.locale,
                translations::text(self.locale, "Acceptance criteria"),
                translations::text(self.locale, "Criterion"),
                &mut lists.criteria,
            );
            self.criteria = lists.criteria.join("\n");
        } else {
            let label = ui.label(translations::text(
                self.locale,
                "Acceptance criteria (one per line)",
            ));
            ui.add(
                egui::TextEdit::multiline(&mut self.criteria)
                    .desired_rows(5)
                    .hint_text(translations::text(
                        self.locale,
                        "Each line should be one observable, verifiable result",
                    ))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
        }
        if self.task_contract_revision.is_empty() {
            ui.small(translations::text(self.locale, "For a new task, prefix each criterion with source_review:, test:, or benchmark:. An explicit execution graph in the SLO profile keeps its own evidence types."));
        }
        ui.add_space(8.0);
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(
                    self.locale,
                    "The Hub checks current evidence before a task can be completed.",
                ))
                .size(12.0)
                .color(theme::muted(ui)),
            )
            .wrap(),
        );
    }

    fn render_task_editor_context(
        &mut self,
        ui: &mut egui::Ui,
        lists: &mut Option<TaskContractLists>,
    ) {
        task_editor_step(
            ui,
            "03",
            translations::text(self.locale, "Add boundaries & context"),
            translations::text(self.locale, "Optional settings to guide execution."),
        );
        ui.horizontal_wrapped(|ui| {
            egui::ComboBox::from_label(translations::text(self.locale, "Contract scope"))
                .selected_text(translations::scope_label(self.locale, &self.task_scope))
                .show_ui(ui, |ui| {
                    for scope in [
                        "task",
                        "session",
                        "repository",
                        "branch",
                        "worktree",
                        "clone",
                        "global",
                    ] {
                        ui.selectable_value(
                            &mut self.task_scope,
                            scope.into(),
                            translations::scope_label(self.locale, scope),
                        );
                    }
                });
            egui::ComboBox::from_label(translations::text(self.locale, "Risk profile"))
                .selected_text(translations::risk_profile_label(
                    self.locale,
                    &self.task_risk,
                ))
                .show_ui(ui, |ui| {
                    for risk in ["low", "normal", "high", "critical"] {
                        ui.selectable_value(
                            &mut self.task_risk,
                            risk.into(),
                            translations::risk_profile_label(self.locale, risk),
                        );
                    }
                });
        });
        ui.add_space(8.0);
        if let Some(lists) = lists.as_mut() {
            render_contract_entries(
                ui,
                self.locale,
                translations::text(self.locale, "Non-goals"),
                translations::text(self.locale, "Non-goal"),
                &mut lists.non_goals,
            );
            ui.add_space(8.0);
            render_contract_entries(
                ui,
                self.locale,
                translations::text(self.locale, "Constraints"),
                translations::text(self.locale, "Constraint"),
                &mut lists.constraints,
            );
            self.task_non_goals = lists.non_goals.join("\n");
            self.task_constraints = lists.constraints.join("\n");
        } else {
            let label = ui.label(translations::text(self.locale, "Non-goals (one per line)"));
            ui.add(
                egui::TextEdit::multiline(&mut self.task_non_goals)
                    .desired_rows(2)
                    .hint_text(translations::text(
                        self.locale,
                        "What is outside this task?",
                    ))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
            ui.add_space(8.0);
            let label = ui.label(translations::text(
                self.locale,
                "Constraints (one per line)",
            ));
            ui.add(
                egui::TextEdit::multiline(&mut self.task_constraints)
                    .desired_rows(2)
                    .hint_text(translations::text(
                        self.locale,
                        "Limits or conditions to respect",
                    ))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
        }
        ui.add_space(12.0);
        ui.separator();
        ui.add_space(8.0);
        let label = ui.label(translations::text(
            self.locale,
            "Session ID (optional; required for plan binding)",
        ));
        ui.add(egui::TextEdit::singleline(&mut self.task_session).desired_width(f32::INFINITY))
            .labelled_by(label.id);
        ui.add_space(8.0);
        let label = ui.label(translations::text(
            self.locale,
            "SLO profile (optional JSON object)",
        ));
        ui.add(
            egui::TextEdit::multiline(&mut self.task_slo)
                .desired_rows(2)
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
    }

    fn render_task_editor(&mut self, ui: &mut egui::Ui) {
        let task_dirty = self.task_form_dirty();
        let observed_task = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == "Inspect task contract")
            .filter(|value| value["success"] == true)
            .and_then(|value| value.get("task"))
            .filter(|task| task["task_id"].as_str() == Some(self.entity.as_str()))
            .filter(|task| {
                task.pointer("/checkpoint/state_data/contract_revision")
                    .map(Value::as_u64)
                    .unwrap_or(Some(1))
                    == self.task_contract_revision.parse::<u64>().ok()
            });
        let mut lists = self
            .task_contract_lists
            .take()
            .or_else(|| observed_task.and_then(TaskContractLists::from_task));
        let revising_contract =
            !self.entity.is_empty() && !self.task_contract_revision.is_empty() && lists.is_some();
        ui.horizontal_wrapped(|ui| {
            if theme::quiet_button(ui, translations::text(self.locale, "Close editor"))
                .on_hover_text(translations::text(
                    self.locale,
                    "Keep your draft and return to tasks. Use Resume task draft to continue.",
                ))
                .clicked()
            {
                ui.data_mut(|data| data.insert_temp(self.task_composer_id(), false));
                self.shell.expanded_actions = false;
                self.shell.open_plan_editor = false;
            }
            if task_dirty {
                theme::badge(
                    ui,
                    translations::text(self.locale, "Unsaved draft"),
                    ui.visuals().warn_fg_color,
                );
            }
        });
        ui.add_space(4.0);
        ui.label(theme::title(
            if revising_contract {
                translations::text(self.locale, "Edit task contract")
            } else {
                translations::text(self.locale, "New task")
            },
            25.0,
        ));
        ui.add(egui::Label::new(egui::RichText::new(if revising_contract {
            translations::text(self.locale, "Review the loaded contract. Saving creates a new revision and rechecks its evidence.")
        } else {
            translations::text(self.locale, "Start with the outcome. Add measurable checks, then any useful context.")
        }).color(theme::muted(ui))).wrap());
        if self.shell.open_plan_editor {
            ui.scroll_to_cursor(Some(egui::Align::Min));
        }
        ui.add_space(22.0);
        let width = ui.available_width();
        if width >= 780.0 {
            let main_width = (width - 28.0) * 0.6;
            let context_width = width - main_width - 28.0;
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 28.0;
                ui.allocate_ui_with_layout(
                    egui::vec2(main_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(main_width);
                        self.render_task_editor_outcome(ui, &mut lists);
                    },
                );
                ui.allocate_ui_with_layout(
                    egui::vec2(context_width, 0.0),
                    egui::Layout::top_down(egui::Align::Min),
                    |ui| {
                        ui.set_width(context_width);
                        self.render_task_editor_context(ui, &mut lists);
                    },
                );
            });
        } else {
            self.render_task_editor_outcome(ui, &mut lists);
            ui.add_space(22.0);
            ui.separator();
            ui.add_space(14.0);
            self.render_task_editor_context(ui, &mut lists);
        }
        ui.add_space(22.0);
        ui.separator();
        ui.add_space(12.0);
        if revising_contract {
            let label = ui.label(translations::text(
                self.locale,
                "Reason for revising this contract",
            ));
            ui.add(
                egui::TextEdit::singleline(&mut self.reason)
                    .hint_text(translations::text(
                        self.locale,
                        "Explain what changed and why",
                    ))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
            ui.add_space(8.0);
        }
        if let Some(error) = &self.task_form_error {
            ui.colored_label(ui.visuals().error_fg_color, error);
        }
        let mut create = false;
        let mut revise = false;
        let mut discard_draft = false;
        ui.horizontal_wrapped(|ui| {
            if revising_contract {
                revise = ui
                    .add_enabled_ui(
                        !self.repo.trim().is_empty()
                            && !self.entity.trim().is_empty()
                            && !self.reason.trim().is_empty()
                            && !self.task_contract_revision.trim().is_empty(),
                        |ui| {
                            theme::primary_button(
                                ui,
                                translations::text(self.locale, "Revise selected task contract"),
                            )
                        },
                    )
                    .inner
                    .on_disabled_hover_text(translations::text(
                        self.locale,
                        "Add a reason for this revision before saving.",
                    ))
                    .clicked();
                create = ui
                    .add_enabled_ui(
                        !self.repo.trim().is_empty() && !self.goal.trim().is_empty(),
                        |ui| {
                            theme::quiet_button(
                                ui,
                                translations::text(
                                    self.locale,
                                    "Create separate task from these fields",
                                ),
                            )
                        },
                    )
                    .inner
                    .clicked();
            } else {
                create = ui
                    .add_enabled_ui(
                        !self.repo.trim().is_empty() && !self.goal.trim().is_empty(),
                        |ui| {
                            theme::primary_button(
                                ui,
                                translations::text(self.locale, "Create task"),
                            )
                        },
                    )
                    .inner
                    .on_disabled_hover_text(translations::text(
                        self.locale,
                        "Select a project and enter a goal to create the task.",
                    ))
                    .clicked();
            }
            if task_dirty
                && theme::quiet_button(ui, translations::text(self.locale, "Discard task draft"))
                    .clicked()
            {
                discard_draft = true;
            }
        });
        if create {
            match task_create_payload(TaskCreateInput {
                root: &self.repo,
                goal: &self.goal,
                criteria: &self.criteria,
                scope: &self.task_scope,
                risk_profile: &self.task_risk,
                description: &self.description,
                non_goals: &self.task_non_goals,
                constraints: &self.task_constraints,
                session_id: &self.task_session,
                slo_json: &self.task_slo,
            })
            .and_then(|mut payload| {
                if let Some(lists) = lists.as_ref() {
                    apply_task_contract_lists(&mut payload, &lists.values())?;
                }
                prepare_verified_task_creation(&mut payload)?;
                Ok(payload)
            }) {
                Ok(payload) => {
                    self.task_form_error = None;
                    self.confirm(translations::text(self.locale, "Create task"), payload);
                }
                Err(error) => self.task_form_error = Some(error),
            }
        }
        if revise {
            let lists = lists
                .as_ref()
                .expect("Revision requires the exact observed task draft");
            match task_revision_from_observed(
                TaskCreateInput {
                    root: &self.repo,
                    goal: &self.goal,
                    criteria: &self.criteria,
                    scope: &self.task_scope,
                    risk_profile: &self.task_risk,
                    description: &self.description,
                    non_goals: &self.task_non_goals,
                    constraints: &self.task_constraints,
                    session_id: &self.task_session,
                    slo_json: &self.task_slo,
                },
                &self.entity,
                &self.reason,
                &self.task_contract_revision,
                &lists.observed_task,
                &lists.values(),
            ) {
                Ok(payload) => {
                    self.task_form_error = None;
                    self.confirm(
                        translations::text(self.locale, "Revise selected task contract"),
                        payload,
                    );
                }
                Err(error) => self.task_form_error = Some(error),
            }
        }
        self.task_contract_lists = lists;
        if discard_draft {
            self.discard_task_form();
        }
    }

    pub(super) fn tasks(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Vision review" {
            ui.small(translations::text(self.locale, "To review a browser page, open the Browser Bridge extension popup. Review its capture notice and any extra confirmation, then click Capture page. Return here and click Refresh saved captures, or choose a local image below."));
            ui.heading(translations::text(
                self.locale,
                "Saved Browser Bridge captures",
            ));
            if ui
                .button(translations::text(self.locale, "Refresh saved captures"))
                .clicked()
            {
                self.vision_page_cursor = None;
                self.vision_cursor_back.clear();
                self.clear_response();
                self.snapshot_view = "Vision captures".into();
                self.submit(
                    ctx,
                    "Vision captures".into(),
                    vision_artifact_list_request(None),
                );
            }
            let page = self
                .snapshot
                .as_ref()
                .filter(|value| self.snapshot_view == "Vision captures" && value["success"] == true)
                .cloned();
            if let Some(page) = page {
                let artifacts = page["artifacts"].as_array().cloned().unwrap_or_default();
                if artifacts.is_empty() {
                    ui.label(translations::text(
                        self.locale,
                        "No saved captures on this page.",
                    ));
                }
                for artifact in artifacts {
                    let id = review_bundle_id(&artifact).map(str::to_owned);
                    let ready = review_bundle_ready(&artifact);
                    let title = artifact["title"]
                        .as_str()
                        .filter(|title| !title.trim().is_empty())
                        .unwrap_or(translations::text(self.locale, "Untitled capture"));
                    ui.horizontal_wrapped(|ui| {
                        let label = format!(
                            "{title} · {}",
                            id.as_deref().unwrap_or("invalid artifact ID")
                        );
                        let selected = id.as_deref().is_some_and(|id| {
                            self.vision_selected_bundle
                                .as_ref()
                                .and_then(review_bundle_id)
                                == Some(id)
                        });
                        if ui
                            .add_enabled_ui(ready, |ui| ui.selectable_label(selected, label))
                            .inner
                            .clicked()
                        {
                            self.vision_selected_bundle = Some(artifact.clone());
                        }
                        ui.label(if ready {
                            translations::text(self.locale, "Ready")
                        } else {
                            translations::text(self.locale, "Not ready")
                        });
                        ui.label(format!(
                            "{}: {}",
                            translations::text(self.locale, "Captured"),
                            artifact["captured_at"]
                        ));
                        ui.label(format!(
                            "{}: {}",
                            translations::text(self.locale, "Completeness"),
                            artifact["review_completeness"]
                        ));
                        ui.label(format!(
                            "{}: {}",
                            translations::text(self.locale, "Privacy"),
                            artifact["privacy_mode"]
                        ));
                        ui.label(format!(
                            "{} {} · {}",
                            artifact["size_bytes"],
                            translations::text(self.locale, "bytes"),
                            artifact["mime_type"]
                        ));
                    });
                }
                ui.horizontal(|ui| {
                    if ui
                        .add_enabled(
                            !self.vision_cursor_back.is_empty(),
                            egui::Button::new(translations::text(self.locale, "Previous page")),
                        )
                        .clicked()
                    {
                        self.vision_page_cursor = self.vision_cursor_back.pop().flatten();
                        self.clear_response();
                        self.snapshot_view = "Vision captures".into();
                        self.submit(
                            ctx,
                            "Vision captures".into(),
                            vision_artifact_list_request(self.vision_page_cursor.clone()),
                        );
                    }
                    if let Some(cursor) = page
                        .get("next_cursor")
                        .filter(|cursor| !cursor.is_null())
                        .cloned()
                    {
                        if ui
                            .button(translations::text(self.locale, "Next page"))
                            .clicked()
                        {
                            self.vision_cursor_back
                                .push(self.vision_page_cursor.clone());
                            self.vision_page_cursor = Some(cursor);
                            self.clear_response();
                            self.snapshot_view = "Vision captures".into();
                            self.submit(
                                ctx,
                                "Vision captures".into(),
                                vision_artifact_list_request(self.vision_page_cursor.clone()),
                            );
                        }
                    }
                });
            }
            if let Some(bundle) = self
                .vision_selected_bundle
                .as_ref()
                .filter(|bundle| review_bundle_ready(bundle))
            {
                let id = review_bundle_id(bundle).expect("ready review bundle has a valid ID");
                let title = bundle["title"]
                    .as_str()
                    .filter(|title| !title.trim().is_empty())
                    .unwrap_or(translations::text(self.locale, "Untitled capture"));
                ui.label(format!(
                    "{}: {title} ({id})",
                    translations::text(self.locale, "Selected saved capture")
                ));
            } else {
                ui.label(translations::text(
                    self.locale,
                    "Select a server-listed capture marked Ready.",
                ));
            }
            let label = ui.label(translations::text(self.locale, "Review prompt"));
            ui.text_edit_multiline(&mut self.prompt)
                .labelled_by(label.id);
            let selected_bundle = self
                .vision_selected_bundle
                .clone()
                .filter(review_bundle_ready);
            if ui
                .add_enabled(
                    selected_bundle.is_some() && !self.prompt.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Review saved capture")),
                )
                .clicked()
            {
                if let Some(bundle) = selected_bundle {
                    let id = review_bundle_id(&bundle).expect("ready review bundle has a valid ID");
                    let title = bundle["title"]
                        .as_str()
                        .filter(|title| !title.trim().is_empty())
                        .unwrap_or(translations::text(self.locale, "Untitled capture"));
                    self.confirm(
                        &format!("{} {title} ({id}) {}:\n{}", translations::text(self.locale, "Send saved capture"), translations::text(self.locale, "with prompt"), self.prompt),
                        request("vision_bundle_review", json!({
                            "artifact_id": id, "kind": "frontend-review-bundle", "review_ready": true,
                            "prompt": self.prompt, "confirmed": true,
                        })),
                    );
                }
            }
            ui.separator();
            egui::CollapsingHeader::new(translations::text(self.locale, "Use a local PNG/JPEG/WebP")).show(ui, |ui| {
                ui.small(translations::text(self.locale, "Local image upload sends the inspected image bytes to the configured vision route."));
                ui.horizontal(|ui| {
                    let label = ui.label(translations::text(self.locale, "Image file (PNG, JPEG or WebP, maximum 8 MiB)"));
                    ui.text_edit_singleline(&mut self.vision_path).labelled_by(label.id);
                    if ui.button(translations::text(self.locale, "Browse…")).clicked() {
                        if let Some(path) = rfd::FileDialog::new().add_filter("Images", &["png", "jpg", "jpeg", "webp"]).pick_file() {
                            self.vision_path = path.to_string_lossy().into_owned();
                            self.clear_response();
                        }
                    }
                });
                if ui.add_enabled(!self.vision_path.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Inspect local image"))).clicked() {
                    self.clear_response();
                    self.submit(ctx, "Image inspection".into(), request("vision_inspect", json!({"file": self.vision_path})));
                }
                let digest = self.snapshot.as_ref().filter(|value| self.snapshot_view == "Image inspection"
                    && value["success"] == true && value["file"].as_str() == Some(self.vision_path.trim()))
                    .and_then(|value| value["image_sha256"].as_str())
                    .filter(|digest| digest.len() == 64 && digest.bytes().all(|byte| byte.is_ascii_hexdigit()))
                    .map(str::to_owned);
                if let Some(digest) = digest {
                    ui.small(format!("{}: {digest}", translations::text(self.locale, "Inspected SHA-256")));
                    if ui.add_enabled(!self.prompt.trim().is_empty(), egui::Button::new(translations::text(self.locale, "Review local image"))).clicked() {
                        self.confirm(translations::text(self.locale, "Send inspected local image with prompt"), request("vision_review", json!({
                            "file": self.vision_path, "image_sha256": digest, "prompt": self.prompt, "confirmed": true,
                        })));
                    }
                } else {
                    ui.small(translations::text(self.locale, "Inspect local image before authorizing upload."));
                }
            });
            if self.snapshot_view == "Vision review" {
                if let Some(result) = self.snapshot.as_ref() {
                    ui.separator();
                    ui.heading(translations::text(self.locale, "Vision review outcome"));
                    for field in [
                        "success",
                        "request_id",
                        "model",
                        "review",
                        "result",
                        "output",
                        "text",
                        "answer",
                    ] {
                        if let Some(value) = result.get(field).filter(|value| !value.is_null()) {
                            ui.label(format!("{field}: {value}"));
                        }
                    }
                }
            }
            let request_id = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Vision review")
                .and_then(vision_request_id)
                .map(str::to_owned);
            if let Some(request_id) = request_id {
                if ui
                    .add_enabled(
                        self.can_edit_context(),
                        egui::Button::new(translations::text(
                            self.locale,
                            "Open related request trace",
                        )),
                    )
                    .clicked()
                {
                    self.open_request_trace_search(ctx, request_id);
                }
            }
            return;
        }
        if self.current() == "Memory" {
            let previous_scope = self.memory_scope.clone();
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "Memory scope"))
                    .selected_text(translations::scope_label(self.locale, &self.memory_scope))
                    .show_ui(ui, |ui| {
                        for scope in [
                            "global",
                            "repository",
                            "clone",
                            "worktree",
                            "branch",
                            "task",
                            "session",
                        ] {
                            ui.selectable_value(
                                &mut self.memory_scope,
                                scope.into(),
                                translations::scope_label(self.locale, scope),
                            );
                        }
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Memory kind"))
                    .selected_text(translations::memory_kind_label(
                        self.locale,
                        &self.memory_kind,
                    ))
                    .show_ui(ui, |ui| {
                        for kind in [
                            "fact",
                            "decision",
                            "convention",
                            "gotcha",
                            "hypothesis",
                            "assumption",
                            "playbook",
                            "capability_observation",
                            "environment_capsule",
                            "finding",
                            "reusable_candidate",
                            "contract_mapping",
                            "rejected_approach",
                            "unknown",
                            "validation",
                        ] {
                            ui.selectable_value(
                                &mut self.memory_kind,
                                kind.into(),
                                translations::memory_kind_label(self.locale, kind),
                            );
                        }
                    });
            });
            if previous_scope != self.memory_scope {
                advance_view_epoch(&mut self.view_id);
                self.memory_scope_id.clear();
                self.memory_record_id.clear();
                self.memory_key.clear();
                self.memory_value.clear();
                self.reason.clear();
                self.clear_response();
            }
            if matches!(
                self.memory_scope.as_str(),
                "task" | "session" | "clone" | "worktree" | "branch"
            ) {
                let label = ui.label(format!(
                    "{} {}",
                    translations::text(self.locale, "Exact"),
                    self.memory_scope
                ));
                if ui
                    .text_edit_singleline(&mut self.memory_scope_id)
                    .labelled_by(label.id)
                    .changed()
                {
                    advance_view_epoch(&mut self.view_id);
                    self.memory_record_id.clear();
                    self.memory_key.clear();
                    self.memory_value.clear();
                    self.reason.clear();
                    self.clear_response();
                }
            }
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Server search"));
                let query_changed = ui
                    .text_edit_singleline(&mut self.memory_query)
                    .labelled_by(label.id)
                    .changed();
                let label = ui.label(translations::text(self.locale, "Exact key"));
                let key_changed = ui
                    .text_edit_singleline(&mut self.memory_search_key)
                    .labelled_by(label.id)
                    .changed();
                let previous_status = self.memory_status.clone();
                let previous_limit = self.memory_limit;
                egui::ComboBox::from_label(translations::text(self.locale, "Memory status"))
                    .selected_text(memory_status_label(self.locale, &self.memory_status))
                    .show_ui(ui, |ui| {
                        for status in [
                            "",
                            "candidate",
                            "active",
                            "confirmed",
                            "quarantined",
                            "superseded",
                            "rejected",
                            "stale",
                        ] {
                            ui.selectable_value(
                                &mut self.memory_status,
                                status.into(),
                                memory_status_label(self.locale, status),
                            );
                        }
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Memory limit"))
                    .selected_text(format!("Up to {}", self.memory_limit))
                    .show_ui(ui, |ui| {
                        for limit in [25, 50, 100] {
                            ui.selectable_value(
                                &mut self.memory_limit,
                                limit,
                                format!("Up to {limit}"),
                            );
                        }
                    });
                if query_changed
                    || key_changed
                    || previous_status != self.memory_status
                    || previous_limit != self.memory_limit
                {
                    advance_view_epoch(&mut self.view_id);
                    self.memory_record_id.clear();
                    self.reason.clear();
                    self.clear_response();
                }
                if ui
                    .button(translations::text(self.locale, "Search memory"))
                    .clicked()
                {
                    self.memory_record_id.clear();
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
            let label = ui.label(translations::text(self.locale, "New memory key"));
            ui.text_edit_singleline(&mut self.memory_key)
                .labelled_by(label.id);
            let label = ui.label(translations::text(
                self.locale,
                "New memory value (text or JSON)",
            ));
            ui.text_edit_multiline(&mut self.memory_value)
                .labelled_by(label.id);
            if self.memory_scope == "repository" {
                ui.small(translations::text(
                    self.locale,
                    "Repository facts use the versioned Knowledge preview and save workflow.",
                ));
                if ui
                    .button(translations::text(self.locale, "Open repository Knowledge"))
                    .clicked()
                {
                    let (page, view) =
                        view_destination("Knowledge").expect("Knowledge view exists");
                    if self.navigate(page, view) {
                        self.refresh(ctx);
                    }
                }
            }
            if ui
                .add_enabled(
                    memory_record_enabled(&self.memory_scope, &self.repo),
                    egui::Button::new(translations::text(self.locale, "Record memory")),
                )
                .clicked()
            {
                self.confirm(
                    translations::text(self.locale, "Record memory"),
                    request("memory_record", self.memory_args("memory_record")),
                );
            }
            let label = ui.label(translations::text(
                self.locale,
                "Exact record ID (select a row or enter the ID)",
            ));
            if ui
                .text_edit_singleline(&mut self.memory_record_id)
                .labelled_by(label.id)
                .changed()
            {
                self.reason.clear();
                self.clear_response();
            }
            let selected = !self.memory_record_id.trim().is_empty();
            if ui
                .add_enabled(
                    selected,
                    egui::Button::new(translations::text(self.locale, "Load exact memory record")),
                )
                .clicked()
            {
                self.submit(
                    ctx,
                    "Memory detail".into(),
                    request("memory_get", self.memory_args("memory_get")),
                );
            }
            let label = ui.label(translations::text(self.locale, "Quarantine reason"));
            ui.text_edit_multiline(&mut self.reason)
                .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                let mutable = selected && self.memory_scope != "worktree";
                if ui
                    .add_enabled(
                        mutable && !self.reason.trim().is_empty(),
                        egui::Button::new(translations::text(self.locale, "Quarantine record")),
                    )
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Quarantine exact scoped memory record"),
                        request("memory_quarantine", self.memory_args("memory_quarantine")),
                    );
                }
                if ui
                    .add_enabled(
                        mutable,
                        egui::Button::new(translations::text(self.locale, "Delete memory record")),
                    )
                    .clicked()
                {
                    self.confirm(
                        translations::text(self.locale, "Delete exact scoped memory record"),
                        request("memory_delete", self.memory_args("memory_delete")),
                    );
                }
            });
            ui.small(translations::text(self.locale, "Results are bounded, not an exhaustive inventory. Global scope is shared; select it explicitly. Compaction and global promotion are not authorized by this HTTP endpoint."));
            if self.memory_scope == "worktree" {
                ui.small(translations::text(self.locale, "Worktree mutations require an independently verified scope and are not supported here."));
            }
            return;
        }
        if self.current() == "Incidents" {
            ui.horizontal_wrapped(|ui| {
                let previous = self.incident_status.clone();
                let previous_limit = self.incident_limit;
                egui::ComboBox::from_label(translations::text(self.locale, "Incident status"))
                    .selected_text(incident_status_label(self.locale, &self.incident_status))
                    .show_ui(ui, |ui| {
                        for status in ["", "unresolved", "resolved", "ignored"] {
                            ui.selectable_value(
                                &mut self.incident_status,
                                status.into(),
                                incident_status_label(self.locale, status),
                            );
                        }
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Incident limit"))
                    .selected_text(format!("Up to {}", self.incident_limit))
                    .show_ui(ui, |ui| {
                        for limit in [25, 50, 100] {
                            ui.selectable_value(
                                &mut self.incident_limit,
                                limit,
                                format!("Up to {limit}"),
                            );
                        }
                    });
                if previous != self.incident_status || previous_limit != self.incident_limit {
                    self.clear_response();
                }
                if ui
                    .button(translations::text(self.locale, "List incidents"))
                    .clicked()
                {
                    self.refresh(ctx);
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(
                    self.locale,
                    "Search prior failures and lessons",
                ));
                ui.text_edit_singleline(&mut self.incident_query)
                    .labelled_by(label.id);
                if ui
                    .add_enabled(
                        !self.incident_query.trim().is_empty(),
                        egui::Button::new(translations::text(
                            self.locale,
                            "Search negative knowledge",
                        )),
                    )
                    .clicked()
                {
                    self.submit(
                        ctx,
                        "Incidents".into(),
                        request(
                            "incident_find",
                            json!({"root": self.repo,
                        "query": self.incident_query, "limit": self.incident_limit}),
                        ),
                    );
                }
            });
            ui.collapsing(
                translations::text(self.locale, "Record repository incident"),
                |ui| {
                    let mut changed = false;
                    egui::ComboBox::from_label(translations::text(self.locale, "Operation"))
                        .selected_text(translations::incident_operation_label(
                            self.locale,
                            &self.incident_operation_class,
                        ))
                        .show_ui(ui, |ui| {
                            for operation in ["agent", "command", "tool", "mcp", "verification"] {
                                changed |= ui
                                    .selectable_value(
                                        &mut self.incident_operation_class,
                                        operation.into(),
                                        translations::incident_operation_label(
                                            self.locale,
                                            operation,
                                        ),
                                    )
                                    .changed();
                            }
                        });
                    let label = ui.label(translations::text(self.locale, "Error class"));
                    changed |= ui
                        .text_edit_singleline(&mut self.incident_error_class)
                        .labelled_by(label.id)
                        .changed();
                    let label = ui.label(translations::text(
                        self.locale,
                        "Redacted failure description (do not include secrets or raw dumps)",
                    ));
                    changed |= ui
                        .text_edit_multiline(&mut self.incident_message)
                        .labelled_by(label.id)
                        .changed();
                    let label = ui.label(translations::text(self.locale, "Root cause"));
                    changed |= ui
                        .text_edit_multiline(&mut self.incident_root_cause)
                        .labelled_by(label.id)
                        .changed();
                    let label = ui.label(translations::text(self.locale, "Verified fix"));
                    changed |= ui
                        .text_edit_multiline(&mut self.incident_verified_fix)
                        .labelled_by(label.id)
                        .changed();
                    changed |= ui
                        .checkbox(&mut self.incident_resolved, "Resolved")
                        .changed();
                    ui.horizontal(|ui| {
                        ui.label(translations::text(self.locale, "Confidence"));
                        changed |= ui
                            .add(
                                egui::DragValue::new(&mut self.incident_confidence)
                                    .range(0.0..=1.0)
                                    .speed(0.01),
                            )
                            .changed();
                    });
                    if changed {
                        self.clear_response();
                    }
                    let ready = !self.repo.trim().is_empty()
                        && !self.incident_error_class.trim().is_empty()
                        && !self.incident_message.trim().is_empty()
                        && (!self.incident_resolved
                            || !self.incident_verified_fix.trim().is_empty());
                    if ui
                        .add_enabled(
                            ready,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Preview incident record",
                            )),
                        )
                        .clicked()
                    {
                        self.submit(
                            ctx,
                            "Incident preview".into(),
                            request(
                                "incident_record_preview",
                                json!({"root": self.repo, "incident": incident_record_args(
                            &self.incident_operation_class, &self.incident_error_class,
                            &self.incident_message, &self.incident_root_cause,
                            &self.incident_verified_fix, self.incident_resolved,
                            self.incident_confidence)}),
                            ),
                        );
                    }
                    let preview = self
                        .snapshot
                        .as_ref()
                        .filter(|_| self.snapshot_view == "Incident preview");
                    let preview_digest = preview
                        .and_then(|value| value["preview_digest"].as_str())
                        .filter(|digest| {
                            digest.len() == 64 && digest.bytes().all(|b| b.is_ascii_hexdigit())
                        })
                        .map(str::to_owned);
                    let expected_revision = preview
                        .and_then(|value| value["expected_revision"].as_str())
                        .filter(|revision| {
                            revision.is_empty()
                                || revision.len() == 64
                                    && revision.bytes().all(|b| b.is_ascii_hexdigit())
                        })
                        .map(str::to_owned);
                    if let Some(id) = preview.and_then(|value| value["after"]["id"].as_str()) {
                        ui.small(format!(
                            "{}: {id}",
                            translations::text(self.locale, "Reviewed incident ID")
                        ));
                    }
                    let writable = preview.is_some_and(|value| value["writable_mode"] == true);
                    if ui
                        .add_enabled(
                            writable && preview_digest.is_some() && expected_revision.is_some(),
                            egui::Button::new(translations::text(
                                self.locale,
                                "Save reviewed incident",
                            )),
                        )
                        .clicked()
                    {
                        if let (Some(digest), Some(revision)) = (preview_digest, expected_revision)
                        {
                            let operation_id = format!("incident_{}", &digest[..32]);
                            self.confirm(
                                translations::text(self.locale, "Save reviewed incident"),
                                request(
                                    "incident_record_save",
                                    json!({"root": self.repo, "incident": incident_record_args(
                                &self.incident_operation_class, &self.incident_error_class,
                                &self.incident_message, &self.incident_root_cause,
                                &self.incident_verified_fix, self.incident_resolved,
                                self.incident_confidence), "expected_revision": revision,
                                "preview_digest": digest, "operation_id": operation_id,
                                "confirmed": true}),
                                ),
                            );
                        }
                    }
                },
            );
            ui.small(translations::text(self.locale, "Search uses a separate server operation and is not constrained by the list status filter. Both results are bounded."));
            if ui
                .button(translations::text(self.locale, "Open repository Knowledge"))
                .clicked()
            {
                let (page, view) = view_destination("Knowledge").expect("Knowledge view exists");
                if self.navigate(page, view) {
                    self.refresh(ctx);
                }
            }
            return;
        }
        if self.current() == "Tasks" {
            let expanded_on_entry = self.shell.expanded_actions;
            if self.shell.open_plan_editor {
                ui.data_mut(|data| data.insert_temp(self.task_composer_id(), true));
                self.shell.expanded_actions = true;
            }
            // The caller selected its parent ScrollArea before drawing this frame.
            // Let it switch to the full workspace before scrolling the editor,
            // otherwise the compact filter panel retains the editor's offset.
            if self.shell.expanded_actions && !expanded_on_entry {
                return;
            }
            let editor_open = ui
                .data_mut(|data| data.get_temp::<bool>(self.task_composer_id()))
                .unwrap_or(false);
            if self.shell.expanded_actions && editor_open {
                self.render_task_editor(ui);
                return;
            }
            self.task_primary_actions(ui);
            if ui
                .button(translations::text(self.locale, "Endpoint analytics"))
                .on_hover_text(translations::text(
                    self.locale,
                    "Review request and tool performance",
                ))
                .clicked()
            {
                let (page, view) =
                    view_destination("Endpoint analytics").expect("Endpoint analytics view exists");
                self.open_destination(ctx, page, view);
                return;
            }
            // The editor needs its full-height parent on the next frame.
            if self.shell.expanded_actions && !expanded_on_entry {
                return;
            }
            ui.add_space(6.0);
        }
        let previous_status = self.task_status.clone();
        let previous_limit = self.task_limit;
        let mut query_changed = false;
        let mut search_requested = false;
        let mut local_filter_changed = false;
        let server_loading = self.task_inventory_loading();
        let search_id = egui::Id::unique(("task_inventory_search", self.scope_id, self.current()));
        ui.horizontal_wrapped(|ui| {
            let search_width = (ui.available_width() - 150.0).clamp(120.0, 220.0);
            let search_tooltip = if self.repo.trim().is_empty() {
                translations::text(self.locale, "Choose a project to search its tasks.").to_owned()
            } else {
                format!(
                    "{} {}",
                    translations::text(self.locale, "Search tasks in"),
                    self.repo
                )
            };
            let label = ui
                .label(translations::text(self.locale, "Search tasks"))
                .on_hover_text(search_tooltip);
            let search = ui
                .add_enabled(
                    !server_loading,
                    egui::TextEdit::singleline(&mut self.task_query)
                        .id(search_id)
                        .interactive(!server_loading)
                        .hint_text(translations::text(self.locale, "Goal, keyword or task ID…"))
                        .desired_width(search_width),
                )
                .labelled_by(label.id);
            query_changed = search.changed();
            if !self.raw_view
                && !server_loading
                && self.can_edit_context()
                && ui.input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, egui::Key::F))
            {
                search.request_focus();
            }
            search_requested = !server_loading
                && search.lost_focus()
                && ui.input(|input| input.key_pressed(egui::Key::Enter));
            search_requested |= ui
                .add_enabled(
                    !server_loading && !self.repo.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Search")),
                )
                .on_hover_text(translations::text(
                    self.locale,
                    "Search all tasks in this project · Enter",
                ))
                .clicked();
            ui.add_enabled_ui(!server_loading, |ui| {
                egui::ComboBox::from_label(translations::text(self.locale, "State"))
                    .width(112.0)
                    .selected_text(if self.task_status.is_empty() {
                        translations::text(self.locale, "All states").to_owned()
                    } else {
                        task_state_label(self.locale, &self.task_status)
                    })
                    .show_ui(ui, |ui| {
                        ui.add_enabled_ui(!server_loading, |ui| {
                            for state in [
                                "",
                                "draft",
                                "planned",
                                "active",
                                "verifying",
                                "completed",
                                "waiting",
                                "blocked",
                                "failed",
                                "cancelled",
                                "abandoned",
                            ] {
                                ui.selectable_value(
                                    &mut self.task_status,
                                    state.into(),
                                    if state.is_empty() {
                                        translations::text(self.locale, "All states").into()
                                    } else {
                                        task_state_label(self.locale, state)
                                    },
                                );
                            }
                        });
                    });
            });
            ui.menu_button(
                if self.filter.is_empty() {
                    translations::text(self.locale, "More filters")
                } else {
                    translations::text(self.locale, "More filters (1)")
                },
                |ui| {
                    ui.set_min_width(260.0);
                    ui.label(theme::title(
                        translations::text(self.locale, "Loaded results"),
                        14.0,
                    ));
                    ui.small(translations::text(
                        self.locale,
                        "Narrow the tasks already loaded on this page.",
                    ));
                    let label = ui.label(translations::text(self.locale, "Filter loaded tasks"));
                    local_filter_changed |= ui
                        .add(
                            egui::TextEdit::singleline(&mut self.filter)
                                .hint_text(translations::text(self.locale, "Filter this page…"))
                                .desired_width(250.0),
                        )
                        .labelled_by(label.id)
                        .changed();
                    if !self.filter.is_empty()
                        && ui
                            .button(translations::text(self.locale, "Clear loaded filter"))
                            .clicked()
                    {
                        self.filter.clear();
                        local_filter_changed = true;
                    }
                    ui.separator();
                    ui.add_enabled_ui(!server_loading, |ui| {
                        egui::ComboBox::from_label(translations::text(
                            self.locale,
                            "Tasks per page",
                        ))
                        .selected_text(self.task_limit.to_string())
                        .show_ui(ui, |ui| {
                            ui.add_enabled_ui(!server_loading, |ui| {
                                for size in [25, 50, 100, 250] {
                                    ui.selectable_value(
                                        &mut self.task_limit,
                                        size,
                                        size.to_string(),
                                    );
                                }
                            });
                        });
                    });
                    ui.small(translations::text(
                        self.locale,
                        "Changing page size loads the first page again.",
                    ));
                },
            );
        });
        if local_filter_changed {
            self.refilter();
        }
        let server_filter_changed =
            previous_status != self.task_status || previous_limit != self.task_limit;
        if query_changed || server_filter_changed || search_requested {
            self.task_offset = 0;
            self.task_back.clear();
            self.clear_response();
        }
        if (search_requested || server_filter_changed) && !self.repo.trim().is_empty() {
            self.refresh(ctx);
        }
        let server_loading = self.task_inventory_loading();
        if server_loading {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.small(translations::text(
                    self.locale,
                    "Loading tasks… Search and paging resume when it finishes.",
                ));
            });
        }
        if self.repo.trim().is_empty() {
            ui.small(translations::text(
                self.locale,
                "Choose a project to search or create tasks.",
            ));
        }
        if !self.filter.is_empty() {
            ui.horizontal_wrapped(|ui| {
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(format!(
                            "{}: {}",
                            translations::text(self.locale, "Loaded filter"),
                            self.filter
                        ))
                        .small()
                        .weak(),
                    )
                    .truncate(),
                )
                .on_hover_text(&self.filter);
                if ui
                    .small_button(translations::text(self.locale, "Clear loaded filter"))
                    .clicked()
                {
                    self.filter.clear();
                    self.refilter();
                }
            });
        }
        let next = self
            .snapshot
            .as_ref()
            .filter(|_| self.snapshot_view == self.current())
            .filter(|value| value["has_more"] == true)
            .and_then(|value| value["next_offset"].as_i64())
            .filter(|next| *next > self.task_offset);
        if next.is_some() || !self.task_back.is_empty() || self.task_offset > 0 {
            ui.horizontal_wrapped(|ui| {
                ui.small(format!(
                    "{} {}",
                    translations::text(self.locale, "Page"),
                    self.task_back.len() + 1
                ))
                .on_hover_text(format!(
                    "{} {} · {} {} {}",
                    translations::text(self.locale, "Server offset"),
                    self.task_offset,
                    translations::text(self.locale, "up to"),
                    self.task_limit,
                    translations::text(self.locale, "tasks per page")
                ));
                if ui
                    .add_enabled(
                        !server_loading && !self.task_back.is_empty(),
                        egui::Button::new(translations::text(self.locale, "Previous page")),
                    )
                    .clicked()
                {
                    self.task_offset = self.task_back.pop().expect("enabled only with history");
                    self.clear_response();
                    self.refresh(ctx);
                }
                if ui
                    .add_enabled(
                        !server_loading
                            && !self.repo.trim().is_empty()
                            && next.is_some()
                            && self.task_back.len() < 500,
                        egui::Button::new(translations::text(self.locale, "Next page")),
                    )
                    .clicked()
                {
                    self.task_back.push(self.task_offset);
                    self.task_offset = next.expect("enabled only with advancing server cursor");
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
        }
        if self.snapshot_view == self.current()
            && self
                .snapshot
                .as_ref()
                .is_some_and(|value| value["query_truncated"] == true)
        {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Search is incomplete; refine the search or filters.",
                ),
            );
        }
        if self.current() == "Tasks" {
            let plan_binding = self
                .plan_draft
                .as_ref()
                .filter(|draft| !draft.task_id.is_empty())
                .map(|draft| {
                    (
                        draft.plan_id.clone(),
                        draft.task_id.clone(),
                        draft.revision.clone(),
                        self.plan_binding_blocker(draft),
                        draft
                            .original
                            .get("title")
                            .and_then(Value::as_str)
                            .unwrap_or("Plan task")
                            .to_owned(),
                    )
                });
            if let Some((plan_id, plan_task_id, revision, blocker, title)) = plan_binding {
                ui.group(|ui| {
                    ui.strong(translations::text(self.locale, "Selected plan task"));
                    ui.label(title);
                    ui.small(translations::text(self.locale, "Pick a task to link, or start a draft from this plan."));
                    ui.horizontal_wrapped(|ui| {
                        if let Some(draft) = self.plan_draft.as_ref().cloned() {
                            let can_start = self.can_edit_context()
                                && draft.execution_graph().is_some()
                                && draft.patch().is_empty()
                                && !self.task_form_dirty()
                                && self.revision == draft.revision;
                            let label = translations::text(self.locale, "Create execution task from this plan");
                            if ui.add_enabled_ui(can_start, |ui| {
                                if blocker.is_some() && can_start {
                                    theme::primary_button(ui, label)
                                } else {
                                    theme::quiet_button(ui, label)
                                }
                            }).inner.on_disabled_hover_text(translations::text(self.locale, "Save the plan with typed acceptance criteria and finish any open task draft first.")).clicked() {
                                self.draft_execution_from_plan(&draft);
                            }
                        }
                        if ui.add_enabled_ui(blocker.is_none(), |ui| {
                            let label = translations::text(self.locale, "Bind selected execution task");
                            if blocker.is_none() {
                                theme::primary_button(ui, label)
                            } else {
                                theme::quiet_button(ui, label)
                            }
                        }).inner.clicked() {
                            self.confirm(
                                translations::text(self.locale, "Bind execution task"),
                                plan_binding_request(&self.repo, &plan_id, &plan_task_id, &self.entity, &revision),
                            );
                        }
                    });
                    if let Some(reason) = blocker {
                        ui.small(translations::text(self.locale, reason));
                    }
                    if ui.add_enabled(self.can_navigate(), egui::Button::new(translations::text(self.locale, "Back to plan task"))).clicked() {
                        if let Some((page, view)) = view_destination("Plan board") {
                            if self.navigate(page, view) && self.select_plan_target(&plan_id,&plan_task_id,&revision) {
                                self.board_plan_filter = plan_id.clone();
                                self.submit(ctx, "Plan detail".into(), request("plan_detail",
                                    json!({"root": self.repo, "id": plan_id})));
                            }
                        }
                    }
                });
            }
            if self.current() != "Tasks" {
                return;
            }
            if !self.entity.trim().is_empty()
                && ui
                    .add_enabled(
                        !self.repo.trim().is_empty(),
                        egui::Button::new(translations::text(
                            self.locale,
                            "Open selected task run history",
                        )),
                    )
                    .clicked()
            {
                self.open_task_result(ctx, TaskResultKind::Events, 0);
            }
        }
        if self.current() == "Run history" {
            ui.label(translations::text(self.locale, "Choose a task to see its recorded events, including runs from earlier revisions of this repository."));
            ui.small(if self.entity.is_empty() {
                translations::text(self.locale, "No task selected.")
            } else {
                translations::text(self.locale, "Task selected from the list.")
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "After sequence"));
                ui.add(egui::DragValue::new(&mut self.history_cursor).range(0..=i64::MAX))
                    .labelled_by(label.id);
                if ui
                    .add_enabled(
                        !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                        egui::Button::new(translations::text(self.locale, "Inspect run events")),
                    )
                    .clicked()
                {
                    self.open_task_result(ctx, TaskResultKind::Events, self.history_cursor);
                }
            });
            return;
        }
        if self.shell.expanded_actions {
            self.render_task_workflow(ui, ctx);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::super::{Completed, Desktop, RunningOperation};
    use super::{
        advance_view_epoch, completion_outcome, event_request_id, event_result_summary,
        event_trace_id, memory_record_enabled, plan_binding_request, receipt_outcome,
        safe_event_summary, task_run_events_request, task_text, TaskResultKind,
    };
    use eframe::egui;
    use serde_json::json;
    use std::sync::mpsc;

    #[test]
    fn task_inventory_cards_sanitize_only_the_fields_they_render() {
        let task = json!({
            "contract": {"goal": "Review parser"},
            "status": "active",
            "owner": "runtime",
            "updated_at": "2026-12-06T12:00:00Z",
            "checkpoint": {"next_action": "Review changes", "blockers": []},
            "large_result": {"access_key": "must stay outside the display record"}
        });

        let displayed = super::task_inventory_card_fields(&task);
        assert_eq!(displayed["goal"], "Review parser");
        assert_eq!(displayed["checkpoint"]["next_action"], "Review changes");
        assert!(displayed.get("large_result").is_none());

        let flat_next_action = json!({"next_action": "Continue task"});
        assert_eq!(
            super::task_inventory_card_fields(&flat_next_action)["next_action"],
            "Continue task"
        );

        let credential = json!({"goal": "Review parser", "owner": {"access_key": "secret"}});
        let displayed = super::task_inventory_card_fields(&credential);
        assert_eq!(displayed["owner"]["access_key"], "[redacted]");
    }

    #[test]
    fn task_status_labels_localize_known_values_and_keep_unknown_details() {
        use crate::settings::Locale;

        for (key, english, czech) in [
            ("active", "Active", "Aktivní"),
            ("verifying", "Verifying", "Ověřuje se"),
            ("blocked", "Blocked", "Blokováno"),
            ("planned", "Planned", "Naplánováno"),
            ("waiting", "Waiting", "Čeká"),
            ("cancelled", "Cancelled", "Zrušeno"),
            ("abandoned", "Abandoned", "Opuštěno"),
        ] {
            assert_eq!(super::task_state_label(Locale::English, key), english);
            assert_eq!(super::task_state_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            super::task_state_label(Locale::English, "in_progress"),
            "Unknown status"
        );
        assert_eq!(super::task_state_label(Locale::Czech, "active"), "Aktivní");
        assert_eq!(
            super::task_state_label(Locale::Czech, "vendor_state"),
            "Neznámý stav"
        );
        assert_eq!(
            super::task_state_tooltip(Locale::Czech, "vendor_state"),
            "Neznámý stav\nSurový stav: vendor_state"
        );
        assert_eq!(
            super::task_state_label(Locale::Czech, "completed"),
            "Dokončeno"
        );
    }

    #[test]
    fn memory_and_incident_status_labels_localize_without_changing_internal_keys() {
        use crate::settings::Locale;

        assert_eq!(
            super::memory_status_label(Locale::English, ""),
            "Any status"
        );
        assert_eq!(
            super::memory_status_label(Locale::Czech, ""),
            "Libovolný stav"
        );
        for (key, english, czech) in [
            ("candidate", "Candidate", "Návrh"),
            ("active", "Active", "Aktivní"),
            ("confirmed", "Confirmed", "Potvrzeno"),
            ("quarantined", "Quarantined", "V karanténě"),
            ("superseded", "Superseded", "Nahrazeno"),
            ("rejected", "Rejected", "Zamítnuto"),
            ("stale", "Stale", "Zastaralé"),
        ] {
            assert_eq!(super::memory_status_label(Locale::English, key), english);
            assert_eq!(super::memory_status_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            super::memory_status_label(Locale::English, "future"),
            "Unknown"
        );
        assert_eq!(
            super::memory_status_label(Locale::Czech, "future"),
            "Neznámé"
        );

        assert_eq!(
            super::incident_status_label(Locale::English, ""),
            "All states"
        );
        assert_eq!(
            super::incident_status_label(Locale::Czech, ""),
            "Všechny stavy"
        );
        for (key, english, czech) in [
            ("unresolved", "Unresolved", "Nevyřešeno"),
            ("resolved", "Resolved", "Vyřešeno"),
            ("ignored", "Ignored", "Ignorováno"),
        ] {
            assert_eq!(super::incident_status_label(Locale::English, key), english);
            assert_eq!(super::incident_status_label(Locale::Czech, key), czech);
        }
        assert_eq!(
            super::incident_status_label(Locale::English, "future"),
            "Unknown"
        );
        assert_eq!(
            super::incident_status_label(Locale::Czech, "future"),
            "Neznámé"
        );
    }

    #[test]
    fn task_contract_filter_selection_and_open_menu_are_localized() {
        use crate::settings::Locale;

        let exercise = |locale: Locale, selected: &str, options: &[&str], risk: bool| {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            if risk {
                app.task_risk = "high".into();
            } else {
                app.task_scope = "repository".into();
            }
            let mut lists: Option<super::TaskContractLists> = None;
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let mut frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1000.0, 900.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.render_task_editor_context(ui, &mut lists),
                )
            };
            let tree = frame(&mut app, vec![])
                .platform_output
                .accesskit_update
                .unwrap();
            let selected_bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == egui::Role::ComboBox && node.value() == Some(selected)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing selected filter text: {selected}"));
            let pos = egui::pos2(
                ((selected_bounds.x0 + selected_bounds.x1) / 2.0) as f32,
                ((selected_bounds.y0 + selected_bounds.y1) / 2.0) as f32,
            );
            let mut open_labels = std::collections::BTreeSet::new();
            for pressed in [true, false] {
                let output = frame(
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
                if let Some(update) = output.platform_output.accesskit_update {
                    open_labels.extend(update.nodes.iter().filter_map(|(_, node)| {
                        node.label()
                            .or_else(|| node.value())
                            .filter(|text| !text.trim().is_empty())
                            .map(str::to_owned)
                    }));
                }
            }
            // egui can publish the popup's AccessKit nodes on the frame after
            // the click; retain the click updates and inspect one settled frame.
            let settled = frame(&mut app, vec![]);
            if let Some(update) = settled.platform_output.accesskit_update {
                open_labels.extend(update.nodes.iter().filter_map(|(_, node)| {
                    node.label()
                        .or_else(|| node.value())
                        .filter(|text| !text.trim().is_empty())
                        .map(str::to_owned)
                }));
            }
            for option in options {
                assert!(
                    open_labels.contains(*option),
                    "Missing open menu option: {option}"
                );
            }
            assert!(
                app.operations.is_empty(),
                "Opening a menu must not dispatch"
            );
        };

        for (locale, scope, scope_options, risk, risk_options) in [
            (
                Locale::English,
                "Repository",
                ["Task", "Session", "Global"],
                "High risk",
                ["Low risk", "Critical risk"],
            ),
            (
                Locale::Czech,
                "Repozitář",
                ["Úloha", "Relace", "Globální"],
                "Vysoké riziko",
                ["Nízké riziko", "Kritické riziko"],
            ),
        ] {
            exercise(locale, scope, &scope_options, false);
            exercise(locale, risk, &risk_options, true);
        }
    }

    #[test]
    fn task_detail_status_keeps_localized_copy_and_unknown_raw_value_in_tooltip() {
        use crate::settings::Locale;

        assert_eq!(
            super::task_reported_status_label(Locale::Czech, "completed"),
            "Nahlášený stav: Dokončeno"
        );
        assert_eq!(
            super::task_reported_status_label(Locale::Czech, "vendor_state"),
            "Nahlášený stav: Neznámý stav"
        );
        assert_eq!(
            super::task_state_tooltip(Locale::Czech, "vendor_state"),
            "Neznámý stav\nSurový stav: vendor_state"
        );
    }

    #[test]
    fn evidence_type_labels_localize_supported_values_and_keep_unknown_details() {
        use crate::settings::Locale;

        assert_eq!(
            super::evidence_type_label(Locale::English, "source_review"),
            "Source review"
        );
        assert_eq!(super::evidence_type_label(Locale::Czech, "test"), "Test");
        assert_eq!(
            super::evidence_type_label(Locale::Czech, "benchmark"),
            "Benchmark"
        );
        assert_eq!(
            super::evidence_type_label(Locale::Czech, "vendor_probe"),
            "Neznámý typ důkazu"
        );
        assert_eq!(
            super::evidence_type_tooltip(Locale::Czech, "vendor_probe"),
            "Neznámý typ důkazu\nSurový typ důkazu: vendor_probe"
        );
    }

    fn observed_task() -> serde_json::Value {
        json!({"task_id":"task_exact","status":"completed","owner":"Desktop team",
            "context":{"session_id":"desktop-session"},
            "contract":{"goal":"Finish the project workspace","description":"Preserve all supported actions.",
                "acceptance_criteria":["Review readable results","Keep exact task identity"],
                "non_goals":[],"constraints":[],"scope":"task","risk_profile":"normal",
                "slo_profile":{"verified_execution":binding_graph()}},
            "checkpoint":{"phase":"verification","next_action":"Review the current evidence",
                "blockers":["Missing installation evidence"],"state_data":{"contract_revision":1}}})
    }

    fn binding_graph() -> serde_json::Value {
        json!({"version":1,"profile":"custom","units":{
            "Review readable results":{"evidence_type":"source_review","depends_on":[],"dimension":"general","priority":0},
            "Keep exact task identity":{"evidence_type":"test","depends_on":["Review readable results"],"dimension":"general","priority":0}
        },"required_dimensions":[],"require_independent_critic":true})
    }

    fn workspace_app() -> Desktop {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root =
            std::path::PathBuf::from("/nonexistent-task-workspace-test-installation");
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.entity = "task_exact".into();
        app.snapshot_view = "Inspect task contract".into();
        app.snapshot = Some(json!({"success":true,"task":observed_task()}));
        app
    }

    fn binding_draft() -> crate::PlanDraft {
        crate::PlanDraft::from_response(&json!({"success":true,"file_revision":"plan_rev_exact",
            "plan":{"id":"plan_exact","title":"Desktop release","description":"Ship the application",
                "tasks":{"task_plan_exact":{"title":"Polish the workspace","description":"Keep exact scope",
                    "acceptance_criteria":["Review readable results","Keep exact task identity"],
                    "verified_execution":binding_graph()}}}}),
            "plan_exact", "task_plan_exact").unwrap()
    }

    fn select_binding_plan(app: &mut Desktop) {
        let (page, view) = crate::view_destination("Plan board").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "plan_exact".into();
        app.plan_task = "task_plan_exact".into();
        app.revision = "plan_rev_exact".into();
        app.plan_draft = Some(binding_draft());
    }

    #[test]
    fn compact_plan_execution_chooser_scrolls_to_the_named_task_card() {
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        let mut app = workspace_app();
        app.entity.clear();
        app.plan_task = "task_plan_exact".into();
        app.revision = "plan_rev_exact".into();
        app.plan_draft = Some(binding_draft());
        app.snapshot_view = "Tasks".into();
        app.snapshot = Some(json!({
            "success": true, "root": app.repo, "tasks": [observed_task()],
            "offset": 0, "limit": 25, "has_more": false
        }));
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(800.0, 500.0));
        let mut render = |events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(screen),
                    events,
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        render(vec![]);
        render(vec![
            egui::Event::PointerMoved(egui::pos2(600.0, 420.0)),
            egui::Event::MouseWheel {
                unit: egui::MouseWheelUnit::Point,
                delta: egui::vec2(0.0, -800.0),
                phase: egui::TouchPhase::Move,
                source: egui::MouseWheelSource::Wheel,
                modifiers: egui::Modifiers::NONE,
            },
        ]);
        let result = render(vec![]);
        assert!(result.shapes.iter().any(|entry| {
            let egui::Shape::Text(text) = &entry.shape else {
                return false;
            };
            let bounds = text.galley.rect.translate(text.pos.to_vec2());
            text.galley.text() == "Finish the project workspace"
                && entry.clip_rect.contains_rect(bounds)
                && screen.contains_rect(bounds)
        }));
    }

    #[test]
    fn plan_execution_chooser_carries_exact_plan_and_revision_into_tasks() {
        let mut app = workspace_app();
        app.task_status = "completed".into();
        app.task_query = "an unrelated task".into();
        app.task_offset = 100;
        app.task_back = vec![0];
        select_binding_plan(&mut app);
        let scope = app.scope_id;
        assert!(app.choose_plan_execution_task(
            &eframe::egui::Context::default(),
            "/repo",
            scope,
            binding_draft()
        ));
        assert_eq!(app.current(), "Tasks");
        assert!(app.entity.is_empty());
        assert!(app.plan_draft.as_ref().unwrap().matches(
            "plan_exact",
            "task_plan_exact",
            "plan_rev_exact"
        ));
        assert_eq!(app.revision, "plan_rev_exact");
        assert_eq!(app.task_status, "");
        assert_eq!(app.task_query, "");
        assert_eq!(app.task_offset, 0);
        assert!(app.task_back.is_empty());
        assert!(
            app.pending.is_none(),
            "Choosing a candidate must not submit a binding mutation"
        );
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Tasks");
        assert!(app.select_task_target("task_exact"));
        assert!(app.load_task_contract(&observed_task()));
        assert_eq!(
            app.plan_binding_blocker(app.plan_draft.as_ref().unwrap()),
            None
        );
        app.revision.clear();
        assert!(
            app.plan_binding_blocker(app.plan_draft.as_ref().unwrap())
                .is_some(),
            "A failed revision-bound operation requires a fresh plan review"
        );
    }

    #[test]
    fn plan_execution_draft_preserves_exact_graph_and_waits_for_creation_review() {
        let mut app = workspace_app();
        let draft = binding_draft();
        app.revision = draft.revision.clone();
        assert!(app.draft_execution_from_plan(&draft));
        assert!(app.entity.is_empty());
        assert_eq!(app.goal, "Polish the workspace");
        assert!(app.task_session.starts_with("desktop-plan-"));
        let profile: serde_json::Value = serde_json::from_str(&app.task_slo).unwrap();
        assert_eq!(profile["verified_execution"], binding_graph());
        assert_eq!(
            app.task_contract_lists.as_ref().unwrap().criteria,
            draft.acceptance_criteria()
        );
        assert!(app.task_form_dirty());
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
        assert!(app.shell.open_plan_editor);
        let before = app.task_session.clone();
        assert!(!app.draft_execution_from_plan(&draft));
        assert_eq!(app.task_session, before, "Never replace an unsaved draft");
    }

    #[test]
    fn plan_binding_requires_matching_saved_graph_and_session() {
        let mut app = workspace_app();
        let draft = binding_draft();
        app.revision = draft.revision.clone();
        assert!(app.load_task_contract(&observed_task()));
        assert_eq!(app.plan_binding_blocker(&draft), None);
        app.task_contract_lists.as_mut().unwrap().observed_task["contract"]["slo_profile"]
            ["verified_execution"]["require_independent_critic"] = json!(false);
        assert!(app.plan_binding_blocker(&draft).is_some());
        app.task_contract_lists.as_mut().unwrap().observed_task = observed_task();
        app.task_contract_lists.as_mut().unwrap().observed_task["context"]["session_id"] =
            json!("");
        assert!(app.plan_binding_blocker(&draft).is_some());

        assert!(app.load_task_contract(&observed_task()));
        let saved_goal = app.goal.clone();
        app.goal = "Keep this unsaved execution goal".into();
        assert_eq!(
            app.plan_binding_blocker(&draft),
            Some("Save or discard the execution task draft before binding its persisted contract.")
        );
        assert_eq!(app.goal, "Keep this unsaved execution goal");

        app.goal = saved_goal;
        let mut edited = draft.clone();
        edited
            .edited
            .insert("title".into(), json!("Unsaved plan title"));
        assert_eq!(
            app.plan_binding_blocker(&edited),
            Some("Save or discard the plan task draft before binding.")
        );
        assert_eq!(edited.edited["title"], "Unsaved plan title");
    }

    #[test]
    fn plan_binding_controls_explain_stale_revision_and_respect_open_prompt() {
        use crate::settings::Locale;
        use eframe::egui;

        for locale in [Locale::English, Locale::Czech] {
            let mut app = workspace_app();
            app.locale = locale;
            let draft = binding_draft();
            app.revision = draft.revision.clone();
            app.plan_draft = Some(draft);
            assert!(app.load_task_contract(&observed_task()));

            for result_view in [true, false] {
                let action = if result_view {
                    "Link to plan task"
                } else {
                    "Bind selected execution task"
                };
                for (stale, prompt, expected_reason) in [
                    (false, false, None),
                    (
                        true,
                        false,
                        Some("Return to the plan task to reload its current revision before binding."),
                    ),
                    (
                        false,
                        true,
                        Some("Resolve the open prompt before binding an execution task."),
                    ),
                ] {
                    app.revision = if stale { "stale" } else { "plan_rev_exact" }.into();
                    app.installation_open = prompt;
                    let ctx = egui::Context::default();
                    ctx.enable_accesskit();
                    let output = crate::run_ui_frame(
                        &ctx,
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(1100.0, 900.0),
                            )),
                            ..Default::default()
                        },
                        |ui| {
                            if result_view {
                                assert!(app.render_task_result(ui, &ctx));
                            } else {
                                app.tasks(ui, &ctx);
                            }
                        },
                    );
                    let nodes = output.platform_output.accesskit_update.unwrap().nodes;
                    let label = super::translations::text(locale, action);
                    let (_, button) = nodes
                        .iter()
                        .find(|(_, node)| node.label() == Some(label))
                        .expect("binding control is visible");
                    assert_eq!(button.is_disabled(), expected_reason.is_some());
                    if let Some(reason) = expected_reason {
                        let localized = super::translations::text(locale, reason);
                        if locale == Locale::Czech {
                            assert_ne!(localized, reason);
                        }
                        assert!(nodes.iter().any(|(_, node)| {
                            node.label().or_else(|| node.value()) == Some(localized)
                        }), "missing accessible reason: {localized}");
                    }
                    assert!(app.pending.is_none());
                }
            }
        }
    }

    #[test]
    fn plan_execution_chooser_preserves_existing_new_and_selected_task_drafts() {
        for selected in ["", "task_already_edited"] {
            let mut app = workspace_app();
            app.entity = selected.into();
            app.goal = "Keep this unsaved execution goal".into();
            app.criteria = "Keep this criterion".into();
            select_binding_plan(&mut app);
            let scope = app.scope_id;
            assert!(!app.choose_plan_execution_task(
                &eframe::egui::Context::default(),
                "/repo",
                scope,
                binding_draft()
            ));
            assert_eq!(app.current(), "Tasks");
            assert_eq!(app.entity, selected);
            assert_eq!(app.goal, "Keep this unsaved execution goal");
            assert_eq!(app.criteria, "Keep this criterion");
            assert!(app.shell.open_plan_editor);
            assert!(app.operations.is_empty());
            assert!(app
                .view_cache
                .iter()
                .any(|(cached_scope, view, cached)| *cached_scope == scope
                    && view == "Plan board"
                    && cached
                        .plan_draft
                        .as_ref()
                        .is_some_and(|draft| draft.matches(
                            "plan_exact",
                            "task_plan_exact",
                            "plan_rev_exact"
                        ))));
        }
    }

    #[test]
    fn plan_execution_chooser_does_not_replace_a_retained_dirty_plan_draft() {
        let mut app = workspace_app();
        let mut retained = binding_draft();
        retained
            .edited
            .insert("title".into(), json!("Keep this retained plan edit"));
        app.plan_draft = Some(retained);
        select_binding_plan(&mut app);
        let scope = app.scope_id;
        assert!(!app.choose_plan_execution_task(
            &eframe::egui::Context::default(),
            "/repo",
            scope,
            binding_draft()
        ));
        assert_eq!(app.current(), "Tasks");
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Keep this retained plan edit"
        );
        assert!(app.shell.drafts_open);
        assert!(app.operations.is_empty());
        assert!(app.status.contains("retained plan draft"));
    }

    #[test]
    fn plan_execution_chooser_rejects_changed_project_or_reviewed_selection() {
        for changed in ["root", "scope", "revision", "dirty"] {
            let mut app = workspace_app();
            select_binding_plan(&mut app);
            let scope = app.scope_id;
            match changed {
                "root" => app.repo = "/another-project".into(),
                "scope" => app.scope_id += 1,
                "revision" => app.revision = "newer_revision".into(),
                "dirty" => {
                    app.plan_draft
                        .as_mut()
                        .unwrap()
                        .edited
                        .insert("title".into(), json!("Unsaved plan title"));
                }
                _ => unreachable!(),
            }
            assert!(
                !app.choose_plan_execution_task(
                    &eframe::egui::Context::default(),
                    "/repo",
                    scope,
                    binding_draft()
                ),
                "{changed}"
            );
            assert_eq!(app.current(), "Plan board");
            assert!(app.operations.is_empty());
            assert!(app.pending.is_none());
        }
    }

    #[test]
    fn linked_task_rejects_previous_project_scope_and_running_contract_conflict() {
        let ctx = eframe::egui::Context::default();
        for changed in ["root", "scope"] {
            let mut app = workspace_app();
            let scope = app.scope_id;
            if changed == "root" {
                app.repo = "/another-project".into();
            } else {
                app.reset_scope();
            }
            assert!(!app.open_linked_task(&ctx, "/repo", scope, "task_linked"));
            assert!(app.operations.is_empty());
        }
        let mut app = workspace_app();
        let (page, view) = crate::view_destination("Work orders").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "work_exact".into();
        let (_, payload) = TaskResultKind::Contract.request("/repo", "task_linked", 0);
        let (key, mutating) = crate::request_operation_key(&payload);
        let (_sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key,
            conflict_scope: "/repo".into(),
            label: "Inspect task contract".into(),
            mutating,
            lifecycle_restart: false,
            receiver,
        });
        let scope = app.scope_id;
        assert!(!app.open_linked_task(&ctx, "/repo", scope, "task_linked"));
        assert_eq!(app.current(), "Work orders");
        assert_eq!(app.entity, "work_exact");
        assert_eq!(app.next_request_id, 0);
        assert!(app.status.contains("still loading"));
    }

    #[test]
    fn task_workspace_rejects_other_task_and_stream_results() {
        let contract = json!({"success":true,"task":observed_task()});
        assert!(TaskResultKind::Contract.matches_task(&contract, "task_exact"));
        assert!(!TaskResultKind::Contract.matches_task(&contract, "task_other"));
        assert!(!TaskResultKind::Verification.matches_task(
            &json!({"success":true,"completion":{"complete":true}}),
            "task_exact"
        ));
        assert!(!TaskResultKind::Verification.matches_task(
            &json!({"success":true,"completion":{"task_id":"task_other","complete":true}}),
            "task_exact"
        ));
        assert!(TaskResultKind::Verification.matches_task(
            &json!({"success":true,"completion":{"task_id":"task_exact","complete":false}}),
            "task_exact"
        ));
        assert!(TaskResultKind::Events.matches_task(
            &json!({"success":true,"events":[{"stream_id":"task:task_exact"}]}),
            "task_exact"
        ));
        assert!(!TaskResultKind::Events.matches_task(
            &json!({"success":true,"events":[{"stream_id":"task:task_other"}]}),
            "task_exact"
        ));
        assert!(!TaskResultKind::Events
            .matches_task(&json!({"success":true,"events":[{}]}), "task_exact"));
        assert!(
            TaskResultKind::Events.matches_task(&json!({"success":true,"events":[]}), "task_exact")
        );
        assert!(!TaskResultKind::Events
            .matches_task(&json!({"success":false,"events":[]}), "task_exact"));
    }

    #[test]
    fn completion_result_is_unknown_without_an_explicit_boolean() {
        for value in [
            json!({}),
            json!({"status":"completed"}),
            json!({"complete":"true"}),
        ] {
            assert_eq!(
                completion_outcome(crate::settings::Locale::English, &value).2,
                None
            );
        }
        assert_eq!(
            completion_outcome(crate::settings::Locale::English, &json!({"complete":true})).2,
            Some(true)
        );
        assert_eq!(
            completion_outcome(crate::settings::Locale::English, &json!({"complete":false})).2,
            Some(false)
        );
        assert!(
            completion_outcome(crate::settings::Locale::English, &json!({"complete":true}))
                .1
                .contains("status is managed separately")
        );
    }

    #[test]
    fn task_context_uses_exact_identity_within_current_project_cache() {
        let mut app = workspace_app();
        assert!(app.load_task_contract(&observed_task()));
        let (page, view) = crate::view_destination("Run history").unwrap();
        assert!(app.navigate(page, view));
        app.entity = "task_exact".into();
        assert_eq!(
            app.observed_selected_task().unwrap()["contract"]["goal"],
            "Finish the project workspace"
        );
        app.entity = "task_other".into();
        assert!(app.observed_selected_task().is_none());
        app.entity = "task_exact".into();
        app.scope_id += 1;
        assert!(app.observed_selected_task().is_none());
    }

    #[test]
    fn conflicting_task_section_read_keeps_visible_result_and_response_fence() {
        let mut app = workspace_app();
        app.view_id = 2;
        app.snapshot_view = "Completion gate".into();
        app.snapshot =
            Some(json!({"success":true,"completion":{"task_id":"task_exact","complete":false}}));
        let current = app.snapshot.clone();
        let mut senders = Vec::new();
        for (id, kind, epoch) in [
            (1, TaskResultKind::Contract, 1),
            (2, TaskResultKind::Verification, 2),
        ] {
            let (label, payload) = kind.request(&app.repo, &app.entity, 0);
            let (key, mutating) = crate::request_operation_key(&payload);
            let (sender, receiver) = mpsc::channel();
            app.operations.push(RunningOperation {
                request_id: id,
                scope_id: app.scope_id,
                key,
                conflict_scope: app.repo.clone(),
                label: label.into(),
                mutating,
                lifecycle_restart: false,
                receiver,
            });
            app.operation_views.insert(id, epoch);
            senders.push(sender);
        }
        app.next_request_id = 2;
        app.open_selected_task(&eframe::egui::Context::default());
        assert_eq!(
            app.view_id, 2,
            "Rejected duplicate must not fence the useful response"
        );
        assert_eq!(
            app.snapshot, current,
            "Rejected duplicate must not clear the current section"
        );
        assert_eq!(app.next_request_id, 2, "No duplicate dispatch");
        assert!(app.status.contains("current section was kept"));

        senders[1]
            .send(Completed {
                request_id: 2,
                scope_id: app.scope_id,
                view_id: 2,
                label: "Completion gate".into(),
                result: Ok(current.clone().unwrap()),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert_eq!(app.snapshot, current);
        senders[0]
            .send(Completed {
                request_id: 1,
                scope_id: app.scope_id,
                view_id: 1,
                label: "Inspect task contract".into(),
                result: Ok(json!({"success":true,"task":observed_task()})),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert_eq!(
            app.snapshot, current,
            "Older contract response stays out of the verification section"
        );
        assert!(app.background_results.contains_key(&1));
    }

    #[test]
    fn task_workspace_exposes_goal_next_step_and_navigation_without_technical_ids() {
        let mut app = workspace_app();
        let ctx = eframe::egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            eframe::egui::RawInput {
                screen_rect: Some(eframe::egui::Rect::from_min_size(
                    eframe::egui::Pos2::ZERO,
                    eframe::egui::vec2(760.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| assert!(app.render_task_result(ui, &ctx)),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        for required in [
            "Finish the project workspace",
            "Reported status: Completed",
            "Copy task ID",
            "Next step",
            "Review the current evidence",
            "Missing installation evidence",
            "Acceptance criteria",
            "Contract",
            "Run history",
            "Verification",
            "Back to task list",
        ] {
            assert!(
                labels.contains(&required),
                "Missing visible task workspace text: {required}"
            );
        }
        assert!(!labels.contains(&"Completion gate satisfied"));
        assert!(!labels.iter().any(|label| label.contains("task_exact")));
    }

    #[test]
    fn verification_keeps_task_context_and_navigation_visible_while_loading() {
        let mut app = workspace_app();
        assert!(app.load_task_contract(&observed_task()));
        app.snapshot = None;
        app.snapshot_view = "Completion gate".into();
        let (sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "test:task_gate".into(),
            conflict_scope: app.repo.clone(),
            label: "Completion gate".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        app.operation_views.insert(1, app.view_id);
        app.latest_view_read = Some((app.scope_id, app.view_id, 1));
        let labels = workspace_labels(&mut app);
        for required in [
            "Finish the project workspace",
            "Back to task list",
            "Contract",
            "Verification",
            "Loading verification…",
        ] {
            assert!(labels.iter().any(|label| label == required), "{required}");
        }
        sender
            .send(Completed {
                request_id: 1,
                scope_id: app.scope_id,
                view_id: app.view_id,
                label: "Completion gate".into(),
                result: Err("Example verification failure".into()),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert!(app.response_error.is_some());
        let labels = workspace_labels(&mut app);
        assert!(labels
            .iter()
            .any(|label| label == "Finish the project workspace"));
        assert!(labels.iter().any(|label| label == "Verification"));
        assert!(!labels.iter().any(|label| label == "Loading verification…"));
    }

    #[test]
    fn compact_task_workspace_keeps_results_visible_and_more_actions_reachable() {
        let mut app = workspace_app();
        let mut task = observed_task();
        task["contract"]["goal"] = json!("Finish a readable workspace with every important action\nPreserve exact task context and verification\nKeep the result visible in a compact window".repeat(3));
        assert!(app.load_task_contract(&task));
        app.snapshot = Some(json!({"success":true,"task":task}));
        let ctx = eframe::egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                eframe::egui::RawInput {
                    screen_rect: Some(eframe::egui::Rect::from_min_size(
                        eframe::egui::Pos2::ZERO,
                        eframe::egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    // Match the content width after navigation and outer margins.
                    ui.set_width(520.0);
                    assert!(app.render_task_result(ui, &ctx));
                },
            )
        };
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        let bounds = |label: &str| {
            nodes
                .iter()
                .find(|(_, node)| node.label().or_else(|| node.value()) == Some(label))
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"))
        };
        for label in [
            "Back to task list",
            "Contract",
            "Run history",
            "Verification",
            "Edit contract",
            "More actions",
        ] {
            let bounds = bounds(label);
            assert!(
                bounds.y1 < 155.0 && bounds.x1 <= 520.0,
                "{label} must remain inside the compact header, got {bounds:?}"
            );
        }
        assert!(
            bounds("Next step").y0 < 185.0,
            "The task body needs useful vertical space"
        );
        assert!(!nodes
            .iter()
            .any(|(_, node)| node.label().or_else(|| node.value()) == Some("TASK WORKSPACE")));
        let action = bounds("More actions");
        let pos = eframe::egui::pos2(
            ((action.x0 + action.x1) / 2.0) as f32,
            ((action.y0 + action.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                &mut app,
                vec![
                    eframe::egui::Event::PointerMoved(pos),
                    eframe::egui::Event::PointerButton {
                        pos,
                        button: eframe::egui::PointerButton::Primary,
                        pressed,
                        modifiers: eframe::egui::Modifiers::NONE,
                    },
                ],
            );
        }
        assert!(
            app.shell.expanded_actions,
            "More actions must open the full controls workspace"
        );

        app.shell.expanded_actions = false;
        app.snapshot_view = "Run events".into();
        app.snapshot = Some(json!({"success":true,"events":[],"next_seq":0,"has_more":false}));
        let output = frame(&mut app, vec![]);
        let nodes = output.platform_output.accesskit_update.unwrap().nodes;
        for label in ["Reported status: Completed", "Last loaded contract"] {
            assert!(
                nodes
                    .iter()
                    .any(|(_, node)| node.label().or_else(|| node.value()) == Some(label)),
                "Compact context must retain {label}"
            );
        }
    }

    #[test]
    fn task_workspace_text_is_redacted_and_unicode_bounded() {
        for text in [
            "password=secret-value",
            "Authorization: Bearer secret-value",
            "--token secret-value",
        ] {
            assert!(!task_text(&json!(text), 4_000)
                .unwrap()
                .contains("secret-value"));
        }
        assert_eq!(
            task_text(&json!("Žluťoučký kůň"), 4).unwrap(),
            "Žluť… [display shortened]"
        );
        assert_eq!(task_text(&json!(null), 4), None);
    }

    #[test]
    fn task_editor_reflows_without_overflow_or_changing_multiline_contract_entries() {
        use eframe::egui;
        for width in [520.0, 1000.0] {
            let mut app = workspace_app();
            let mut task = observed_task();
            task["contract"]["acceptance_criteria"] =
                json!(["First check\nwith a second line", "Another check"]);
            task["contract"]["non_goals"] = json!(["Keep this\nboundary intact"]);
            task["contract"]["constraints"] = json!(["Preserve exact task identity"]);
            assert!(app.load_task_contract(&task));
            app.goal = "Keep my edited goal".into();
            app.task_contract_lists.as_mut().unwrap().criteria[0] =
                "Edited check\nkeeps its own line breaks".into();
            let expected_lists = app.task_contract_lists.as_ref().unwrap().values();
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let output = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width + 40.0, 2000.0),
                    )),
                    ..Default::default()
                },
                |ui| {
                    ui.set_width(width);
                    app.render_task_editor(ui);
                },
            );
            let update = output.platform_output.accesskit_update.unwrap();
            let bounds = |text: &str| {
                update
                    .nodes
                    .iter()
                    .find(|(_, node)| node.value().or_else(|| node.label()) == Some(text))
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing {text}"))
            };
            let outcome = bounds("Define the outcome");
            let evidence = bounds("Set the acceptance criteria");
            let context = bounds("Add boundaries & context");
            assert!(evidence.y0 > outcome.y1);
            if width >= 780.0 {
                assert!(
                    context.x0 > outcome.x1 && context.y0 < evidence.y0,
                    "Wide editor should use its right column: {context:?}"
                );
            } else {
                assert!(
                    context.y0 > evidence.y1,
                    "Narrow editor should stack its groups: {context:?}"
                );
            }
            for (_, node) in update.nodes.iter().filter(|(_, node)| {
                matches!(
                    node.role(),
                    egui::accesskit::Role::TextInput | egui::accesskit::Role::MultilineTextInput
                )
            }) {
                let bounds = node.bounds().unwrap();
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width) + 0.5,
                    "Editor field overflows width {width}: {bounds:?}"
                );
            }
            assert_eq!(app.goal, "Keep my edited goal");
            assert_eq!(
                app.task_contract_lists.as_ref().unwrap().values(),
                expected_lists
            );
            assert_eq!(
                app.task_contract_lists.as_ref().unwrap().observed_task,
                task
            );
            assert_eq!(app.task_contract_revision, "1");
            assert!(app.pending.is_none());
        }
    }

    #[test]
    fn task_inventory_cards_keep_exact_identity_keyboard_selection_and_compact_bounds() {
        use eframe::egui;
        let title = "Review the shared workspace and preserve the original task identity";
        let values = [
            json!({"task_id":"task_first", "goal":title, "status":"active", "owner":"Team", "checkpoint":{"next_action":" "}, "next_action":"Inspect the current result"}),
            json!({"task_id":"task_second", "goal":title, "status":"blocked", "owner":"Team", "checkpoint":{"blockers":["", "Review evidence is missing"]}}),
            json!({"goal":"A task without a recorded identity", "status":"planned"}),
        ];
        let records = values.iter().collect::<Vec<_>>();
        for width in [390.0, 520.0, 980.0] {
            let ctx = egui::Context::default();
            crate::theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |events| {
                let mut selected = None;
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 600.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| {
                        selected = Desktop::task_inventory_cards(
                            ui,
                            crate::settings::Locale::English,
                            &records,
                            true,
                        );
                    },
                );
                (output, selected)
            };
            let key = |key| {
                vec![
                    egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                    egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: false,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    },
                ]
            };
            let _ = frame(vec![]);
            let (output, _) = frame(vec![]);
            let tree = output.platform_output.accesskit_update.unwrap();
            let mut cards = tree
                .nodes
                .iter()
                .filter(|(_, node)| {
                    node.role() == egui::accesskit::Role::Button && node.label() == Some(title)
                })
                .map(|(_, node)| node.bounds().unwrap())
                .collect::<Vec<_>>();
            cards.sort_by(|left, right| {
                left.y0
                    .total_cmp(&right.y0)
                    .then(left.x0.total_cmp(&right.x0))
            });
            assert_eq!(cards.len(), 2);
            for expected in [
                "Next · Inspect the current result",
                "Waiting on · Review evidence is missing",
            ] {
                assert!(
                    tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Label
                            && node.value() == Some(expected)
                    }),
                    "Missing next step or blocker at {width}px: {expected}"
                );
            }
            for bounds in &cards {
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= f64::from(width),
                    "Card must stay within {width}px: {bounds:?}"
                );
            }
            assert!(tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("A task without a recorded identity")
                    && node.is_disabled()
            }));
            let _ = frame(key(egui::Key::Tab));
            assert_eq!(frame(key(egui::Key::Enter)).1, Some(values[0].clone()));
            let _ = frame(key(egui::Key::Tab));
            assert_eq!(frame(key(egui::Key::Enter)).1, Some(values[1].clone()));
            let position = egui::pos2((cards[1].x1 - 5.0) as f32, (cards[1].y1 - 5.0) as f32);
            let mut selected = None;
            for pressed in [true, false] {
                selected = frame(vec![
                    egui::Event::PointerMoved(position),
                    egui::Event::PointerButton {
                        pos: position,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ])
                .1
                .or(selected);
            }
            assert_eq!(
                selected,
                Some(values[1].clone()),
                "Padding must select the exact second record, not another task with the same goal"
            );
        }
    }

    #[test]
    fn task_analytics_link_opens_scoped_analytics_and_preserves_task_draft() {
        use eframe::egui;
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-task-analytics-test-installation".into();
        app.locale = crate::settings::Locale::Czech;
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.goal = "Unfinished task".into();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(&mut app, vec![]);
        let output = frame(&mut app, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        assert!(update.nodes.iter().any(|(_, node)| {
            node.label().or_else(|| node.value()) == Some("Analytika endpointů")
        }));
        assert!(
            update.nodes.iter().any(|(_, node)| {
                node.label().or_else(|| node.value()) == Some("Hledat úlohy")
            }),
            "Accessible text: {:?}",
            update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect::<Vec<_>>()
        );
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Goal, keyword or task ID…"),
            "Cíl, klíčové slovo nebo ID úlohy…"
        );
        assert_eq!(
            super::translations::text(
                crate::settings::Locale::Czech,
                "Review request and tool performance"
            ),
            "Zkontrolovat požadavek a výkon nástroje"
        );
        let bounds = update
            .nodes
            .into_iter()
            .find_map(|(_, node)| {
                (node.label() == Some("Analytika endpointů"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("task analytics action must be visible");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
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
        assert_eq!(app.current(), "Endpoint analytics");
        assert_eq!(app.repo, "/repo");
        assert!(app.navigate_to(
            crate::view_destination("Tasks").unwrap().0,
            crate::view_destination("Tasks").unwrap().1,
            false
        ));
        assert_eq!(app.goal, "Unfinished task");
    }

    #[test]
    fn task_search_shortcut_and_enter_reload_the_first_page_without_touching_a_draft() {
        use eframe::egui;
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-task-search-test-installation".into();
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.task_query = "parser".into();
        app.task_status = "active".into();
        app.task_limit = 25;
        app.task_offset = 75;
        app.task_back = vec![0, 25, 50];
        app.goal = "Keep this unfinished task".into();
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::F,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::COMMAND,
            }],
        );
        assert_eq!(
            ctx.memory(|memory| memory.focused()),
            Some(egui::Id::unique((
                "task_inventory_search",
                app.scope_id,
                "Tasks"
            )))
        );
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::Enter,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert_eq!(app.task_offset, 0);
        assert!(app.task_back.is_empty());
        assert_eq!(app.task_query, "parser");
        assert_eq!(app.task_status, "active");
        assert_eq!(app.task_limit, 25);
        assert_eq!(app.goal, "Keep this unfinished task");
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Tasks");
    }

    #[test]
    fn in_flight_task_search_keeps_query_state_size_and_page_with_the_matching_inventory() {
        use eframe::egui;
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo/exact".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.scope_id = 7;
        app.view_id = 11;
        app.task_query = "parser".into();
        app.task_status = "active".into();
        app.task_limit = 25;
        app.task_offset = 25;
        app.task_back = vec![0];
        app.snapshot_view = "Tasks".into();
        let inventory = json!({"success":true, "tasks":[{"task_id":"task_original","goal":"Review parser"}],
            "has_more":true,"next_offset":50});
        app.snapshot = Some(inventory.clone());
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1000.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.tasks(ui, &ctx),
            )
        };
        let _ = frame(&mut app, vec![]);
        let _ = frame(
            &mut app,
            vec![egui::Event::Key {
                key: egui::Key::F,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::COMMAND,
            }],
        );
        let payload = crate::request(
            "task_page",
            json!({
                "root":app.repo, "query":app.task_query,
                "status":app.task_status, "limit":app.task_limit,
                "offset":app.task_offset, "include_counts":false
            }),
        );
        let (key, mutating) = crate::request_operation_key(&payload);
        let (sender, receiver) = mpsc::channel();
        app.next_request_id = 1;
        app.operation_views.insert(1, app.view_id);
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: key.clone(),
            conflict_scope: app.repo.clone(),
            label: "Tasks".into(),
            mutating,
            lifecycle_restart: false,
            receiver,
        });
        assert!(app.task_inventory_loading());
        let output = frame(
            &mut app,
            vec![
                egui::Event::Text("different query".into()),
                egui::Event::Key {
                    key: egui::Key::Enter,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        assert_eq!(
            app.task_query, "parser",
            "An already focused search cannot edit an in-flight query"
        );
        assert_eq!(
            app.task_offset, 25,
            "Input must not reset the in-flight page"
        );
        assert_eq!(
            app.snapshot,
            Some(inventory.clone()),
            "Input must preserve the matching inventory"
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        for label in ["Search", "Previous page", "Next page"] {
            assert!(
                tree.nodes.iter().any(|(_, node)| {
                    node.role() == egui::Role::Button
                        && node.label() == Some(label)
                        && node.is_disabled()
                }),
                "{label} must wait for the current inventory"
            );
        }
        assert!(
            tree.nodes.iter().any(|(_, node)| {
                node.role() == egui::Role::ComboBox
                    && node.value() == Some("Active")
                    && node.is_disabled()
            }),
            "The reported State cannot advance ahead of its request"
        );
        let menu = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::Role::Button && node.label() == Some("More filters")
            })
            .and_then(|(_, node)| node.bounds())
            .expect("Loaded filtering stays available");
        let pos = egui::pos2(
            ((menu.x0 + menu.x1) / 2.0) as f32,
            ((menu.y0 + menu.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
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
        let output = frame(&mut app, vec![]);
        assert!(
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.role() == egui::Role::ComboBox
                        && node.value() == Some("25")
                        && node.is_disabled()
                }),
            "Page size must wait even while the loaded-filter menu is open"
        );
        assert_eq!(app.task_query, "parser");
        assert_eq!(app.task_status, "active");
        assert_eq!(app.task_limit, 25);
        assert_eq!(app.task_offset, 25);
        assert_eq!(app.task_back, [0]);
        assert_eq!(app.snapshot, Some(inventory));
        assert_eq!((app.scope_id, app.view_id), (7, 11));
        assert_eq!(app.repo, "/repo/exact");
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].key, key);
        assert_eq!(app.operations[0].conflict_scope, "/repo/exact");
        assert_eq!(app.next_request_id, 1, "No dropped replacement request");
        let refreshed = json!({"success":true,"tasks":[{"task_id":"task_updated","goal":"Review parser"}],
            "has_more":false});
        sender
            .send(Completed {
                request_id: 1,
                scope_id: 7,
                view_id: 11,
                label: "Tasks".into(),
                result: Ok(refreshed.clone()),
                probe: false,
                live: false,
            })
            .unwrap();
        app.receive();
        assert!(!app.task_inventory_loading());
        assert_eq!(app.snapshot, Some(refreshed));
        let output = frame(&mut app, vec![]);
        assert!(
            output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .any(|(_, node)| {
                    node.role() == egui::Role::ComboBox
                        && node.value() == Some("Active")
                        && !node.is_disabled()
                }),
            "Search controls resume after the matching response"
        );
    }

    #[test]
    fn compact_task_inventory_shows_a_complete_first_card_below_its_controls() {
        use eframe::egui;
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-task-inventory-test-installation".into();
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        app.snapshot_view = "Tasks".into();
        let title = "Review the current workspace";
        let next = "Open the task and inspect its recorded next step";
        app.snapshot = Some(json!({"success":true,"tasks":[
            {"task_id":"task_exact", "goal":title, "status":"active", "owner":"Team", "checkpoint":{"next_action":next}}
        ]}));
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 500.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        let _ = frame(&mut app);
        let output = frame(&mut app);
        let tree = output.platform_output.accesskit_update.as_ref().unwrap();
        let bounds = tree
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(title)
            })
            .and_then(|(_, node)| node.bounds())
            .expect("The first task card is reachable");
        assert!(
            bounds.x1 <= 800.0 && bounds.y1 <= 444.0,
            "The first task must fit with its actions at 800×500: {bounds:?}"
        );
        let text = format!("Next · {next}");
        let painted = output
            .shapes
            .iter()
            .find_map(|clipped| {
                if let egui::Shape::Text(shape) = &clipped.shape {
                    if shape.galley.job.text == text {
                        return Some((
                            clipped.clip_rect,
                            shape.galley.rect.translate(shape.pos.to_vec2()),
                        ));
                    }
                }
                None
            })
            .expect("Next step is painted in the first viewport");
        assert!(
            painted.0.contains_rect(painted.1),
            "Next step is fully inside its clip: {painted:?}"
        );
    }

    #[test]
    fn new_task_action_precedes_filters_and_opens_a_full_editor_without_losing_the_draft() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = crate::view_destination("Tasks").unwrap();
        let ctx = eframe::egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                eframe::egui::RawInput {
                    screen_rect: Some(eframe::egui::Rect::from_min_size(
                        eframe::egui::Pos2::ZERO,
                        eframe::egui::vec2(800.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    ui.set_width(520.0);
                    if app.shell.expanded_actions {
                        app.tasks(ui, &ctx);
                    } else {
                        eframe::egui::ScrollArea::vertical()
                            .max_height(180.0)
                            .show(ui, |ui| app.tasks(ui, &ctx));
                    }
                },
            )
        };
        let click = |app: &mut Desktop, label: &str| {
            let _ = frame(app, vec![]);
            let output = frame(app, vec![]);
            let bounds = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.role() == eframe::egui::accesskit::Role::Button
                        && node.label() == Some(label)
                })
                .and_then(|(_, node)| node.bounds())
                .unwrap_or_else(|| panic!("Missing {label}"));
            if label == "New task" {
                assert!(
                    bounds.y1 < 70.0,
                    "Primary action must be above the filters: {bounds:?}"
                );
            }
            let pos = eframe::egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            for pressed in [true, false] {
                let _ = frame(
                    app,
                    vec![
                        eframe::egui::Event::PointerMoved(pos),
                        eframe::egui::Event::PointerButton {
                            pos,
                            button: eframe::egui::PointerButton::Primary,
                            pressed,
                            modifiers: eframe::egui::Modifiers::NONE,
                        },
                    ],
                );
            }
        };
        click(&mut app, "New task");
        assert!(app.shell.expanded_actions);
        let output = frame(&mut app, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Goal"));
        assert!(!labels.contains(&"Server-side task search"));
        app.goal = "Keep my unfinished goal".into();
        click(&mut app, "Close editor");
        assert!(!app.shell.expanded_actions);
        assert_eq!(app.goal, "Keep my unfinished goal");
        assert!(app.pending.is_none());
        click(&mut app, "Resume task draft");
        assert!(app.shell.expanded_actions);
        assert_eq!(app.goal, "Keep my unfinished goal");
    }

    fn workspace_labels(app: &mut Desktop) -> Vec<String> {
        let ctx = eframe::egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            eframe::egui::RawInput {
                screen_rect: Some(eframe::egui::Rect::from_min_size(
                    eframe::egui::Pos2::ZERO,
                    eframe::egui::vec2(760.0, 1100.0),
                )),
                ..Default::default()
            },
            |ui| assert!(app.render_task_result(ui, &ctx)),
        );
        output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()).map(str::to_owned))
            .collect()
    }

    #[test]
    fn task_event_workspace_keeps_paging_retention_and_recorded_trace_actions() {
        let mut app = workspace_app();
        app.snapshot_view = "Run events".into();
        app.snapshot = Some(json!({"success":true,"next_seq":41,"has_more":true,
            "cursor_reset":true,"gap_ranges":[{"from_seq":20,"to_seq":30}],
            "events":[{"stream_id":"task:task_exact","seq":41,"kind":"task.checkpoint",
                "trace_id":"trace_exact","payload":{"success":true,"message":"Checks passed"}}]}));
        let labels = workspace_labels(&mut app);
        for required in [
            "Run and verification events",
            "Next event page",
            "Checks passed",
            "Open linked trace",
            "Missing sequences 20–30",
            "History completeness is not established; retention metadata is unavailable.",
            "The Hub reset the event cursor to retained history.",
        ] {
            assert!(
                labels.iter().any(|label| label == required),
                "Missing history detail: {required}"
            );
        }
        assert!(!labels.iter().any(|label| label.contains("trace_exact")));
    }

    #[test]
    fn task_verification_workspace_exposes_each_receipt_link_and_preserves_unknown_counts() {
        let mut app = workspace_app();
        app.snapshot_view = "Completion gate".into();
        app.snapshot = Some(
            json!({"success":true,"completion":{"task_id":"task_exact","complete":false,
            "satisfied_criteria":[],"unsatisfied_criteria":[],"stale_criteria":[],"receipts":[
                {"criterion":"Readable contract","passed":true,"trace_id":"trace_a","evidence_type":"test"},
                {"criterion":"Installed runtime","details":{"request_id":"request_b"}}
            ]}}),
        );
        let labels = workspace_labels(&mut app);
        for required in [
            "Completion gate not satisfied",
            "Readable contract",
            "Installed runtime",
            "Passing evidence",
            "Evidence outcome unavailable",
            "Open verification trace",
            "Find verification request",
        ] {
            assert!(
                labels.iter().any(|label| label == required),
                "Missing verification detail: {required}"
            );
        }
        app.snapshot = Some(json!({"success":true,"completion":{"task_id":"task_exact"}}));
        let labels = workspace_labels(&mut app);
        for required in [
            "Verification not reported",
            "Satisfied: —",
            "Missing evidence: —",
            "Stale evidence: —",
            "Verification receipts · details unavailable",
        ] {
            assert!(
                labels.iter().any(|label| label == required),
                "Missing unknown state: {required}"
            );
        }
        assert!(!labels
            .iter()
            .any(|label| label == "Verification receipts (0)"));
    }

    #[test]
    fn repository_memory_writes_require_the_knowledge_workflow() {
        assert!(!memory_record_enabled("repository", "C:\\repo"));
        assert!(!memory_record_enabled("session", "  "));
        assert!(memory_record_enabled("session", "C:\\repo"));
    }

    #[test]
    fn memory_scope_change_advances_the_view_fence_for_pending_reads() {
        let mut app = Desktop::new();
        app.repo = "/repo".into();
        app.memory_scope = "session".into();
        app.memory_scope_id = "session_old".into();
        let request_id = 1;
        let scope_id = app.scope_id;
        let pending_view_id = app.view_id;
        app.next_request_id = request_id;
        app.operation_views.insert(request_id, pending_view_id);
        let (tx, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id,
            scope_id,
            key: "read:memory".into(),
            conflict_scope: app.repo.clone(),
            label: "Memory".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        tx.send(Completed {
            request_id,
            scope_id,
            view_id: pending_view_id,
            label: "Memory".into(),
            result: Ok(json!({"success":true,"records":[{"key":"old scope"}]})),
            probe: false,
            live: false,
        })
        .unwrap();

        app.memory_scope_id = "session_new".into();
        advance_view_epoch(&mut app.view_id);
        app.receive();

        assert!(app.snapshot.is_none());
        assert!(app.background_results.contains_key(&request_id));
        assert!(app.status.contains("previous view"));
    }

    #[test]
    fn task_run_link_uses_the_backend_task_event_stream() {
        assert_eq!(
            task_run_events_request("/repo", "task_alpha", 12),
            json!({"op":"event_page","args":{"root":"/repo","stream":"task:task_alpha","after":12,"history":true}})
        );
    }

    #[test]
    fn event_links_resolve_only_recorded_trace_or_request_fields() {
        let event = json!({
            "kind": "task.failed",
            "payload": {
                "trace_id": "trace_123",
                "request_id": "request_123",
                "error": {"message": "verification command failed"}
            }
        });
        assert_eq!(event_trace_id(&event), Some("trace_123"));
        assert_eq!(event_request_id(&event), Some("request_123"));
        assert_eq!(
            event_result_summary(&event).as_deref(),
            Some("verification command failed")
        );
        assert_eq!(event_trace_id(&json!({"event_id": "evt_123"})), None);
    }

    #[test]
    fn event_summaries_hide_structured_payloads_and_internal_identifiers() {
        assert_eq!(
            safe_event_summary("verification command failed"),
            Some("verification command failed".into())
        );
        assert_eq!(
            safe_event_summary(r#"{"error":"verification failed"}"#),
            None
        );
        assert_eq!(
            safe_event_summary("request failed for request_123abc"),
            None
        );
        assert_eq!(safe_event_summary("trace_id: trace_123abc"), None);
        assert_eq!(
            safe_event_summary("worker failed for 12345678901234567890"),
            None
        );
    }

    #[test]
    fn hiding_an_unsafe_error_does_not_hide_recorded_trace_links() {
        let event = json!({
            "payload": {"success": false, "error": "request_id=request_123abc"},
            "trace_id": "trace_123abc"
        });
        assert_eq!(event_result_summary(&event), None);
        assert_eq!(event_trace_id(&event), Some("trace_123abc"));
        assert_eq!(event["payload"]["success"], false);
    }

    #[test]
    fn plan_binding_uses_selected_plan_and_execution_records() {
        assert_eq!(
            plan_binding_request("/repo", "plan_release", "ship_ui", "task_exec", "rev_1"),
            json!({"op":"plan_bind_task","args":{"root":"/repo","id":"plan_release",
                "task_id":"ship_ui","execution_id":"task_exec","revision":"rev_1","confirmed":true}})
        );
    }

    #[test]
    fn run_event_summary_redacts_inline_credentials_without_losing_navigation() {
        for message in [
            "Authorization: Bearer secret-value",
            "command failed --token secret-value",
            "password=secret-value",
        ] {
            let event = json!({"payload":{"success":false,"message":message,"request_id":"request_recorded"},"trace_id":"trace_recorded"});
            assert_eq!(event_result_summary(&event), None);
            assert_eq!(event_trace_id(&event), Some("trace_recorded"));
            assert_eq!(event_request_id(&event), Some("request_recorded"));
        }
    }

    #[test]
    fn missing_receipt_result_is_unknown_instead_of_failed() {
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({"passed":true})),
            "Passing evidence"
        );
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({"passed":false})),
            "Evidence did not pass"
        );
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({})),
            "Evidence outcome unavailable"
        );
        assert_eq!(
            receipt_outcome(crate::settings::Locale::English, &json!({"passed":"false"})),
            "Evidence outcome unavailable"
        );
    }

    #[test]
    fn incidents_render_their_own_controls_after_navigation_reordering() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = super::super::super::view_destination("Incidents").unwrap();
        let ctx = eframe::egui::Context::default();
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            eframe::egui::RawInput {
                screen_rect: Some(eframe::egui::Rect::from_min_size(
                    eframe::egui::Pos2::ZERO,
                    eframe::egui::vec2(1100.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.tasks(ui, &ctx),
        );
        let update = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = update
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label())
            .collect();
        assert!(
            labels.contains(&"List incidents"),
            "Incident controls must remain reachable after the Work navigation changed"
        );
        assert!(!labels.contains(&"Search tasks"));
        assert!(!labels.contains(&"Create a task"));
    }

    #[test]
    fn vision_capture_help_names_the_browser_extension_and_refresh_action() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        (app.page, app.view) = crate::view_destination("Vision review").unwrap();
        app.snapshot = Some(json!({"success":true,"artifacts":[]}));

        let ctx = egui::Context::default();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 760.0),
                )),
                ..Default::default()
            },
            |ui| app.tasks(ui, &ctx),
        );
        let help = "To review a browser page, open the Browser Bridge extension popup. Review its capture notice and any extra confirmation, then click Capture page. Return here and click Refresh saved captures, or choose a local image below.";
        let shows_text = |expected| {
            output.shapes.iter().any(|clipped| {
                matches!(
                    &clipped.shape,
                    egui::Shape::Text(text) if text.galley.text() == expected
                )
            })
        };
        assert!(shows_text(help));
        assert!(shows_text("Refresh saved captures"));
    }

    #[test]
    fn saved_vision_review_requires_positive_server_readiness_and_exact_bundle_kind() {
        let ready = json!({"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa",
            "kind":"frontend-review-bundle","review_ready":true});
        assert!(super::review_bundle_ready(&ready));
        for invalid in [
            json!({"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa","kind":"frontend-review-bundle"}),
            json!({"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa","kind":"other","review_ready":true}),
            json!({"artifact_id":"arbitrary","kind":"frontend-review-bundle","review_ready":true}),
            json!({"artifact_id":"art_AAAAAAAAAAAAAAAAAAAAAAAA","kind":"frontend-review-bundle","review_ready":true}),
        ] {
            assert!(!super::review_bundle_ready(&invalid));
        }
    }

    #[test]
    fn saved_vision_review_uses_only_the_server_next_cursor() {
        let cursor = json!({"created_at":1234,"artifact_id":"art_aaaaaaaaaaaaaaaaaaaaaaaa"});
        let first = super::vision_artifact_list_request(None);
        assert_eq!(first["op"], "vision_artifact_list");
        assert!(first["args"].get("cursor").is_none());
        let next = super::vision_artifact_list_request(Some(cursor.clone()));
        assert_eq!(next["args"]["cursor"], cursor);
    }

    #[test]
    fn saved_vision_listing_is_read_only_and_result_labels_match_the_view() {
        let listing = crate::request(
            "vision_artifact_list",
            json!({"kind":"frontend-review-bundle"}),
        );
        assert!(!crate::request_operation_key(&listing).1);
        assert_eq!(
            crate::operation_result_label(
                crate::settings::Locale::English,
                Some("vision_artifact_list"),
                "Vision review".into()
            ),
            "Vision captures"
        );
        assert_eq!(
            crate::operation_result_label(
                crate::settings::Locale::English,
                Some("vision_bundle_review"),
                "Send bundle".into()
            ),
            "Vision review"
        );
    }
}
