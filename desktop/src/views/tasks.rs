use super::super::*;

fn memory_record_enabled(scope: &str, repository_root: &str) -> bool {
    scope != "repository" && !repository_root.trim().is_empty()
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
        json!({"root": root, "stream": task_event_stream(task_id), "after": after}),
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

fn receipt_outcome(receipt: &Value) -> &'static str {
    match receipt.get("passed").and_then(Value::as_bool) {
        Some(true) => "Passing evidence",
        Some(false) => "Evidence did not pass",
        None => "Evidence outcome unavailable",
    }
}

#[derive(Clone)]
struct TaskContractLists {
    observed_task: Value,
    criteria: Vec<String>,
    non_goals: Vec<String>,
    constraints: Vec<String>,
}

impl TaskContractLists {
    fn from_task(task: &Value) -> Option<Self> {
        let strings = |key: &str| {
            task["contract"][key]
                .as_array()?
                .iter()
                .map(|value| value.as_str().map(str::to_owned))
                .collect::<Option<Vec<_>>>()
        };
        Some(Self {
            observed_task: task.clone(),
            criteria: strings("acceptance_criteria")?,
            non_goals: strings("non_goals")?,
            constraints: strings("constraints")?,
        })
    }

    fn values(&self) -> Value {
        json!({"acceptance_criteria": self.criteria, "non_goals": self.non_goals, "constraints": self.constraints})
    }
}

