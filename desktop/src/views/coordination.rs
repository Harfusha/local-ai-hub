use super::super::*;

impl Desktop {
    pub(super) fn coordination(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Semaphores" {
            let label = ui.label("Semaphore name");
            ui.text_edit_singleline(&mut self.semaphore)
                .labelled_by(label.id);
            let label = ui.label("Exact owner ID");
            ui.text_edit_singleline(&mut self.lease_owner)
                .labelled_by(label.id);
            let label = ui.label("Lease ID (release only)");
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            ui.label("Capacity (slots, 1–100)");
            ui.add(egui::DragValue::new(&mut self.capacity).range(1..=100));
            ui.label("Lease TTL (seconds, 1–3600)");
            ui.add(egui::DragValue::new(&mut self.semaphore_ttl_seconds).range(1..=3600));
            ui.label("Wait timeout (seconds, 0–600)");
            ui.add(egui::DragValue::new(&mut self.semaphore_timeout).range(0..=600));
            ui.horizontal(|ui| {
                for (title, op) in [
                    ("Acquire", "semaphore_acquire"),
                    ("Release", "semaphore_release"),
                ] {
                    if ui.button(title).clicked() {
                        let payload = if op == "semaphore_acquire" {
                            semaphore_acquire_request(
                                &self.semaphore,
                                &self.lease_owner,
                                self.capacity,
                                self.semaphore_ttl_seconds,
                                self.semaphore_timeout,
                            )
                        } else {
                            request(
                                op,
                                json!({"name": self.semaphore, "id": self.entity,
                                "owner": self.lease_owner, "confirmed": true}),
                            )
                        };
                        self.confirm(title, payload);
                    }
                }
            });
            return;
        }
        if self.current() == "File leases" {
            let label = ui.label("Lease ID");
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            let label = ui.label("Exact writer owner");
            ui.text_edit_singleline(&mut self.lease_owner)
                .labelled_by(label.id);
            if ui
                .add_enabled(
                    !self.repo.is_empty()
                        && !self.entity.is_empty()
                        && !self.lease_owner.is_empty(),
                    egui::Button::new("Release lease"),
                )
                .clicked()
            {
                self.confirm(
                    "Release observed file lease",
                    request(
                        "lease_release",
                        json!({"root": self.repo,
                    "id": self.entity, "owner": self.lease_owner, "confirmed": true}),
                    ),
                );
            }
            return;
        }
        if self.current() == "Worktrees" {
            self.worktrees(ui);
            return;
        }
        if self.current() == "Session briefing" {
            ui.small(
                "Repository-scoped summary of plans, board and active tasks. Use Load / refresh.",
            );
            return;
        }
        ui.small(format!(
            "Plan scope: {}",
            if self.repo.trim().is_empty() {
                "select a repository root"
            } else {
                self.repo.trim()
            }
        ));
        ui.horizontal_wrapped(|ui| {
            let label = ui.label("Server-side search");
            ui.text_edit_singleline(&mut self.plan_query)
                .labelled_by(label.id);
            if self.current() == "Plans" {
                egui::ComboBox::from_label("Plan lifecycle")
                    .selected_text(if self.plan_lifecycle.is_empty() {
                        "All lifecycles"
                    } else {
                        &self.plan_lifecycle
                    })
                    .show_ui(ui, |ui| {
                        for lifecycle in [
                            "",
                            "draft",
                            "active",
                            "paused",
                            "completed",
                            "archived",
                            "cancelled",
                        ] {
                            ui.selectable_value(
                                &mut self.plan_lifecycle,
                                lifecycle.into(),
                                if lifecycle.is_empty() {
                                    "All lifecycles"
                                } else {
                                    lifecycle
                                },
                            );
                        }
                    });
                egui::ComboBox::from_label("Plan limit")
                    .selected_text(format!("{} plans", self.plan_limit))
                    .show_ui(ui, |ui| {
                        for limit in [25, 100, 250] {
                            ui.selectable_value(
                                &mut self.plan_limit,
                                limit,
                                format!("{limit} plans"),
                            );
                        }
                    });
            } else {
                ui.label(if self.board_plan_filter.is_empty() {
                    "Board shows tasks from all non-archived, non-cancelled plans."
                } else {
                    "Board is filtered to the plan selected from the Plans list."
                });
                if !self.board_plan_filter.is_empty() && ui.button("Show all plans").clicked() {
                    self.board_plan_filter.clear();
                    self.clear_response();
                    self.refresh(ctx);
                }
            }
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty(),
                    egui::Button::new("Apply plan filters"),
                )
                .clicked()
            {
                self.clear_response();
                self.refresh(ctx);
            }
        });
        ui.small(if self.entity.is_empty() {
            "Select a plan row above."
        } else {
            "Plan selected from the list."
        });
        ui.small(if self.plan_task.is_empty() {
            "Select a task card on the Plan board to edit or bind it."
        } else {
            "Plan task selected from the board."
        });
        ui.small(if self.revision.is_empty() {
            "Load the selected plan/task to inspect its current revision."
        } else {
            "Current plan revision loaded."
        });
        if self.current() == "Plans"
            && ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new("Open selected plan board"),
                )
                .clicked()
        {
            self.board_plan_filter = self.entity.clone();
            if let Some((page, view)) = view_destination("Plan board") {
                self.navigate(page, view);
                self.refresh(ctx);
            }
        }
        if ui
            .add_enabled(
                !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                egui::Button::new("Load selected plan / task"),
            )
            .clicked()
        {
            self.plan_draft = None;
            self.revision.clear();
            self.submit(
                ctx,
                "Plan detail".into(),
                request("plan_detail", json!({"root": self.repo, "id": self.entity})),
            );
        }
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new("Validate plan"),
                )
                .clicked()
            {
                self.submit(
                    ctx,
                    "Plan validation".into(),
                    request(
                        "plan_validate",
                        json!({"root": self.repo, "id": self.entity}),
                    ),
                );
            }
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty()
                        && !self.entity.trim().is_empty()
                        && !self.revision.is_empty(),
                    egui::Button::new("Archive plan"),
                )
                .clicked()
            {
                self.confirm(
                    "Archive plan",
                    request(
                        "plan_archive",
                        json!({"root": self.repo,
                    "id": self.entity, "revision": self.revision, "confirmed": true}),
                    ),
                );
            }
        });
        ui.collapsing("Bind existing execution task", |ui| {
            ui.small("Select an execution task from the repository Tasks list. The server checks its persisted session and matching acceptance criteria before binding.");
            let ready = self.plan_draft.as_ref().is_some_and(|draft|
                !draft.task_id.is_empty() && draft.matches(&self.entity, &self.plan_task, &self.revision));
            let mut choose_task = false;
            if ui.add_enabled(ready && !self.repo.trim().is_empty() && self.can_navigate(), egui::Button::new("Choose execution task from Tasks")).clicked() {
                choose_task = true;
            }
            if choose_task {
                if let Some((page, view)) = view_destination("Tasks") {
                    self.navigate(page, view);
                    self.entity.clear();
                    self.refresh(ctx);
                }
            }
        });
        let mut edit_request = None;
        if let Some(draft) = self
            .plan_draft
            .as_mut()
            .filter(|d| d.matches(&self.entity, &self.plan_task, &self.revision))
        {
            ui.collapsing("Edit observed plan fields", |ui| {
                draft.render(ui);
                let changes = draft.patch();
                let title = if draft.task_id.is_empty() {
                    "Update plan"
                } else {
                    "Edit plan task"
                };
                if ui
                    .add_enabled(
                        !self.repo.trim().is_empty() && !changes.is_empty(),
                        egui::Button::new(title),
                    )
                    .clicked()
                {
                    let op = if draft.task_id.is_empty() {
                        "plan_update"
                    } else {
                        "plan_task_edit"
                    };
                    let mut args = changes;
                    args.insert("root".into(), json!(self.repo));
                    args.insert("id".into(), json!(draft.plan_id));
                    args.insert("task_id".into(), json!(draft.task_id));
                    args.insert("revision".into(), json!(draft.revision));
                    args.insert("confirmed".into(), json!(true));
                    edit_request = Some((title, request(op, Value::Object(args))));
                }
            });
        }
        if let Some((title, payload)) = edit_request {
            self.confirm(title, payload);
        }
        ui.collapsing("Create new plan or task", |ui| {
            let label = ui.label("New title");
            ui.text_edit_singleline(&mut self.plan_title).labelled_by(label.id);
            let label = ui.label("Description");
            ui.text_edit_multiline(&mut self.description).labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(!self.repo.trim().is_empty() && !self.plan_title.trim().is_empty(), egui::Button::new("Create plan")).clicked() {
                    self.confirm("Create plan", request("plan_create", json!({"root": self.repo,
                        "id": self.entity, "title": self.plan_title, "description": self.description, "confirmed": true})));
                }
            });
            ui.small("Adding a plan task requires a caller-supplied task ID; the backend has no ID-free creation route.");
        });
        if ui
            .add_enabled(
                !self.repo.trim().is_empty()
                    && !self.plan_task.trim().is_empty()
                    && !self.revision.is_empty(),
                egui::Button::new("Delete plan task"),
            )
            .clicked()
        {
            self.confirm("Delete plan task", request("plan_task_delete", json!({"root": self.repo,
                "id": self.entity, "revision": self.revision, "task_id": self.plan_task, "confirmed": true})));
        }
        ui.horizontal_wrapped(|ui| {
            egui::ComboBox::from_label("Plan move")
                .selected_text(&self.plan_status)
                .show_ui(ui, |ui| {
                    for status in ["planned", "ready", "in_progress", "blocked"] {
                        ui.selectable_value(&mut self.plan_status, status.into(), status);
                    }
                });
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty()
                        && !self.plan_task.trim().is_empty()
                        && !self.revision.is_empty(),
                    egui::Button::new("Move task"),
                )
                .clicked()
            {
                self.confirm(
                    "Move plan task",
                    request(
                        "plan_task_move",
                        json!({
                    "root": self.repo, "id": self.entity, "task_id": self.plan_task,
                    "revision": self.revision, "status": self.plan_status, "confirmed": true}),
                    ),
                );
            }
        });
    }
}

#[cfg(test)]
mod plan_navigation_tests {
    use super::super::super::view_destination;

    #[test]
    fn selected_plan_has_an_existing_board_destination() {
        assert!(view_destination("Plan board").is_some());
    }
}
