use super::super::*;
use crate::drafts::NewPlanItem;

#[path = "i18n/coordination.rs"]
mod translations;

fn lifecycle_label(value: &str) -> &'static str {
    match value {
        "draft" => "Draft",
        "active" => "Active",
        "paused" => "Paused",
        "completed" => "Completed",
        "archived" => "Archived",
        "cancelled" => "Cancelled",
        _ => "Unknown lifecycle",
    }
}

fn plan_status_label(value: &str) -> &'static str {
    match value {
        "planned" => "Planned",
        "ready" => "Ready",
        "in_progress" => "In progress",
        "blocked" => "Blocked",
        _ => "Unknown status",
    }
}

fn plan_task_context(draft: &PlanDraft, locale: crate::settings::Locale) -> String {
    let title = draft.display_title(locale);
    if draft.plan_title.is_empty() {
        title.to_owned()
    } else {
        format!("{} {title}", translations::text(locale, "In"))
    }
}

fn new_plan_identity(prefix: &str) -> String {
    static NEXT_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let timestamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let sequence = NEXT_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    format!("{prefix}_desktop_{timestamp:x}_{sequence:x}")
}

fn create_plan_request(root: &str, id: &str, form: &NewPlanItem) -> Value {
    request(
        "plan_create",
        json!({"root": root, "id": id,
        "title": form.title.trim(), "description": form.description, "confirmed": true}),
    )
}

fn add_plan_task_request(
    root: &str,
    plan_id: &str,
    revision: &str,
    id: &str,
    form: &NewPlanItem,
) -> Value {
    request(
        "plan_task_create",
        json!({"root": root, "id": plan_id,
        "revision": revision, "task_id": id, "title": form.title.trim(),
        "description": form.description, "criteria": form.criteria, "confirmed": true}),
    )
}

impl NewPlanItem {
    fn render(&mut self, ui: &mut egui::Ui, task: bool, locale: crate::settings::Locale) {
        let label = ui.label(translations::text(
            locale,
            if task { "Task title" } else { "Plan title" },
        ));
        ui.add(
            egui::TextEdit::singleline(&mut self.title)
                .hint_text(if task {
                    translations::text(locale, "What needs to be delivered?")
                } else {
                    translations::text(locale, "What outcome are you planning?")
                })
                .char_limit(if task { 240 } else { 160 })
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
        let label = ui.label(translations::text(locale, "Description"));
        ui.add(
            egui::TextEdit::multiline(&mut self.description)
                .char_limit(16_000)
                .desired_rows(3)
                .desired_width(f32::INFINITY),
        )
        .labelled_by(label.id);
        if task {
            let label = ui.label(translations::text(
                locale,
                "Acceptance criteria · evidence type and result",
            ));
            ui.add(
                egui::TextEdit::multiline(&mut self.criteria)
                    .char_limit(16_000)
                    .desired_rows(3)
                    .hint_text(translations::text(
                        locale,
                        "source_review: Review the implementation\ntest: Targeted tests pass",
                    ))
                    .desired_width(f32::INFINITY),
            )
            .labelled_by(label.id);
            ui.small(translations::text(locale, "Use source_review:, test:, or benchmark: on each line to prepare the task for verified execution."));
        }
    }
}

impl Desktop {
    pub(crate) fn plan_review_action(&mut self, ui: &mut egui::Ui) {
        if !matches!(self.current(), "Plans" | "Plan board") {
            return;
        }
        let Some(draft) = self
            .plan_draft
            .as_ref()
            .filter(|draft| draft.plan_id == self.entity && draft.task_id == self.plan_task)
        else {
            return;
        };
        let mut changes = draft.patch();
        let enabled = self.can_edit_context()
            && !self.repo.trim().is_empty()
            && !changes.is_empty()
            && !self.revision.is_empty()
            && draft.revision == self.revision
            && draft.validation_error(self.locale).is_none();
        if !ui
            .add_enabled_ui(enabled, |ui| {
                theme::primary_button(ui, translations::text(self.locale, "Review changes"))
            })
            .inner
            .on_disabled_hover_text(translations::text(
                self.locale,
                "Edit a plan or task with a current revision to review its changes.",
            ))
            .clicked()
        {
            return;
        }
        let (title, op) = if draft.task_id.is_empty() {
            (
                translations::text(self.locale, "Update plan"),
                "plan_update",
            )
        } else {
            (
                translations::text(self.locale, "Edit plan task"),
                "plan_task_edit",
            )
        };
        changes.insert("root".into(), json!(self.repo));
        changes.insert("id".into(), json!(draft.plan_id));
        changes.insert("task_id".into(), json!(draft.task_id));
        changes.insert("revision".into(), json!(draft.revision));
        changes.insert("confirmed".into(), json!(true));
        self.confirm(title, request(op, Value::Object(changes)));
    }