fn render_contract_entries(
    ui: &mut egui::Ui,
    title: &str,
    item_label: &str,
    items: &mut Vec<String>,
) {
    ui.push_id(title, |ui| {
        ui.strong(title);
        ui.small("Each entry is kept as one item, including any line breaks.");
        let mut remove = None;
        for (index, entry) in items.iter_mut().enumerate() {
            ui.push_id(index, |ui| {
                let label = ui
                    .horizontal_wrapped(|ui| {
                        let label = ui.label(format!("{item_label} {}", index + 1));
                        if ui.small_button("Remove").clicked() {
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
        if ui
            .button(format!("Add {}", item_label.to_lowercase()))
            .clicked()
        {
            items.push(String::new());
        }
    });
}

impl Desktop {
    fn render_task_workflow(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.entity.is_empty() {
            ui.small("Choose a task to review its contract, inspect verification evidence, or change its status.");
            return;
        }
        ui.group(|ui| {
            ui.strong("Selected task");
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(!self.repo.trim().is_empty(), egui::Button::new("Inspect task contract")).clicked() {
                    self.submit(ctx, "Inspect task contract".into(), request("task",
                        json!({"root": self.repo, "id": self.entity, "action": "get"})));
                }
                if ui.add_enabled(!self.repo.trim().is_empty(), egui::Button::new("Check completion receipts")).clicked() {
                    self.submit(ctx, "Completion gate".into(), request("task_gate",
                        json!({"root": self.repo, "id": self.entity})));
                }
            });
            ui.collapsing("Change task status", |ui| {
                let label = ui.label("Reason for this change");
                ui.add(egui::TextEdit::multiline(&mut self.reason).desired_rows(2)
                    .hint_text("Describe what changed and why")
                    .desired_width(f32::INFINITY)).labelled_by(label.id);
                let enabled = !self.repo.trim().is_empty() && !self.reason.trim().is_empty();
                ui.horizontal_wrapped(|ui| {
                    egui::ComboBox::from_label("Move to").selected_text(&self.task_target).show_ui(ui, |ui| {
                        for state in ["active", "verifying", "blocked", "planned", "waiting", "cancelled", "abandoned"] {
                            ui.selectable_value(&mut self.task_target, state.into(), state);
                        }
                    });
                    if ui.add_enabled(enabled, egui::Button::new("Change status")).clicked() {
                        self.confirm("Transition", request("task", json!({"root": self.repo, "id": self.entity,
                            "reason": self.reason, "status": self.task_target, "action": "transition", "confirmed": true})));
                    }
                });
                ui.small("Completion requires the Hub to verify current evidence for every acceptance criterion.");
                ui.horizontal_wrapped(|ui| {
                    for (title, label, action) in [("Complete", "Complete verified task", "complete"), ("Fail", "Mark task as failed", "fail")] {
                        if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                            self.confirm(title, request("task", json!({"root": self.repo, "id": self.entity,
                                "reason": self.reason, "action": action, "confirmed": true})));
                        }
                    }
                });
                if self.reason.trim().is_empty() { ui.small("Enter a reason to enable a status change."); }
            });
        });
        self.render_completion_gate(ui, ctx);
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
        ui.heading("Run and verification events");
        let events = snapshot["events"].as_array().cloned().unwrap_or_default();
        if events.is_empty() {
            ui.label("No retained events for this task stream.");
        }
        for event in events {
            let kind = event["kind"].as_str().unwrap_or("Event");
            let seq = event["seq"].as_u64();
            let outcome = match event["payload"]["success"].as_bool() {
                Some(true) => "Reported success",
                Some(false) => "Reported failure",
                None => "Outcome not reported",
            };
            let trace_id = event_trace_id(&event).map(str::to_owned);
            let request_id = event_request_id(&event).map(str::to_owned);
            let mut open_trace = false;
            let mut open_request = false;
            ui.group(|ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.strong(kind);
                    if let Some(seq) = seq {
                        ui.label(format!("Event {seq}"));
                    }
                    if event["payload"]["success"] == false {
                        ui.colored_label(ui.visuals().error_fg_color, outcome);
                    } else {
                        ui.label(outcome);
                    }
                });
                if let Some(summary) = event_result_summary(&event) {
                    ui.label(summary);
                } else {
                    ui.small("No safe concise summary available; structured or identifier-like content is hidden.");
                }
                ui.horizontal_wrapped(|ui| {
                    if trace_id.is_some()
                        && ui
                            .add_enabled(
                                self.can_navigate(),
                                egui::Button::new("Open linked trace"),
                            )
                            .clicked()
                    {
                        open_trace = true;
                    }
                    if request_id.is_some()
                        && ui
                            .add_enabled(
                                self.can_navigate(),
                                egui::Button::new("Find trace for related request"),
                            )
                            .clicked()
                    {
                        open_request = true;
                    }
                    if trace_id.is_none() && request_id.is_none() {
                        ui.small("No trace or request link is recorded for this event.");
                    }
                });
            });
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
        if let Some(gaps) = snapshot["gap_ranges"]
            .as_array()
            .filter(|gaps| !gaps.is_empty())
        {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                format!("Event history reports {} retention gap(s).", gaps.len()),
            );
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
        ui.heading("Completion verification");
        let (label, color) = match completion["complete"].as_bool() {
            Some(true) => (
                "Completion gate satisfied",
                ui.visuals().strong_text_color(),
            ),
            Some(false) => ("Completion gate not satisfied", ui.visuals().warn_fg_color),
            None => (
                "Completion gate result unavailable",
                ui.visuals().warn_fg_color,
            ),
        };
        ui.colored_label(color, label);
        for (key, title) in [
            ("satisfied_criteria", "Satisfied criteria"),
            ("unsatisfied_criteria", "Unsatisfied criteria"),
            ("stale_criteria", "Stale criteria"),
        ] {
            if let Some(criteria) = completion[key].as_array().filter(|items| !items.is_empty()) {
                egui::CollapsingHeader::new(format!("{title} ({})", criteria.len()))
                    .id_salt(("completion_criteria", key))
                    .default_open(key != "satisfied_criteria")
                    .show(ui, |ui| {
                        for (index, criterion) in
                            criteria.iter().filter_map(Value::as_str).enumerate()
                        {
                            ui.label(format!("{}. {criterion}", index + 1));
                        }
                    });
            }
        }
        let receipts = completion["receipts"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        if !receipts.is_empty() {
            ui.collapsing(
                format!("Verification receipts ({})", receipts.len()),
                |ui| {
                    for receipt in &receipts {
                        ui.label(format!(
                            "{} · {}",
                            receipt_outcome(receipt),
                            receipt["criterion"]
                                .as_str()
                                .unwrap_or("Criterion unavailable"),
                        ));
                    }
                },
            );
        }
        let trace_id = receipts
            .iter()
            .find_map(|receipt| {
                linked_trace(receipt).or_else(|| receipt.get("details").and_then(linked_trace))
            })
            .map(str::to_owned);
        let request_id = receipts
            .iter()
            .find_map(|receipt| {
                records::recovery_request_id(receipt).or_else(|| {
                    receipt
                        .get("details")
                        .and_then(records::recovery_request_id)
                })
            })
            .map(str::to_owned);
        if let Some(trace_id) = trace_id {
            if ui
                .add_enabled(
                    self.can_navigate(),
                    egui::Button::new("Open linked verification trace"),
                )
                .clicked()
            {
                self.open_linked_trace(ctx, trace_id);
            }
        } else if let Some(request_id) = request_id {
            if ui
                .add_enabled(
                    self.can_navigate(),
                    egui::Button::new("Find trace for verification request"),
                )
                .clicked()
            {
                self.open_request_trace_search(ctx, request_id);
            }
        } else if receipts.is_empty() {
            ui.small("No verification receipts were returned. Run the required checks through the execution workflow, then check completion again.");
        } else {
            ui.small("These receipts have no recorded trace or request link.");
        }
    }

    pub(super) fn tasks(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Vision review" {
            ui.small("Raster images are not semantically indexed. Review is opt-in and sends the selected PNG/JPEG to the configured vision route.");
            ui.horizontal(|ui| {
                let label = ui.label("Image file (PNG or JPEG, maximum 8 MiB)");
                ui.text_edit_singleline(&mut self.vision_path)
                    .labelled_by(label.id);
                if ui.button("Browse…").clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter("Images", &["png", "jpg", "jpeg"])
                        .pick_file()
                    {
                        self.vision_path = path.to_string_lossy().into_owned();
                        self.clear_response();
                    }
                }
            });
            let label = ui.label("Review prompt");
            ui.text_edit_multiline(&mut self.prompt)
                .labelled_by(label.id);
            if ui
                .add_enabled(
                    !self.vision_path.trim().is_empty(),
                    egui::Button::new("Inspect image locally"),
                )
                .clicked()
            {
                self.clear_response();
                self.submit(
                    ctx,
                    "Image inspection".into(),
                    request("vision_inspect", json!({"file": self.vision_path})),
                );
            }
            let digest = self
                .snapshot
                .as_ref()
                .filter(|v| {
                    self.snapshot_view == "Image inspection"
                        && v["success"] == true
                        && v["file"].as_str() == Some(self.vision_path.trim())
                })
                .and_then(|v| v["image_sha256"].as_str())
                .filter(|d| d.len() == 64 && d.bytes().all(|b| b.is_ascii_hexdigit()))
                .map(str::to_owned);
            if let Some(ref value) = digest {
                ui.small(format!("Reviewed SHA-256: {value}"));
            } else {
                ui.small("Inspect the selected file before authorizing transmission.");
            }
            if ui
                .add_enabled(
                    digest.is_some() && !self.prompt.trim().is_empty(),
                    egui::Button::new("Run vision review"),
                )
                .clicked()
            {
                if let Some(digest) = digest {
                    self.confirm(
                        "Send inspected image to configured vision route",
                        request(
                            "vision_review",
                            json!({"file": self.vision_path, "image_sha256": digest,
                            "prompt": self.prompt, "confirmed": true}),
                        ),
                    );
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
                        egui::Button::new("Open related request trace"),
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
                egui::ComboBox::from_label("Memory scope")
                    .selected_text(&self.memory_scope)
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
                            ui.selectable_value(&mut self.memory_scope, scope.into(), scope);
                        }
                    });
                egui::ComboBox::from_label("Memory kind")
                    .selected_text(&self.memory_kind)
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
                            ui.selectable_value(&mut self.memory_kind, kind.into(), kind);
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
                let label = ui.label(format!("Exact {} identity", self.memory_scope));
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
                let label = ui.label("Server search");
                let query_changed = ui
                    .text_edit_singleline(&mut self.memory_query)
                    .labelled_by(label.id)
                    .changed();
                let label = ui.label("Exact key");
                let key_changed = ui
                    .text_edit_singleline(&mut self.memory_search_key)
                    .labelled_by(label.id)
                    .changed();
                let previous_status = self.memory_status.clone();
                let previous_limit = self.memory_limit;
                egui::ComboBox::from_label("Memory status")
                    .selected_text(if self.memory_status.is_empty() {
                        "Any status"
                    } else {
                        &self.memory_status
                    })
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
                                if status.is_empty() {
                                    "Any status"
                                } else {
                                    status
                                },
                            );
                        }
                    });
                egui::ComboBox::from_label("Memory limit")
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
                if ui.button("Search memory").clicked() {
                    self.memory_record_id.clear();
                    self.clear_response();
                    self.refresh(ctx);
                }
            });
            let label = ui.label("New memory key");
            ui.text_edit_singleline(&mut self.memory_key)
                .labelled_by(label.id);
            let label = ui.label("New memory value (text or JSON)");
            ui.text_edit_multiline(&mut self.memory_value)
                .labelled_by(label.id);
            if self.memory_scope == "repository" {
                ui.small("Repository facts use the versioned Knowledge preview and save workflow.");
                if ui.button("Open repository Knowledge").clicked() {
                    let (page, view) =
                        view_destination("Knowledge").expect("Knowledge view exists");
                    self.navigate(page, view);
                    self.refresh(ctx);
                }
            }
            if ui
                .add_enabled(
                    memory_record_enabled(&self.memory_scope, &self.repo),
                    egui::Button::new("Record memory"),
                )
                .clicked()
            {
                self.confirm(
                    "Record memory",
                    request("memory_record", self.memory_args("memory_record")),
                );
            }
            let label = ui.label("Exact record ID (select a row or enter the ID)");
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
                .add_enabled(selected, egui::Button::new("Load exact memory record"))
                .clicked()
            {
                self.submit(
                    ctx,
                    "Memory detail".into(),
                    request("memory_get", self.memory_args("memory_get")),
                );
            }
            let label = ui.label("Quarantine reason");
            ui.text_edit_multiline(&mut self.reason)
                .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                let mutable = selected && self.memory_scope != "worktree";
                if ui
                    .add_enabled(
                        mutable && !self.reason.trim().is_empty(),
                        egui::Button::new("Quarantine record"),
                    )
                    .clicked()
                {
                    self.confirm(
                        "Quarantine exact scoped memory record",
                        request("memory_quarantine", self.memory_args("memory_quarantine")),
                    );
                }
                if ui
                    .add_enabled(mutable, egui::Button::new("Delete memory record"))
                    .clicked()
                {
                    self.confirm(
                        "Delete exact scoped memory record",
                        request("memory_delete", self.memory_args("memory_delete")),
                    );
                }
            });
            ui.small("Results are bounded, not an exhaustive inventory. Global scope is shared; select it explicitly. Compaction and global promotion are not authorized by this HTTP endpoint.");
            if self.memory_scope == "worktree" {
                ui.small("Worktree mutations require an independently verified scope and are not supported here.");
            }
            return;
        }
        if self.current() == "Incidents" {
            ui.horizontal_wrapped(|ui| {
                let previous = self.incident_status.clone();
                let previous_limit = self.incident_limit;
                egui::ComboBox::from_label("Incident status")
                    .selected_text(if self.incident_status.is_empty() {
                        "All states"
                    } else {
                        &self.incident_status
                    })
                    .show_ui(ui, |ui| {
                        for status in ["", "unresolved", "resolved", "ignored"] {
                            ui.selectable_value(
                                &mut self.incident_status,
                                status.into(),
                                if status.is_empty() {
                                    "All states"
                                } else {
                                    status
                                },
                            );
                        }
                    });
                egui::ComboBox::from_label("Incident limit")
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
                if ui.button("List incidents").clicked() {
                    self.refresh(ctx);
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label("Search prior failures and lessons");
                ui.text_edit_singleline(&mut self.incident_query)
                    .labelled_by(label.id);
                if ui
                    .add_enabled(
                        !self.incident_query.trim().is_empty(),
                        egui::Button::new("Search negative knowledge"),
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
            ui.collapsing("Record repository incident", |ui| {
                let mut changed = false;
                egui::ComboBox::from_label("Operation")
                    .selected_text(&self.incident_operation_class)
                    .show_ui(ui, |ui| {
                        for operation in ["agent", "command", "tool", "mcp", "verification"] {
                            changed |= ui
                                .selectable_value(
                                    &mut self.incident_operation_class,
                                    operation.into(),
                                    operation,
                                )
                                .changed();
                        }
                    });
                let label = ui.label("Error class");
                changed |= ui
                    .text_edit_singleline(&mut self.incident_error_class)
                    .labelled_by(label.id)
                    .changed();
                let label =
                    ui.label("Redacted failure description (do not include secrets or raw dumps)");
                changed |= ui
                    .text_edit_multiline(&mut self.incident_message)
                    .labelled_by(label.id)
                    .changed();
                let label = ui.label("Root cause");
                changed |= ui
                    .text_edit_multiline(&mut self.incident_root_cause)
                    .labelled_by(label.id)
                    .changed();
                let label = ui.label("Verified fix");
                changed |= ui
                    .text_edit_multiline(&mut self.incident_verified_fix)
                    .labelled_by(label.id)
                    .changed();
                changed |= ui
                    .checkbox(&mut self.incident_resolved, "Resolved")
                    .changed();
                ui.horizontal(|ui| {
                    ui.label("Confidence");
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
                    && (!self.incident_resolved || !self.incident_verified_fix.trim().is_empty());
                if ui
                    .add_enabled(ready, egui::Button::new("Preview incident record"))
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
                    ui.small(format!("Reviewed incident ID: {id}"));
                }
                let writable = preview.is_some_and(|value| value["writable_mode"] == true);
                if ui
                    .add_enabled(
                        writable && preview_digest.is_some() && expected_revision.is_some(),
                        egui::Button::new("Save reviewed incident"),
                    )
                    .clicked()
                {
                    if let (Some(digest), Some(revision)) = (preview_digest, expected_revision) {
                        let operation_id = format!("incident_{}", &digest[..32]);
                        self.confirm(
                            "Save reviewed incident",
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
            });
            ui.small("Search uses a separate server operation and is not constrained by the list status filter. Both results are bounded.");
            if ui.button("Open repository Knowledge").clicked() {
                let (page, view) = view_destination("Knowledge").expect("Knowledge view exists");
                self.navigate(page, view);
                self.refresh(ctx);
            }
            return;
        }
        ui.small(format!(
            "Task scope: {}",
            if self.repo.trim().is_empty() {
                "select a repository root"
            } else {
                self.repo.trim()
            }
        ));
        ui.horizontal_wrapped(|ui| {
            let label = ui.label("Server-side task search");
            let query_changed = ui
                .text_edit_singleline(&mut self.task_query)
                .labelled_by(label.id)
                .changed();
            let previous_status = self.task_status.clone();
            let previous_limit = self.task_limit;
            egui::ComboBox::from_label("Task status filter")
                .selected_text(if self.task_status.is_empty() {
                    "All states"
                } else {
                    &self.task_status
                })
                .show_ui(ui, |ui| {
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
                                "All states"
                            } else {
                                state
                            },
                        );
                    }
                });
            egui::ComboBox::from_label("Task page size")
                .selected_text(format!("{} rows", self.task_limit))
                .show_ui(ui, |ui| {
                    for size in [25, 50, 100, 250] {
                        ui.selectable_value(&mut self.task_limit, size, format!("{size} rows"));
                    }
                });
            if query_changed
                || previous_status != self.task_status
                || previous_limit != self.task_limit
            {
                self.task_offset = 0;
                self.task_back.clear();
                self.clear_response();
            }
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty(),
                    egui::Button::new("Search tasks"),
                )
                .clicked()
            {
                self.task_offset = 0;
                self.task_back.clear();
                self.refresh(ctx);
            }
            let next = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == self.current())
                .filter(|v| v["has_more"] == true)
                .and_then(|v| v["next_offset"].as_i64())
                .filter(|next| *next > self.task_offset);
            if ui
                .add_enabled(
                    !self.task_back.is_empty(),
                    egui::Button::new("Previous page"),
                )
                .clicked()
            {
                self.task_offset = self.task_back.pop().expect("enabled only with history");
                self.clear_response();
                self.refresh(ctx);
            }
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty() && next.is_some() && self.task_back.len() < 500,
                    egui::Button::new("Next page"),
                )
                .clicked()
            {
                self.task_back.push(self.task_offset);
                self.task_offset = next.expect("enabled only with advancing server cursor");
                self.clear_response();
                self.refresh(ctx);
            }
            if self.snapshot_view == self.current()
                && self
                    .snapshot
                    .as_ref()
                    .is_some_and(|v| v["query_truncated"] == true)
            {
                ui.colored_label(
                    ui.visuals().warn_fg_color,
                    "Incomplete bounded search; refine filters.",
                );
            }
            ui.label(format!("Offset {}", self.task_offset));
        });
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
                        draft
                            .original
                            .get("title")
                            .and_then(Value::as_str)
                            .unwrap_or("Plan task")
                            .to_owned(),
                    )
                });
            if let Some((plan_id, plan_task_id, revision, title)) = plan_binding {
                ui.group(|ui| {
                    ui.strong("Selected plan task");
                    ui.label(title);
                    ui.small("Choose an execution task row below. Binding requires a persisted session and matching acceptance criteria.");
                    if ui
                        .add_enabled(
                            !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                            egui::Button::new("Bind selected execution task"),
                        )
                        .clicked()
                    {
                        self.confirm(
                            "Bind execution task",
                            plan_binding_request(
                                &self.repo,
                                &plan_id,
                                &plan_task_id,
                                &self.entity,
                                &revision,
                            ),
                        );
                    }
                    if ui.add_enabled(self.can_navigate(), egui::Button::new("Back to plan task")).clicked() {
                        if let Some((page, view)) = view_destination("Plan board") {
                            self.navigate(page, view);
                            self.entity = plan_id.clone();
                            self.plan_task = plan_task_id.clone();
                            self.board_plan_filter = plan_id.clone();
                            self.revision = revision.clone();
                            self.submit(ctx, "Plan detail".into(), request("plan_detail",
                                json!({"root": self.repo, "id": plan_id})));
                        }
                    }
                });
            }
            if self.current() != "Tasks" {
                return;
            }
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new("Open selected task run history"),
                )
                .clicked()
            {
                let task_id = self.entity.clone();
                if let Some((page, view)) = view_destination("Run history") {
                    self.navigate(page, view);
                    self.clear_response();
                    self.entity = task_id.clone();
                    self.history_cursor = 0;
                    self.submit(
                        ctx,
                        "Run events".into(),
                        task_run_events_request(&self.repo, &task_id, 0),
                    );
                }
            }
        }
        if self.current() == "Run history" {
            ui.label("Choose a task row above. Run history stays repository-scoped.");
            ui.small(if self.entity.is_empty() {
                "No task selected."
            } else {
                "Task selected from the list."
            });
            ui.horizontal_wrapped(|ui| {
                ui.label("After sequence");
                ui.add(egui::DragValue::new(&mut self.history_cursor).range(0..=i64::MAX));
                if ui
                    .add_enabled(
                        !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                        egui::Button::new("Inspect run events"),
                    )
                    .clicked()
                {
                    self.submit(
                        ctx,
                        "Run events".into(),
                        task_run_events_request(&self.repo, &self.entity, self.history_cursor),
                    );
                }
                let next = self
                    .snapshot
                    .as_ref()
                    .filter(|_| self.snapshot_view == "Run events")
                    .and_then(|v| v["next_seq"].as_i64());
                if let Some(next) = next {
                    if ui
                        .add_enabled(
                            next > self.history_cursor,
                            egui::Button::new("Next event page"),
                        )
                        .clicked()
                    {
                        self.history_cursor = next;
                        self.submit(
                            ctx,
                            "Run events".into(),
                            task_run_events_request(&self.repo, &self.entity, self.history_cursor),
                        );
                    }
                }
            });
            self.render_run_events(ui, ctx);
            return;
        }
        self.render_task_workflow(ui, ctx);
        let lists_key = egui::Id::unique((
            "task_contract_entries",
            self.repo.as_str(),
            self.entity.as_str(),
            self.task_contract_revision.as_str(),
        ));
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
        let mut lists = ui
            .data_mut(|data| data.get_temp::<TaskContractLists>(lists_key))
            .or_else(|| observed_task.and_then(TaskContractLists::from_task));
        let revising_contract =
            !self.entity.is_empty() && !self.task_contract_revision.is_empty() && lists.is_some();
        ui.collapsing(if revising_contract { "Edit selected task contract" } else { "Create a task" }, |ui| {
            ui.small(if revising_contract {
                "Review the loaded goal and acceptance criteria. Saving creates a new contract revision and the Hub rechecks its evidence."
            } else {
                "Describe the outcome and the checks that will prove it is complete."
            });
            ui.horizontal_wrapped(|ui| {
                egui::ComboBox::from_label("Contract scope").selected_text(&self.task_scope).show_ui(ui, |ui| {
                    for scope in ["task", "session", "repository", "branch", "worktree", "clone", "global"] { ui.selectable_value(&mut self.task_scope, scope.into(), scope); }
                });
                egui::ComboBox::from_label("Risk profile").selected_text(&self.task_risk).show_ui(ui, |ui| {
                    for risk in ["low", "normal", "high", "critical"] { ui.selectable_value(&mut self.task_risk, risk.into(), risk); }
                });
            });
            let label = ui.label("Goal");
            ui.add(egui::TextEdit::multiline(&mut self.goal).desired_rows(3).desired_width(f32::INFINITY)).labelled_by(label.id);
            if let Some(lists) = lists.as_mut() {
                render_contract_entries(ui, "Acceptance criteria", "Criterion", &mut lists.criteria);
                self.criteria = lists.criteria.join("\n");
            } else {
                let label = ui.label("Acceptance criteria (one per line)");
                ui.add(egui::TextEdit::multiline(&mut self.criteria).desired_rows(4).desired_width(f32::INFINITY)).labelled_by(label.id);
            }
            ui.collapsing("Additional contract fields", |ui| {
                let label = ui.label("Description");
                ui.add(egui::TextEdit::multiline(&mut self.description).desired_rows(3).desired_width(f32::INFINITY)).labelled_by(label.id);
                if let Some(lists) = lists.as_mut() {
                    render_contract_entries(ui, "Non-goals", "Non-goal", &mut lists.non_goals);
                    render_contract_entries(ui, "Constraints", "Constraint", &mut lists.constraints);
                    self.task_non_goals = lists.non_goals.join("\n");
                    self.task_constraints = lists.constraints.join("\n");
                } else {
                    let label = ui.label("Non-goals (one per line)");
                    ui.add(egui::TextEdit::multiline(&mut self.task_non_goals).desired_rows(3)).labelled_by(label.id);
                    let label = ui.label("Constraints (one per line)");
                    ui.add(egui::TextEdit::multiline(&mut self.task_constraints).desired_rows(3)).labelled_by(label.id);
                }
                let label = ui.label("Session ID (optional; required for plan binding)");
                ui.text_edit_singleline(&mut self.task_session).labelled_by(label.id);
                let label = ui.label("SLO profile (optional JSON object)");
                ui.text_edit_multiline(&mut self.task_slo).labelled_by(label.id);
            });
            if revising_contract {
                let label = ui.label("Reason for revising this contract");
                ui.add(egui::TextEdit::singleline(&mut self.reason).desired_width(f32::INFINITY)).labelled_by(label.id);
            }
            if let Some(error) = &self.task_form_error {
                ui.colored_label(ui.visuals().error_fg_color, error);
            }
            if ui.add_enabled(!self.repo.trim().is_empty() && !self.goal.trim().is_empty(), egui::Button::new(if revising_contract { "Create separate task from these fields" } else { "Create task" })).clicked() {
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
                }).and_then(|mut payload| {
                    if let Some(lists) = lists.as_ref() { apply_task_contract_lists(&mut payload, &lists.values())?; }
                    Ok(payload)
                }) {
                    Ok(payload) => {
                        self.task_form_error = None;
                        self.confirm("Create task", payload);
                    }
                    Err(error) => self.task_form_error = Some(error),
                }
            }
            if revising_contract && ui.add_enabled(
                !self.repo.trim().is_empty() && !self.entity.trim().is_empty() && !self.reason.trim().is_empty()
                    && !self.task_contract_revision.trim().is_empty(),
                egui::Button::new("Revise selected task contract"),
            ).clicked() {
                let lists = lists.as_ref().expect("Revision requires the exact observed task draft");
                match task_revision_from_observed(TaskCreateInput {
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
                }, &self.entity, &self.reason, &self.task_contract_revision, &lists.observed_task, &lists.values()) {
                    Ok(payload) => {
                        self.task_form_error = None;
                        self.confirm("Revise selected task contract", payload);
                    }
                    Err(error) => self.task_form_error = Some(error),
                }
            }
        });
        if let Some(lists) = lists {
            ui.data_mut(|data| data.insert_temp(lists_key, lists));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::super::{Completed, Desktop, RunningOperation};
    use super::{
        advance_view_epoch, event_request_id, event_result_summary, event_trace_id,
        memory_record_enabled, plan_binding_request, receipt_outcome, safe_event_summary,
        task_run_events_request,
    };
    use serde_json::json;
    use std::sync::mpsc;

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
            json!({"op":"event_page","args":{"root":"/repo","stream":"task:task_alpha","after":12}})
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
        assert_eq!(receipt_outcome(&json!({"passed":true})), "Passing evidence");
        assert_eq!(
            receipt_outcome(&json!({"passed":false})),
            "Evidence did not pass"
        );
        assert_eq!(receipt_outcome(&json!({})), "Evidence outcome unavailable");
        assert_eq!(
            receipt_outcome(&json!({"passed":"false"})),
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
}