    pub(super) fn coordination(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() == "Semaphores" {
            theme::section_heading(
                ui,
                translations::text(self.locale, "Coordinate capacity"),
                translations::text(
                    self.locale,
                    "Inspect or release a recorded lease, or reserve available slots.",
                ),
            );
            let label = ui.label(translations::text(self.locale, "Semaphore name"));
            ui.text_edit_singleline(&mut self.semaphore)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Exact owner ID"));
            ui.text_edit_singleline(&mut self.lease_owner)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Lease ID (release only)"));
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Capacity (slots, 1–100)"));
            ui.add(egui::DragValue::new(&mut self.capacity).range(1..=100))
                .labelled_by(label.id);
            let label = ui.label(translations::text(
                self.locale,
                "Lease TTL (seconds, 1–3600)",
            ));
            ui.add(egui::DragValue::new(&mut self.semaphore_ttl_seconds).range(1..=3600))
                .labelled_by(label.id);
            let label = ui.label(translations::text(
                self.locale,
                "Wait timeout (seconds, 0–600)",
            ));
            ui.add(egui::DragValue::new(&mut self.semaphore_timeout).range(0..=600))
                .labelled_by(label.id);
            ui.horizontal(|ui| {
                for (title, op) in [
                    (
                        translations::text(self.locale, "Acquire"),
                        "semaphore_acquire",
                    ),
                    (
                        translations::text(self.locale, "Release"),
                        "semaphore_release",
                    ),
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
            theme::section_heading(
                ui,
                translations::text(self.locale, "File lease"),
                translations::text(
                    self.locale,
                    "Use the recorded lease and writer to release ownership.",
                ),
            );
            let label = ui.label(translations::text(self.locale, "Lease ID"));
            ui.text_edit_singleline(&mut self.entity)
                .labelled_by(label.id);
            let label = ui.label(translations::text(self.locale, "Exact writer owner"));
            ui.text_edit_singleline(&mut self.lease_owner)
                .labelled_by(label.id);
            if ui
                .add_enabled(
                    !self.repo.is_empty()
                        && !self.entity.is_empty()
                        && !self.lease_owner.is_empty(),
                    egui::Button::new(translations::text(self.locale, "Release lease")),
                )
                .clicked()
            {
                self.confirm(
                    translations::text(self.locale, "Release observed file lease"),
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
            ui.small(translations::text(
                self.locale,
                "Refresh to see this project's plans, active tasks and next steps.",
            ));
            return;
        }
        ui.small(translations::text(self.locale, "Plan scope: {}").replace(
            "{}",
            if self.repo.trim().is_empty() {
                translations::text(self.locale, "select a repository root")
            } else {
                self.repo.trim()
            },
        ));
        ui.horizontal_wrapped(|ui| {
            let plans = self.current() == "Plans";
            let label = ui.label(if plans {
                translations::text(self.locale, "Find plans")
            } else {
                translations::text(self.locale, "Find board items")
            });
            let search = ui
                .add(
                    egui::TextEdit::singleline(&mut self.plan_query).hint_text(if plans {
                        translations::text(self.locale, "Plan title or ID…")
                    } else {
                        translations::text(self.locale, "Plan or task…")
                    }),
                )
                .labelled_by(label.id);
            let submit_search =
                search.lost_focus() && ui.input(|input| input.key_pressed(egui::Key::Enter));
            if plans {
                egui::ComboBox::from_label(translations::text(self.locale, "Plan lifecycle"))
                    .selected_text(if self.plan_lifecycle.is_empty() {
                        translations::text(self.locale, "All lifecycles")
                    } else {
                        translations::text(self.locale, lifecycle_label(&self.plan_lifecycle))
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
                                    translations::text(self.locale, lifecycle_label(lifecycle))
                                },
                            );
                        }
                    });
                egui::ComboBox::from_label(translations::text(self.locale, "Plan limit"))
                    .selected_text(if self.locale == crate::settings::Locale::Czech {
                        format!("{} plánů", self.plan_limit)
                    } else {
                        format!("{} plans", self.plan_limit)
                    })
                    .show_ui(ui, |ui| {
                        for limit in [25, 100, 250] {
                            ui.selectable_value(
                                &mut self.plan_limit,
                                limit,
                                if self.locale == crate::settings::Locale::Czech {
                                    format!("{limit} plánů")
                                } else {
                                    format!("{limit} plans")
                                },
                            );
                        }
                    });
            } else {
                ui.label(if self.board_plan_filter.is_empty() {
                    translations::text(self.locale, "Showing all current plans.")
                } else {
                    translations::text(self.locale, "Showing the selected plan.")
                });
                if !self.board_plan_filter.is_empty()
                    && ui
                        .button(translations::text(self.locale, "Show all plans"))
                        .clicked()
                {
                    self.board_plan_filter.clear();
                    self.clear_response();
                    self.refresh(ctx);
                }
            }
            let apply = ui
                .add_enabled(
                    !self.repo.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Apply plan filters")),
                )
                .clicked();
            if !self.repo.trim().is_empty() && (apply || submit_search) {
                if plans {
                    self.plan_offset = 0;
                    self.plan_page_offsets = vec![0];
                }
                self.clear_response();
                self.refresh(ctx);
            }
        });
        if self.current() == "Plans" {
            let snapshot = self
                .snapshot
                .as_ref()
                .filter(|snapshot| self.snapshot_view == "Plans" && snapshot["success"] == true);
            if let Some(snapshot) = snapshot {
                let offset = snapshot["offset"].as_i64().filter(|offset| *offset >= 0);
                let count = snapshot["plans"].as_array().map_or(0, Vec::len);
                if let Some(offset) = offset {
                    if count == 0 {
                        ui.small(if self.locale == crate::settings::Locale::Czech {
                            format!("Od pozice {offset} nebyly vráceny žádné plány.")
                        } else {
                            format!("No plans returned at offset {offset}.")
                        });
                    } else if let Ok(count) = i64::try_from(count) {
                        let first = offset.saturating_add(1);
                        let last = offset.saturating_add(count);
                        ui.small(if self.locale == crate::settings::Locale::Czech {
                            format!("Na této stránce byly vráceny plány {first}–{last}.")
                        } else {
                            format!("Plans {first}–{last} returned in this page.")
                        });
                    }
                } else {
                    ui.small(translations::text(
                        self.locale,
                        "Plan position unavailable; refresh before paging.",
                    ));
                }
                match (
                    snapshot["partial"].as_bool(),
                    snapshot["complete"].as_bool(),
                    snapshot["truncated"].as_bool(),
                ) {
                    (Some(true), _, _) | (_, Some(false), _) | (_, _, Some(true)) => {
                        ui.small(translations::text(
                            self.locale,
                            "Partial plan results; the complete matching list is not shown.",
                        ));
                    }
                    (_, Some(true), _) => {
                        ui.small(translations::text(
                            self.locale,
                            "The complete matching plan list was returned.",
                        ));
                    }
                    _ => {
                        ui.small(translations::text(
                            self.locale,
                            "Plan-list completeness was not reported.",
                        ));
                    }
                }

                let current_offset = offset.filter(|offset| {
                    *offset == self.plan_offset
                        && self.plan_query == self.plan_request_query
                        && self.plan_lifecycle == self.plan_request_lifecycle
                        && self.plan_limit == self.plan_request_limit
                });
                let previous_offset = current_offset.and_then(|offset| {
                    (self.plan_page_offsets.last() == Some(&offset)
                        && self.plan_page_offsets.len() > 1)
                        .then(|| self.plan_page_offsets[self.plan_page_offsets.len() - 2])
                });
                let next_offset = current_offset.and_then(|offset| {
                    (snapshot["has_more"] == true)
                        .then(|| snapshot["next_offset"].as_i64())
                        .flatten()
                        .filter(|next| *next > offset && !self.plan_page_offsets.contains(next))
                });
                let mut target = None;
                ui.horizontal(|ui| {
                    if ui
                        .add_enabled(
                            previous_offset.is_some(),
                            egui::Button::new(translations::text(self.locale, "Previous plans")),
                        )
                        .clicked()
                    {
                        target = previous_offset;
                    }
                    if ui
                        .add_enabled(
                            next_offset.is_some(),
                            egui::Button::new(translations::text(self.locale, "Next plans")),
                        )
                        .clicked()
                    {
                        target = next_offset;
                    }
                    if snapshot["has_more"] == true && next_offset.is_none() {
                        ui.small(translations::text(
                            self.locale,
                            "More plans reported, but no usable continuation cursor is available.",
                        ));
                    }
                });
                if let (Some(offset), Some(target)) = (current_offset, target) {
                    if Some(target) == previous_offset {
                        self.plan_page_offsets.pop();
                    } else {
                        if self.plan_page_offsets.last() != Some(&offset) {
                            self.plan_page_offsets.clear();
                            self.plan_page_offsets.push(offset);
                        }
                        self.plan_page_offsets.push(target);
                    }
                    self.plan_offset = target;
                    self.refresh(ctx);
                }
            }
        }
        if let Some(draft) = self
            .plan_draft
            .as_ref()
            .filter(|draft| draft.plan_id == self.entity && draft.task_id == self.plan_task)
        {
            ui.strong(
                draft
                    .edited
                    .get("title")
                    .and_then(Value::as_str)
                    .unwrap_or(translations::text(self.locale, "Selected item")),
            );
            if !draft.task_id.is_empty() {
                ui.small(plan_task_context(draft, self.locale));
            }
        } else {
            ui.small(if self.entity.is_empty() {
                translations::text(
                    self.locale,
                    "Choose a plan or board card to see its details and next actions.",
                )
            } else {
                translations::text(
                    self.locale,
                    "Load the selected item to edit its details and use its current revision.",
                )
            });
        }
        if self.current() == "Plans"
            && ui
                .add_enabled(
                    !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Open selected plan board")),
                )
                .clicked()
        {
            let plan_filter = self.entity.clone();
            if let Some((page, view)) = view_destination("Plan board") {
                if self.navigate(page, view) {
                    self.board_plan_filter = plan_filter;
                    self.refresh(ctx);
                }
            }
        }
        if ui
            .add_enabled(
                !self.repo.trim().is_empty() && !self.entity.trim().is_empty(),
                egui::Button::new(translations::text(self.locale, "Load selected details")),
            )
            .clicked()
        {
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
                    egui::Button::new(translations::text(self.locale, "Validate plan")),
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
                    egui::Button::new(translations::text(self.locale, "Archive plan")),
                )
                .clicked()
            {
                self.confirm(
                    translations::text(self.locale, "Archive plan"),
                    request(
                        "plan_archive",
                        json!({"root": self.repo,
                    "id": self.entity, "revision": self.revision, "confirmed": true}),
                    ),
                );
            }
        });
        if !self.plan_task.is_empty() {
            theme::card(ui).inner_margin(12).show(ui, |ui| {
            theme::section_heading(ui, translations::text(self.locale, "Link an execution task"), translations::text(self.locale, "Connect this plan task to its execution and evidence."));
            ui.small(translations::text(self.locale, "Select an execution task from the repository Tasks list. The server checks its persisted session and matching acceptance criteria before binding."));
            let ready = self.plan_draft.as_ref().is_some_and(|draft|
                !draft.task_id.is_empty() && draft.matches(&self.entity, &self.plan_task, &self.revision)
                    && draft.patch().is_empty());
            if self.plan_draft.as_ref().is_some_and(|draft| !draft.patch().is_empty()) {
                ui.small(translations::text(self.locale, "Save or restore your plan-task edits before linking an execution task."));
            }
            let mut choose_task = false;
            if ui.add_enabled(ready && !self.repo.trim().is_empty() && self.can_navigate(), egui::Button::new(translations::text(self.locale, "Choose execution task from Tasks"))).clicked() {
                choose_task = true;
            }
            if choose_task {
                if let Some(draft) = self.plan_draft.clone() {
                    let root = self.repo.clone();
                    self.choose_plan_execution_task(ctx, &root, self.scope_id, draft);
                }
            }
        });
        }
        if !matches!(self.current(), "Plans" | "Plan board") {
            return;
        }
        if !self.shell.expanded_actions {
            self.plan_review_action(ui);
        }
        let mut discard_and_reload = false;
        if let Some(draft) = self
            .plan_draft
            .as_mut()
            .filter(|d| d.plan_id == self.entity && d.task_id == self.plan_task)
        {
            let current_revision = draft.revision == self.revision && !self.revision.is_empty();
            if self.shell.open_plan_editor {
                ui.scroll_to_cursor(Some(egui::Align::Min));
            }
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                theme::section_heading(ui, translations::text(self.locale, if draft.task_id.is_empty() { "Plan details" } else { "Task details" }),
                    translations::text(self.locale, "Edit the selected item. Your draft is kept while you navigate."));
                if !current_revision {
                    ui.colored_label(ui.visuals().warn_fg_color,
                        translations::text(self.locale, "This draft is preserved, but its saved revision is no longer current. Review or copy your changes before reloading."));
                    if ui.button(translations::text(self.locale, "Discard draft and reload latest")).clicked() { discard_and_reload = true; }
                }
                draft.render(ui, self.locale);
            });
        }
        if discard_and_reload {
            self.plan_draft = None;
            self.revision.clear();
            self.submit(
                ctx,
                "Plan detail".into(),
                request("plan_detail", json!({"root": self.repo, "id": self.entity})),
            );
        }
        let mut new_plan = std::mem::take(&mut self.drafts.new_plan);
        if let Some(value) = self.drafts.created_plan.take() {
            if self.select_plan_target(
                value["plan"]["id"].as_str().unwrap_or(""),
                "",
                value["file_revision"].as_str().unwrap_or(""),
            ) {
                self.plan_draft = PlanDraft::from_response(&value, &self.entity, "");
            }
        }
        let composer_id = egui::Id::unique(("plan_composer", self.scope_id, &self.entity));
        let mut composer = ui
            .data_mut(|data| data.get_temp::<u8>(composer_id))
            .unwrap_or_default();
        if self.drafts.open_new_plan {
            composer = 1;
        }
        if self.drafts.open_new_task {
            composer = 2;
        }
        ui.add_space(10.0);
        ui.horizontal_wrapped(|ui| {
            if ui
                .add(
                    egui::Button::new(translations::text(self.locale, "Create a plan"))
                        .selected(composer == 1),
                )
                .clicked()
            {
                composer = if composer == 1 { 0 } else { 1 };
            }
            if !self.entity.is_empty()
                && ui
                    .add(
                        egui::Button::new(translations::text(
                            self.locale,
                            "Add a task to this plan",
                        ))
                        .selected(composer == 2),
                    )
                    .clicked()
            {
                composer = if composer == 2 { 0 } else { 2 };
            }
            if composer != 0
                && ui
                    .small_button(translations::text(self.locale, "Close editor"))
                    .on_hover_text(translations::text(
                        self.locale,
                        "Keep your draft and return to the plan.",
                    ))
                    .clicked()
            {
                composer = 0;
            }
        });
        ui.data_mut(|data| data.insert_temp(composer_id, composer));
        if composer == 1 {
            theme::card(ui).show(ui, |ui| {
                theme::section_heading(
                    ui,
                    translations::text(self.locale, "New plan"),
                    translations::text(
                        self.locale,
                        "Give the outcome a clear name, then add the work it needs.",
                    ),
                );
                if self.drafts.open_new_plan {
                    ui.scroll_to_cursor(Some(egui::Align::Min));
                }
                new_plan.render(ui, false, self.locale);
                if ui
                    .add_enabled(
                        !self.repo.trim().is_empty()
                            && !new_plan.title.trim().is_empty()
                            && new_plan.title.trim().chars().count() <= 160,
                        egui::Button::new(translations::text(self.locale, "Create plan")),
                    )
                    .clicked()
                {
                    if new_plan.pending_id.is_empty() {
                        new_plan.pending_id = new_plan_identity("plan");
                    }
                    self.confirm(
                        translations::text(self.locale, "Create plan"),
                        create_plan_request(&self.repo, &new_plan.pending_id, &new_plan),
                    );
                }
                if new_plan.is_dirty()
                    && ui
                        .small_button(translations::text(self.locale, "Discard new plan draft"))
                        .clicked()
                {
                    new_plan = NewPlanItem::default();
                }
            });
        }
        self.drafts.open_new_plan = false;
        self.drafts.new_plan = new_plan;
        if !self.entity.is_empty()
            && (self.drafts.new_plan_tasks.len() < 32
                || self.drafts.new_plan_tasks.contains_key(&self.entity))
        {
            let mut task = self
                .drafts
                .new_plan_tasks
                .remove(&self.entity)
                .unwrap_or_default();
            if let Some((plan_id, task_id)) = self.drafts.created_plan_task.take() {
                let selected =
                    self.entity == plan_id && self.select_plan_target(&plan_id, &task_id, "");
                if selected {
                    self.submit(
                        ctx,
                        "Plan detail".into(),
                        request("plan_detail", json!({"root":self.repo,"id":plan_id})),
                    );
                }
            }
            if composer == 2 {
                theme::card(ui).show(ui, |ui| {
                    theme::section_heading(
                        ui,
                        translations::text(self.locale, "New plan task"),
                        translations::text(
                            self.locale,
                            "Describe the deliverable and how to verify it.",
                        ),
                    );
                    if self.drafts.open_new_task {
                        ui.scroll_to_cursor(Some(egui::Align::Min));
                    }
                    task.render(ui, true, self.locale);
                    if self.revision.is_empty() {
                        ui.small(translations::text(
                            self.locale,
                            "Load the plan details first to add a task to its current revision.",
                        ));
                    }
                    if ui
                        .add_enabled(
                            !self.repo.trim().is_empty()
                                && !self.revision.is_empty()
                                && !task.title.trim().is_empty()
                                && task.title.trim().chars().count() <= 240,
                            egui::Button::new(translations::text(self.locale, "Add plan task")),
                        )
                        .clicked()
                    {
                        if task.pending_id.is_empty() {
                            task.pending_id = new_plan_identity("task");
                        }
                        self.confirm(
                            translations::text(self.locale, "Add plan task"),
                            add_plan_task_request(
                                &self.repo,
                                &self.entity,
                                &self.revision,
                                &task.pending_id,
                                &task,
                            ),
                        );
                    }
                    if task.is_dirty()
                        && ui
                            .small_button(translations::text(self.locale, "Discard new task draft"))
                            .clicked()
                    {
                        task = NewPlanItem::default();
                    }
                });
            }
            self.drafts.open_new_task = false;
            if task.is_dirty() || !task.pending_id.is_empty() {
                self.drafts.new_plan_tasks.insert(self.entity.clone(), task);
            }
        } else if !self.entity.is_empty() {
            ui.small(translations::text(
                self.locale,
                "Save or discard one of your retained task drafts before starting another.",
            ));
        }
        if !self.plan_task.is_empty() {
            theme::card(ui).inner_margin(12).show(ui, |ui| {
            theme::section_heading(ui, translations::text(self.locale, "Work status"), translations::text(self.locale, "Update where this task is in the plan."));
            ui.small(translations::text(self.locale, "Completion is verified through the linked execution task and its recorded evidence."));
            ui.horizontal_wrapped(|ui| {
            egui::ComboBox::from_label(translations::text(self.locale, "Move to"))
                .selected_text(translations::text(self.locale, if self.plan_status.is_empty() { "Choose a status…" } else { plan_status_label(&self.plan_status) }))
                .show_ui(ui, |ui| {
                    for status in ["planned", "ready", "in_progress", "blocked"] {
                        ui.selectable_value(&mut self.plan_status, status.into(), translations::text(self.locale, plan_status_label(status)));
                    }
                });
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty()
                        && !self.plan_task.trim().is_empty()
                        && !self.revision.is_empty(),
                    egui::Button::new(translations::text(self.locale, "Move task")),
                )
                .clicked()
            {
                self.confirm(
                    translations::text(self.locale, "Move plan task"),
                    request(
                        "plan_task_move",
                        json!({
                    "root": self.repo, "id": self.entity, "task_id": self.plan_task,
                    "revision": self.revision, "status": self.plan_status, "confirmed": true}),
                    ),
                );
            }
            });
            ui.collapsing(translations::text(self.locale, "Remove this task"), |ui| {
                ui.small(translations::text(self.locale, "Review the selected task before removing it from the plan."));
                if ui.add_enabled(!self.repo.trim().is_empty() && !self.entity.is_empty()
                    && !self.revision.is_empty(), egui::Button::new(translations::text(self.locale, "Delete plan task"))).clicked() {
                    self.confirm(translations::text(self.locale, "Delete plan task"), request("plan_task_delete", json!({"root": self.repo,
                        "id": self.entity, "revision": self.revision, "task_id": self.plan_task, "confirmed": true})));
                }
            });
        });
        }
    }
}

#[cfg(test)]
mod plan_navigation_tests {
    use super::super::super::{egui, view_destination, Desktop, PlanDraft};
    use super::{add_plan_task_request, create_plan_request, new_plan_identity, NewPlanItem};
    use serde_json::json;

    #[test]
    fn missing_plan_title_context_uses_clean_english_and_czech_fallbacks() {
        let draft = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"rev1","plan":{"id":"plan_release",
                "tasks":{"task_ui":{"title":"Polish the UI","description":"Keep work discoverable"}}}}),
            "plan_release",
            "task_ui",
        )
        .unwrap();

        assert_eq!(
            super::plan_task_context(&draft, crate::settings::Locale::English),
            "Selected plan"
        );
        assert_eq!(
            super::plan_task_context(&draft, crate::settings::Locale::Czech),
            "Vybraný plán"
        );
    }

    fn click_plan_link(app: &mut Desktop, ctx: &egui::Context, label: &str, workspace: bool) {
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        if workspace {
                            egui::vec2(800.0, 500.0)
                        } else {
                            egui::vec2(1200.0, 1200.0)
                        },
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    if workspace {
                        ui.set_width(520.0);
                        assert!(app.render_task_result(ui, ctx));
                    } else {
                        app.coordination(ui, ctx);
                    }
                },
            )
        };
        let _ = frame(app, vec![]);
        let output = frame(app, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .find(|(_, node)| {
                node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
            })
            .and_then(|(_, node)| node.bounds())
            .unwrap_or_else(|| panic!("Missing {label}"));
        if workspace {
            assert!(
                bounds.x1 <= 520.0 && bounds.y1 < 200.0,
                "The conditional plan action must wrap inside the compact workspace: {bounds:?}"
            );
        }
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = frame(
                app,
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
    }

    #[test]
    fn plan_review_is_visible_before_the_editor_scrolls() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plan board").unwrap();
        app.entity = "plan_exact".into();
        app.plan_task = "planned_task_exact".into();
        app.revision = "observed_plan_revision".into();
        app.plan_draft = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"observed_plan_revision",
            "plan":{"id":"plan_exact","title":"Desktop release",
                "tasks":{"planned_task_exact":{"title":"Polish the workspace",
                    "description":"Inspect the result in the desktop.",
                    "next_action":"Review the result"}}}}),
            "plan_exact",
            "planned_task_exact",
        );
        app.plan_draft
            .as_mut()
            .unwrap()
            .edited
            .insert("next_action".into(), json!("Confirm desktop result"));
        app.shell.expanded_actions = true;
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let render = |app: &mut Desktop, events| {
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
                |ui| app.render_ui(ui),
            )
        };
        let _ = render(&mut app, vec![]);
        let output = render(&mut app, vec![]);
        let tree = output.platform_output.accesskit_update.unwrap();
        let review = tree
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Review changes"))
                .then_some(node)
            })
            .expect("Review action belongs in the editor toolbar");
        let bounds = review.bounds().unwrap();
        assert!(!review.is_disabled() && bounds.y1 <= 210.0, "{bounds:?}");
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
        let review = app.pending.unwrap();
        assert_eq!(review.label, "Edit plan task");
        assert_eq!(review.payload["args"]["revision"], "observed_plan_revision");
        assert_eq!(
            review.payload["args"]["next_action"],
            "Confirm desktop result"
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn explicit_plan_chooser_keeps_identity_through_readable_task_binding_confirmation() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.install.root = std::path::PathBuf::from("/nonexistent-plan-link-test-installation");
        (app.page, app.view) = view_destination("Plan board").unwrap();
        app.entity = "plan_exact".into();
        app.plan_task = "planned_task_exact".into();
        app.revision = "observed_plan_revision".into();
        app.plan_draft = PlanDraft::from_response(
            &json!({"success":true,"file_revision":"observed_plan_revision",
            "plan":{"id":"plan_exact","title":"Desktop release","description":"Ship the desktop",
                "tasks":{"planned_task_exact":{"title":"Polish the workspace","description":"Complete the interface",
                    "acceptance_criteria":["Use readable results"],
                    "verified_execution":{"version":1,"units":{"Use readable results":{"evidence_type":"source_review"}}}}}}}),
            "plan_exact",
            "planned_task_exact",
        );
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        ctx.memory_mut(|memory| memory.set_everything_is_visible(true));
        click_plan_link(&mut app, &ctx, "Choose execution task from Tasks", false);
        assert_eq!(app.current(), "Tasks");
        assert!(app.plan_draft.as_ref().unwrap().matches(
            "plan_exact",
            "planned_task_exact",
            "observed_plan_revision"
        ));
        assert!(app.entity.is_empty());
        assert_eq!(app.operations[0].label, "Tasks");
        assert!(app.pending.is_none());

        // Supply a recorded selection and successful scoped contract response;
        // this test exercises UI navigation/confirmation, not the Python bridge.
        app.operations.clear();
        app.operation_views.clear();
        app.sync_busy();
        assert!(app.select_task_target("execution_exact"));
        let task = json!({"task_id":"execution_exact","status":"active","context":{"session_id":"session_exact"},
            "contract":{"goal":"Polish the desktop workspace","description":"Complete the interface",
                "acceptance_criteria":["Use readable results"],"non_goals":[],"constraints":[],
                "scope":"task","risk_profile":"normal","slo_profile":{
                    "verified_execution":{"version":1,"units":{"Use readable results":{"evidence_type":"source_review"}}}}},
            "checkpoint":{"state_data":{"contract_revision":1}}});
        assert!(app.load_task_contract(&task));
        app.snapshot = Some(json!({"success":true,"task":task}));
        app.snapshot_view = "Inspect task contract".into();
        click_plan_link(&mut app, &ctx, "Link to plan task", true);
        let pending = app.pending.unwrap();
        assert_eq!(pending.label, "Bind execution task");
        assert_eq!(
            pending.payload,
            json!({"op":"plan_bind_task","args":{"root":"/repo",
            "id":"plan_exact","task_id":"planned_task_exact","execution_id":"execution_exact",
            "revision":"observed_plan_revision","confirmed":true}})
        );
        assert!(
            app.operations.is_empty(),
            "Binding must wait for explicit confirmation"
        );
    }

    #[test]
    fn selected_plan_has_an_existing_board_destination() {
        assert!(view_destination("Plan board").is_some());
    }

    #[test]
    fn selected_plan_fallback_is_localized_in_coordination() {
        assert_eq!(
            super::translations::text(crate::settings::Locale::Czech, "Selected plan"),
            "Vybraný plán"
        );
        assert_eq!(
            super::translations::text(
                crate::settings::Locale::Czech,
                "Save or discard one of your retained task drafts before starting another."
            ),
            "Než začnete další úkol, uložte nebo zahoďte některý ze zachovaných konceptů."
        );
    }

    #[test]
    fn plans_list_follows_server_next_offset_without_losing_selection_or_draft() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.plan_query = "desktop".into();
        app.plan_lifecycle = "active".into();
        app.plan_limit = 25;
        app.plan_request_query = app.plan_query.clone();
        app.plan_request_lifecycle = app.plan_lifecycle.clone();
        app.plan_request_limit = app.plan_limit;
        app.entity = "selected_plan".into();
        let response = json!({"success":true,"file_revision":"revision-a","plan":{
            "id":"selected_plan","title":"Selected plan","description":"","lifecycle":"active"
        }});
        app.plan_draft = PlanDraft::from_response(&response, "selected_plan", "");
        app.plan_draft
            .as_mut()
            .unwrap()
            .edited
            .insert("title".into(), json!("Unsaved title"));
        app.revision = "revision-a".into();
        app.snapshot_view = "Plans".into();
        app.snapshot = Some(json!({
            "success":true,"plans":[{"id":"first_plan"}],"offset":0,"limit":25,
            "has_more":true,"next_offset":13,"partial":true,"complete":false
        }));

        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 1200.0),
                )),
                ..Default::default()
            },
            |ui| app.coordination(ui, &ctx),
        );
        assert!(output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .iter()
            .any(|(_, node)| {
                node.label().or_else(|| node.value())
                    == Some("Partial plan results; the complete matching list is not shown.")
            }));
        click_plan_link(&mut app, &ctx, "Next plans", false);

        assert_eq!(app.plan_offset, 13);
        assert!(app
            .operations
            .iter()
            .any(|operation| operation.label == "Plans"));
        assert_eq!(app.entity, "selected_plan");
        assert_eq!(
            app.plan_draft.as_ref().unwrap().edited["title"],
            "Unsaved title"
        );
    }

    #[test]
    fn plan_composer_can_close_and_reopen_without_losing_the_draft_or_submitting_it() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/repo".into();
        (app.page, app.view) = view_destination("Plans").unwrap();
        app.drafts.new_plan = NewPlanItem {
            title: "Ship the readable workspace".into(),
            description: "Keep this exact unfinished draft.".into(),
            ..Default::default()
        };
        let ctx = egui::Context::default();
        crate::theme::install(&ctx);
        ctx.enable_accesskit();
        click_plan_link(&mut app, &ctx, "Create a plan", false);
        click_plan_link(&mut app, &ctx, "Close editor", false);
        assert_eq!(app.drafts.new_plan.title, "Ship the readable workspace");
        assert_eq!(
            app.drafts.new_plan.description,
            "Keep this exact unfinished draft."
        );
        assert!(app.pending.is_none());
        assert!(app.operations.is_empty());
        click_plan_link(&mut app, &ctx, "Create a plan", false);
        click_plan_link(&mut app, &ctx, "Create plan", false);
        let pending = app
            .pending
            .as_ref()
            .expect("Creation must still be reviewed");
        assert_eq!(pending.payload["args"]["root"], "/repo");
        assert_eq!(
            pending.payload["args"]["title"],
            "Ship the readable workspace"
        );
        assert_eq!(
            pending.payload["args"]["description"],
            "Keep this exact unfinished draft."
        );
        assert!(app.operations.is_empty());
    }

    #[test]
    fn generated_plan_and_task_identities_are_distinct_and_schema_compatible() {
        let mut seen = std::collections::BTreeSet::new();
        for prefix in ["plan", "task"] {
            for _ in 0..100 {
                let id = new_plan_identity(prefix);
                let suffix = id.strip_prefix(&format!("{prefix}_")).unwrap();
                assert!(!suffix.is_empty() && suffix.len() <= 80);
                assert!(suffix.as_bytes()[0].is_ascii_alphanumeric());
                assert!(suffix
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-'));
                assert!(seen.insert(id));
            }
        }
    }

    #[test]
    fn creation_uses_a_new_identity_and_preserves_exact_selected_plan_revision() {
        let form = NewPlanItem {
            title: "  Release the desktop  ".into(),
            description: "Keep every route usable".into(),
            criteria: "Fresh verification passes\nPrimary journeys are accessible".into(),
            pending_id: "task_new".into(),
        };
        assert_eq!(
            create_plan_request("/repo", "plan_new", &form),
            json!({"op":"plan_create","args":{
            "root":"/repo", "id":"plan_new", "title":"Release the desktop", "description":"Keep every route usable", "confirmed":true}})
        );
        assert_eq!(
            add_plan_task_request(
                "/repo",
                "plan_existing",
                "observed_revision",
                "task_new",
                &form
            ),
            json!({"op":"plan_task_create","args":{
            "root":"/repo", "id":"plan_existing", "revision":"observed_revision", "task_id":"task_new",
            "title":"Release the desktop", "description":"Keep every route usable", "criteria":"Fresh verification passes\nPrimary journeys are accessible", "confirmed":true}})
        );
    }
}
