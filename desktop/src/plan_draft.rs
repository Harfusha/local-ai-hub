use eframe::egui;
use serde_json::{json, Value};

#[path = "i18n/plan_draft.rs"]
mod translations;

#[derive(Clone)]
pub(super) struct PlanDraft {
    pub(super) plan_id: String,
    pub(super) task_id: String,
    pub(super) revision: String,
    pub(super) original: serde_json::Map<String, Value>,
    pub(super) edited: serde_json::Map<String, Value>,
    pub(super) plan_title: String,
    task_choices: Vec<(String, String)>,
    preserved_criteria: Vec<String>,
}
impl PlanDraft {
    pub(super) fn display_title(&self, locale: crate::settings::Locale) -> &str {
        if self.plan_title.is_empty() {
            translations::text(locale, "Selected plan")
        } else {
            &self.plan_title
        }
    }

    pub(super) fn from_response(response: &Value, plan_id: &str, task_id: &str) -> Option<Self> {
        if response["success"] != true || response["plan"]["id"].as_str()? != plan_id {
            return None;
        }
        let revision = response["file_revision"].as_str()?.to_owned();
        let plan = &response["plan"];
        let source = if task_id.is_empty() {
            plan
        } else {
            plan.get("tasks")?.get(task_id)?
        };
        let mut draft = Self::from_record(plan_id, task_id, revision, source)?;
        draft.plan_title = plan["title"]
            .as_str()
            .filter(|title| !title.trim().is_empty())
            .unwrap_or_default()
            .to_owned();
        draft.task_choices = plan["tasks"]
            .as_object()
            .into_iter()
            .flat_map(|tasks| tasks.iter())
            .filter(|(id, _)| id.as_str() != task_id)
            .filter_map(|(id, task)| Some((id.clone(), task["title"].as_str()?.to_owned())))
            .collect();
        Some(draft)
    }

    pub(super) fn acknowledge_save(&self, response: &Value) -> Option<Self> {
        if response["success"] != true || response["outcome_unknown"] == true {
            return None;
        }
        if self.task_id.is_empty() {
            return Self::from_response(response, &self.plan_id, "");
        }
        if response["plan_id"].as_str() != Some(self.plan_id.as_str())
            || response["task_id"].as_str() != Some(self.task_id.as_str())
        {
            return None;
        }
        let mut saved = Self::from_record(
            &self.plan_id,
            &self.task_id,
            response["file_revision"].as_str()?.to_owned(),
            response.get("task")?,
        )?;
        // A task-only edit leaves the enclosing plan metadata intact.
        saved.plan_title.clone_from(&self.plan_title);
        saved.task_choices.clone_from(&self.task_choices);
        Some(saved)
    }

    fn from_record(plan_id: &str, task_id: &str, revision: String, source: &Value) -> Option<Self> {
        if revision.is_empty() {
            return None;
        }
        let mut original = serde_json::Map::new();
        for key in ["title", "description"] {
            original.insert(key.into(), json!(source.get(key)?.as_str()?));
        }
        // Role is optional at both levels. Blank is a placeholder for an
        // omitted role, not a request to delete an existing role.
        if let Some(value) = source.get("accountable_role").and_then(Value::as_str) {
            original.insert("accountable_role".into(), json!(value));
        } else if source.get("accountable_role").is_none() {
            original.insert("accountable_role".into(), json!(""));
        }
        if let Some(spec_refs) = source.get("spec_refs").filter(|value| value.is_array()) {
            if let Ok(serialized) = serde_json::to_string_pretty(spec_refs) {
                original.insert("spec_refs_json".into(), json!(serialized));
            }
        } else if source.get("spec_refs").is_none() {
            original.insert("spec_refs_json".into(), json!("[]"));
        }
        if task_id.is_empty() {
            if let Some(value) = source.get("lifecycle").and_then(Value::as_str) {
                original.insert("lifecycle".into(), json!(value));
            }
            if let Some(value) = source.get("default_target_ref").and_then(Value::as_str) {
                original.insert("default_target_ref".into(), json!(value));
            } else if source.get("default_target_ref").is_some_and(Value::is_null) {
                original.insert("default_target_ref".into(), json!(""));
            }
        } else {
            if let Some(value) = source.get("work_status").and_then(Value::as_str) {
                original.insert("work_status".into(), json!(value));
            }
            original.insert(
                "verified_execution_json".into(),
                json!(source
                    .get("verified_execution")
                    .and_then(|graph| serde_json::to_string_pretty(graph).ok())
                    .unwrap_or_default()),
            );
            for key in ["kind", "work_phase"] {
                if let Some(value) = source.get(key).and_then(Value::as_str) {
                    original.insert(key.into(), json!(value));
                } else if key == "work_phase" && source.get(key).is_none() {
                    original.insert(key.into(), json!(""));
                }
            }
            if let Some(order) = source.get("order").and_then(Value::as_u64) {
                original.insert("order".into(), json!(order.to_string()));
            } else if source.get("order").is_none() {
                original.insert("order".into(), json!(""));
            }
            if let Some(deps) = source.get("depends_on").filter(|v| v.is_array()) {
                if let Ok(serialized) = serde_json::to_string_pretty(deps) {
                    original.insert("depends_on_json".into(), json!(serialized));
                }
            } else if source.get("depends_on").is_none() {
                original.insert("depends_on_json".into(), json!("[]"));
            }
            for key in ["next_action", "blocker"] {
                if let Some(value) = source.get(key).and_then(Value::as_str) {
                    original.insert(key.into(), json!(value));
                } else if source.get(key).is_none_or(Value::is_null) {
                    original.insert(key.into(), json!(""));
                }
            }
            // Multiline criteria cannot round-trip through the one-per-line editor.
            // Keep such criteria untouched instead of flattening them.
            if let Some(items) = source.get("acceptance_criteria").and_then(Value::as_array) {
                let lines: Option<Vec<&str>> = items
                    .iter()
                    .map(|item| {
                        item.as_str().filter(|line| {
                            !line.contains(['\n', '\r']) && line.trim() == *line && !line.is_empty()
                        })
                    })
                    .collect();
                if let Some(lines) = lines {
                    original.insert("criteria".into(), json!(lines.join("\n")));
                }
            }
        }
        Some(Self {
            plan_id: plan_id.into(),
            task_id: task_id.into(),
            revision,
            edited: original.clone(),
            original,
            plan_title: String::new(),
            task_choices: Vec::new(),
            preserved_criteria: source["acceptance_criteria"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect(),
        })
    }
    pub(super) fn matches(&self, plan_id: &str, task_id: &str, revision: &str) -> bool {
        self.plan_id == plan_id && self.task_id == task_id && self.revision == revision
    }
    pub(super) fn execution_graph(&self) -> Option<Value> {
        let graph: Value =
            serde_json::from_str(self.original.get("verified_execution_json")?.as_str()?).ok()?;
        graph.is_object().then_some(graph)
    }
    pub(super) fn acceptance_criteria(&self) -> &[String] {
        &self.preserved_criteria
    }
    pub(super) fn merge_observed(current: Option<Self>, observed: Option<Self>) -> Option<Self> {
        match (current, observed) {
            (Some(current), observed)
                if !current.patch().is_empty()
                    && observed.as_ref().is_none_or(|next| {
                        next.plan_id == current.plan_id && next.task_id == current.task_id
                    }) =>
            {
                Some(current)
            }
            (_, observed) => observed,
        }
    }
    pub(super) fn patch(&self) -> serde_json::Map<String, Value> {
        self.edited
            .iter()
            .filter(|(key, value)| self.original.get(*key) != Some(*value))
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect()
    }
    pub(super) fn validation_error(&self, locale: crate::settings::Locale) -> Option<String> {
        let changes = self.patch();
        if let Some(raw) = changes
            .get("verified_execution_json")
            .and_then(Value::as_str)
        {
            let Ok(Value::Object(graph)) = serde_json::from_str::<Value>(raw) else {
                return Some(translations::text(locale, "Execution graph must be a JSON object. Keep the current graph or supply its complete replacement.").into());
            };
            if graph.get("version") != Some(&json!(1))
                || !graph.get("units").is_some_and(Value::is_object)
            {
                return Some(
                    translations::text(
                        locale,
                        "Execution graph requires version 1 and an explicit units object.",
                    )
                    .into(),
                );
            }
        }
        if changes
            .get("title")
            .and_then(Value::as_str)
            .is_some_and(|title| {
                title.trim().is_empty()
                    || title.chars().count() > if self.task_id.is_empty() { 160 } else { 240 }
            })
        {
            return Some(
                translations::text(
                    locale,
                    "Enter a title within the allowed length before saving.",
                )
                .into(),
            );
        }
        if changes
            .get("accountable_role")
            .and_then(Value::as_str)
            .is_some_and(|role| role.trim().is_empty())
        {
            return Some(translations::text(locale, "An assigned accountable role cannot be cleared. Restore the saved value or enter a role.").into());
        }
        if let Some(raw) = changes.get("order").and_then(Value::as_str) {
            if raw
                .parse::<u64>()
                .ok()
                .is_none_or(|order| order > 1_000_000_000)
            {
                return Some(
                    translations::text(
                        locale,
                        "Task order must be a whole number from 0 to 1,000,000,000.",
                    )
                    .into(),
                );
            }
        }
        for (key, maximum, label) in [
            ("spec_refs_json", 64, "Specification references"),
            ("depends_on_json", 256, "Dependencies"),
        ] {
            if let Some(raw) = changes.get(key).and_then(Value::as_str) {
                let Ok(Value::Array(items)) = serde_json::from_str::<Value>(raw) else {
                    return Some(
                        translations::text(
                            locale,
                            "{label} must be a valid JSON array. Your changes are still here.",
                        )
                        .replace("{label}", translations::text(locale, label)),
                    );
                };
                if items.len() > maximum {
                    return Some(
                        translations::text(
                            locale,
                            "{label} may contain at most {maximum} entries.",
                        )
                        .replace("{label}", translations::text(locale, label))
                        .replace("{maximum}", &maximum.to_string()),
                    );
                }
                if key == "spec_refs_json" && items.iter().any(|item| !valid_spec_reference(item)) {
                    return Some(translations::text(locale, "Each specification needs a repository-relative path and its full Git commit or SHA-256 content revision.").into());
                }
                if key == "depends_on_json" {
                    let mut seen = std::collections::BTreeSet::new();
                    for dependency in items {
                        let Some((plan_id, task_id)) = dependency_pair(&dependency) else {
                            return Some(
                                translations::text(
                                    locale,
                                    "Each dependency must identify one exact plan and task.",
                                )
                                .into(),
                            );
                        };
                        if (plan_id == self.plan_id && task_id == self.task_id)
                            || !seen.insert((plan_id.to_owned(), task_id.to_owned()))
                        {
                            return Some(
                                translations::text(locale, "A task cannot depend on itself or list the same dependency twice.")
                                    .into(),
                            );
                        }
                    }
                }
            }
        }
        None
    }

    fn set_dependency(&mut self, task_id: &str, selected: bool) -> bool {
        if !self.task_choices.iter().any(|(id, _)| id == task_id) {
            return false;
        }
        let Some(raw) = self.edited.get("depends_on_json").and_then(Value::as_str) else {
            return false;
        };
        let Ok(Value::Array(mut dependencies)) = serde_json::from_str::<Value>(raw) else {
            return false;
        };
        if dependencies
            .iter()
            .any(|dependency| dependency_pair(dependency).is_none())
        {
            return false;
        }
        let existing = dependencies.iter().position(|dependency| {
            dependency_pair(dependency) == Some((self.plan_id.as_str(), task_id))
        });
        match (existing, selected) {
            (Some(index), false) => {
                dependencies.remove(index);
            }
            (None, true) if dependencies.len() < 256 => {
                dependencies.push(json!({"plan_id": self.plan_id, "task_id": task_id}));
            }
            _ => return false,
        }
        self.edited.insert(
            "depends_on_json".into(),
            json!(serde_json::to_string_pretty(&dependencies).expect("JSON values serialize")),
        );
        true
    }

    fn render_dependencies(&mut self, ui: &mut egui::Ui, locale: crate::settings::Locale) {
        let dependencies = self
            .edited
            .get("depends_on_json")
            .and_then(Value::as_str)
            .and_then(|raw| serde_json::from_str::<Value>(raw).ok());
        let Some(dependencies) = dependencies
            .as_ref()
            .and_then(Value::as_array)
            .filter(|items| items.iter().all(|item| dependency_pair(item).is_some()))
        else {
            ui.small(translations::text(
                locale,
                "Dependencies need the advanced editor; the saved values are preserved.",
            ));
            return;
        };
        ui.small(translations::text(
            locale,
            "Choose the tasks in this plan that must finish first.",
        ));
        let choices = self.task_choices.clone();
        for (id, title) in choices {
            let mut selected = dependencies.iter().any(|dependency| {
                dependency_pair(dependency) == Some((self.plan_id.as_str(), id.as_str()))
            });
            if ui
                .push_id(&id, |ui| ui.checkbox(&mut selected, title))
                .inner
                .changed()
            {
                self.set_dependency(&id, selected);
            }
        }
        if self.task_choices.is_empty() {
            ui.small(translations::text(
                locale,
                "There are no other tasks in this plan yet.",
            ));
        }
        let outside = dependencies
            .iter()
            .filter(|dependency| {
                dependency["plan_id"].as_str() != Some(self.plan_id.as_str())
                    || !self
                        .task_choices
                        .iter()
                        .any(|(id, _)| dependency["task_id"].as_str() == Some(id.as_str()))
            })
            .count();
        if outside > 0 {
            ui.small(translations::text(locale, "{count} additional dependency link(s) are preserved. Review their exact identities in Advanced fields.").replace("{count}", &outside.to_string()));
        }
    }

    fn render_specifications(&mut self, ui: &mut egui::Ui, locale: crate::settings::Locale) {
        let Some(raw) = self.edited.get("spec_refs_json").and_then(Value::as_str) else {
            return;
        };
        let Ok(Value::Array(mut references)) = serde_json::from_str::<Value>(raw) else {
            ui.small(translations::text(locale, "Use Advanced fields to repair the specification references. Your draft is preserved."));
            return;
        };
        if references
            .iter()
            .any(|reference| !editable_spec_reference(reference))
        {
            ui.small(translations::text(locale, "These references use fields that need the advanced editor. They are preserved unchanged."));
            return;
        }
        ui.small(translations::text(
            locale,
            "Link a specification or implementation plan to the exact version used by this work.",
        ));
        let mut changed = false;
        let mut remove = None;
        for (index, reference) in references.iter_mut().enumerate() {
            ui.push_id(("specification", index), |ui| {
                ui.group(|ui| {
                    let label = ui.label(translations::text(locale, "Repository path"));
                    let path = reference
                        .get("path")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_owned();
                    let mut path = path;
                    if ui
                        .add(
                            egui::TextEdit::singleline(&mut path)
                                .hint_text("docs/superpowers/specs/feature.md")
                                .desired_width(f32::INFINITY),
                        )
                        .labelled_by(label.id)
                        .changed()
                    {
                        reference["path"] = json!(path);
                        changed = true;
                    }
                    let mut kind = reference["revision"]["kind"]
                        .as_str()
                        .unwrap_or("working")
                        .to_owned();
                    let old_kind = kind.clone();
                    egui::ComboBox::from_label(translations::text(locale, "Version source"))
                        .selected_text(if kind == "working" {
                            translations::text(locale, "Working file content")
                        } else {
                            translations::text(locale, "Git commit")
                        })
                        .show_ui(ui, |ui| {
                            ui.selectable_value(
                                &mut kind,
                                "working".into(),
                                translations::text(locale, "Working file content"),
                            );
                            ui.selectable_value(
                                &mut kind,
                                "git_commit".into(),
                                translations::text(locale, "Git commit"),
                            );
                        });
                    if old_kind != kind {
                        reference["revision"] = if kind == "working" {
                            json!({"kind":"working", "content_sha256":""})
                        } else {
                            json!({"kind":"git_commit", "commit":""})
                        };
                        changed = true;
                    }
                    let key = if kind == "working" {
                        "content_sha256"
                    } else {
                        "commit"
                    };
                    let label = ui.label(if kind == "working" {
                        translations::text(locale, "Full content SHA-256")
                    } else {
                        translations::text(locale, "Full Git commit")
                    });
                    let mut revision = reference["revision"][key].as_str().unwrap_or("").to_owned();
                    if ui
                        .add(egui::TextEdit::singleline(&mut revision).desired_width(f32::INFINITY))
                        .labelled_by(label.id)
                        .changed()
                    {
                        reference["revision"][key] = json!(revision);
                        changed = true;
                    }
                    if ui
                        .small_button(translations::text(locale, "Remove reference"))
                        .clicked()
                    {
                        remove = Some(index);
                    }
                });
            });
        }
        if let Some(index) = remove {
            references.remove(index);
            changed = true;
        }
        if ui
            .add_enabled(
                references.len() < 64,
                egui::Button::new(translations::text(locale, "Add specification reference")),
            )
            .clicked()
        {
            references.push(json!({"path":"", "revision":{"kind":"working", "content_sha256":""}}));
            changed = true;
        }
        if changed {
            self.edited.insert(
                "spec_refs_json".into(),
                json!(serde_json::to_string_pretty(&references).expect("JSON values serialize")),
            );
        }
    }
    pub(super) fn render(&mut self, ui: &mut egui::Ui, locale: crate::settings::Locale) {
        for (key, label, multiline) in [
            ("title", "Title", false),
            ("description", "Description", true),
            ("criteria", "Acceptance criteria (one per line)", true),
            ("next_action", "Next action", true),
            ("accountable_role", "Accountable role", false),
            ("blocker", "Blocker", true),
        ] {
            if let Some(Value::String(text)) = self.edited.get_mut(key) {
                let label = ui.label(translations::text(locale, label));
                if multiline {
                    ui.add(
                        egui::TextEdit::multiline(text)
                            .desired_rows(3)
                            .desired_width(f32::INFINITY),
                    )
                    .labelled_by(label.id);
                } else {
                    ui.add(egui::TextEdit::singleline(text).desired_width(f32::INFINITY))
                        .labelled_by(label.id);
                }
            } else if !self.task_id.is_empty() && key == "criteria" {
                ui.strong(translations::text(locale, "Acceptance criteria"));
                for (index, criterion) in self.preserved_criteria.iter().enumerate() {
                    ui.label(format!("{}. {criterion}", index + 1));
                }
                ui.small(translations::text(
                    locale,
                    "These criteria contain formatting that is preserved unchanged by this editor.",
                ));
            }
        }
        if !self.task_id.is_empty() {
            if self.execution_graph().is_some() {
                ui.small(translations::text(locale, "Execution requirements are preserved. Advanced fields let you edit the complete graph with exact criterion names."));
            } else {
                ui.small(translations::text(locale, "To prepare execution, prefix every criterion with source_review:, test:, or benchmark:. The selected evidence types are saved with this plan task."));
            }
        }
        for (key, label, choices) in [
            (
                "lifecycle",
                "Plan lifecycle",
                &["draft", "active", "paused", "cancelled"][..],
            ),
            (
                "kind",
                "Task kind",
                &["code", "documentation", "analysis", "operation"][..],
            ),
            (
                "work_phase",
                "Work phase",
                &["discovery", "implementation", "verification", "integration"][..],
            ),
        ] {
            if let Some(Value::String(value)) = self.edited.get_mut(key) {
                ui.horizontal_wrapped(|ui| {
                    ui.label(translations::text(locale, label));
                    egui::ComboBox::from_id_salt(("draft_choice", key))
                        .selected_text(if value.is_empty() {
                            translations::text(locale, "Not specified")
                        } else {
                            match value.as_str() {
                                "draft" => translations::text(locale, "Draft"),
                                "active" => translations::text(locale, "Active"),
                                "paused" => translations::text(locale, "Paused"),
                                "cancelled" => translations::text(locale, "Cancelled"),
                                "code" => translations::text(locale, "Code"),
                                "documentation" => translations::text(locale, "Documentation"),
                                "analysis" => translations::text(locale, "Analysis"),
                                "operation" => translations::text(locale, "Operation"),
                                "discovery" => translations::text(locale, "Discovery"),
                                "implementation" => translations::text(locale, "Implementation"),
                                "verification" => translations::text(locale, "Verification"),
                                "integration" => translations::text(locale, "Integration"),
                                _ => value.as_str(),
                            }
                        })
                        .show_ui(ui, |ui| {
                            for choice in choices {
                                let label = match *choice {
                                    "draft" => "Draft",
                                    "active" => "Active",
                                    "paused" => "Paused",
                                    "cancelled" => "Cancelled",
                                    "code" => "Code",
                                    "documentation" => "Documentation",
                                    "analysis" => "Analysis",
                                    "operation" => "Operation",
                                    "discovery" => "Discovery",
                                    "implementation" => "Implementation",
                                    "verification" => "Verification",
                                    "integration" => "Integration",
                                    _ => *choice,
                                };
                                ui.selectable_value(
                                    value,
                                    (*choice).to_owned(),
                                    translations::text(locale, label),
                                );
                            }
                        });
                });
            }
        }
        if !self.task_id.is_empty() {
            ui.collapsing(translations::text(locale, "Dependencies"), |ui| {
                self.render_dependencies(ui, locale)
            });
        }
        ui.collapsing(
            translations::text(locale, "Specification references"),
            |ui| self.render_specifications(ui, locale),
        );
        ui.collapsing(translations::text(locale, "Advanced fields"), |ui| {
            for (key, label, multiline) in [
                (
                    "default_target_ref",
                    "Target branch (refs/heads/…; blank clears it)",
                    false,
                ),
                ("order", "Task order (0–1000000000)", false),
                ("depends_on_json", "Exact dependency links (JSON)", true),
                (
                    "verified_execution_json",
                    "Execution graph (JSON; exact criterion names)",
                    true,
                ),
                (
                    "spec_refs_json",
                    "Exact specification references (JSON)",
                    true,
                ),
            ] {
                if let Some(Value::String(text)) = self.edited.get_mut(key) {
                    let label = ui.label(translations::text(locale, label));
                    if multiline {
                        ui.add(
                            egui::TextEdit::multiline(text)
                                .desired_rows(4)
                                .desired_width(f32::INFINITY),
                        )
                        .labelled_by(label.id);
                    } else {
                        ui.add(egui::TextEdit::singleline(text).desired_width(f32::INFINITY))
                            .labelled_by(label.id);
                    }
                }
            }
        });
        if let Some(error) = self.validation_error(locale) {
            ui.colored_label(ui.visuals().error_fg_color, error);
        }
        if !self.patch().is_empty() {
            ui.horizontal_wrapped(|ui| {
                ui.small(translations::text(
                    locale,
                    "Unsaved changes · only edited fields will be saved.",
                ));
                if ui
                    .small_button(translations::text(locale, "Restore saved values"))
                    .clicked()
                {
                    self.edited = self.original.clone();
                }
            });
        }
    }
}

fn dependency_pair(value: &Value) -> Option<(&str, &str)> {
    let object = value.as_object()?;
    if object.len() != 2 {
        return None;
    }
    let plan = object.get("plan_id")?.as_str()?;
    let task = object.get("task_id")?.as_str()?;
    let valid = |value: &str, prefix: &str| {
        value.strip_prefix(prefix).is_some_and(|suffix| {
            !suffix.is_empty()
                && suffix.len() <= 80
                && suffix.as_bytes()[0].is_ascii_alphanumeric()
                && suffix
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-')
        })
    };
    (valid(plan, "plan_") && valid(task, "task_")).then_some((plan, task))
}

fn editable_spec_reference(value: &Value) -> bool {
    let Some(object) = value.as_object() else {
        return false;
    };
    let Some(revision) = object.get("revision").and_then(Value::as_object) else {
        return false;
    };
    let key = match revision.get("kind").and_then(Value::as_str) {
        Some("working") => "content_sha256",
        Some("git_commit") => "commit",
        _ => return false,
    };
    object.len() == 2
        && object.get("path").is_some_and(Value::is_string)
        && revision.len() == 2
        && revision.get(key).is_some_and(Value::is_string)
}

fn valid_spec_reference(value: &Value) -> bool {
    if !editable_spec_reference(value) {
        return false;
    }
    let path = value["path"].as_str().unwrap_or("");
    if path.trim().is_empty()
        || path.starts_with('/')
        || path.contains(['\\', '\0'])
        || path.chars().any(char::is_control)
        || path.split('/').any(|part| matches!(part, "." | ".."))
        || path.as_bytes().get(1) == Some(&b':')
    {
        return false;
    }
    let working = value["revision"]["kind"] == "working";
    let hash = value["revision"][if working { "content_sha256" } else { "commit" }]
        .as_str()
        .unwrap_or("");
    (hash.len() == 64 || (!working && hash.len() == 40))
        && hash
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn observed(revision: &str) -> Value {
        json!({"success":true,"file_revision":revision,"plan":{"id":"plan_release","title":"Desktop release","description":"Finish primary workflows",
            "tasks":{"task_ui":{"title":"Polish the UI","description":"Make work discoverable","acceptance_criteria":["All routes render"],
                "depends_on":[{"plan_id":"plan_external","task_id":"task_check"}], "spec_refs":[]},
                "task_backend":{"title":"Complete the backend","description":"Keep server gates"}}}})
    }

    #[test]
    fn missing_plan_title_is_kept_empty() {
        let mut response = observed("rev1");
        response["plan"].as_object_mut().unwrap().remove("title");
        let draft = PlanDraft::from_response(&response, "plan_release", "task_ui").unwrap();
        assert!(draft.plan_title.is_empty());
        assert_eq!(
            draft.display_title(crate::settings::Locale::English),
            "Selected plan"
        );
        assert_eq!(
            draft.display_title(crate::settings::Locale::Czech),
            "Vybraný plán"
        );
    }

    #[test]
    fn dependency_picker_only_uses_observed_tasks_and_preserves_external_links() {
        let mut draft =
            PlanDraft::from_response(&observed("rev1"), "plan_release", "task_ui").unwrap();
        assert!(!draft.set_dependency("task_ui", true));
        assert!(!draft.set_dependency("task_unobserved", true));
        assert!(draft.set_dependency("task_backend", true));
        assert!(!draft.set_dependency("task_backend", true));
        let dependencies: Value =
            serde_json::from_str(draft.edited["depends_on_json"].as_str().unwrap()).unwrap();
        assert_eq!(
            dependencies,
            json!([{"plan_id":"plan_external","task_id":"task_check"},{"plan_id":"plan_release","task_id":"task_backend"}])
        );
        assert!(draft.set_dependency("task_backend", false));
        let dependencies: Value =
            serde_json::from_str(draft.edited["depends_on_json"].as_str().unwrap()).unwrap();
        assert_eq!(
            dependencies,
            json!([{"plan_id":"plan_external","task_id":"task_check"}])
        );
    }

    #[test]
    fn unknown_dependency_fields_are_preserved_and_cannot_be_silently_dropped() {
        let mut response = observed("rev1");
        response["plan"]["tasks"]["task_ui"]["depends_on"][0]["extra"] = json!("future metadata");
        let mut draft = PlanDraft::from_response(&response, "plan_release", "task_ui").unwrap();
        assert!(!draft.set_dependency("task_backend", true));
        assert!(draft.patch().is_empty());
    }

    #[test]
    fn dirty_plan_draft_survives_failed_reload_and_stale_revision() {
        let mut draft =
            PlanDraft::from_response(&observed("rev1"), "plan_release", "task_ui").unwrap();
        draft
            .edited
            .insert("title".into(), json!("My unsaved title"));
        let draft = PlanDraft::merge_observed(Some(draft), None).unwrap();
        assert_eq!(draft.edited["title"], "My unsaved title");
        let fresh = PlanDraft::from_response(&observed("rev2"), "plan_release", "task_ui");
        let merged = PlanDraft::merge_observed(Some(draft), fresh).unwrap();
        assert_eq!(merged.revision, "rev1");
        assert_eq!(merged.edited["title"], "My unsaved title");
        assert!(!merged.matches("plan_release", "task_ui", "rev2"));
    }

    #[test]
    fn clean_drafts_adopt_the_observed_revision() {
        let old = PlanDraft::from_response(&observed("rev1"), "plan_release", "task_ui");
        let fresh = PlanDraft::from_response(&observed("rev2"), "plan_release", "task_ui");
        let merged = PlanDraft::merge_observed(old, fresh).unwrap();
        assert_eq!(merged.revision, "rev2");
        assert!(merged.patch().is_empty());
    }

    #[test]
    fn execution_graph_is_preserved_and_can_be_edited_without_losing_criteria() {
        let mut response = observed("rev1");
        let graph = json!({"version":1,"units":{"All routes render":{"evidence_type":"test","risk":90}},
            "require_independent_critic":true});
        response["plan"]["tasks"]["task_ui"]["verified_execution"] = graph.clone();
        let mut draft = PlanDraft::from_response(&response, "plan_release", "task_ui").unwrap();
        assert!(draft.patch().is_empty());
        assert_eq!(draft.execution_graph(), Some(graph.clone()));
        assert_eq!(draft.acceptance_criteria(), &["All routes render"]);
        draft.edited.insert("title".into(), json!("New title"));
        assert!(!draft.patch().contains_key("verified_execution_json"));
        draft
            .edited
            .insert("verified_execution_json".into(), json!("[]"));
        assert!(draft
            .validation_error(crate::settings::Locale::English)
            .is_some());
        draft
            .edited
            .insert("verified_execution_json".into(), json!(graph.to_string()));
        assert!(draft
            .validation_error(crate::settings::Locale::English)
            .is_none());
        assert_eq!(
            draft.execution_graph(),
            Some(graph),
            "Saved graph remains the binding authority until a new revision is observed"
        );
    }

    #[test]
    fn specification_editor_keeps_exact_versions_and_rejects_incomplete_references() {
        let mut draft =
            PlanDraft::from_response(&observed("rev1"), "plan_release", "task_ui").unwrap();
        let reference = json!({"path":"docs/spec.md","revision":{"kind":"working","content_sha256":"a".repeat(64)}});
        assert!(valid_spec_reference(&reference));
        let git =
            json!({"path":"docs/spec.md","revision":{"kind":"git_commit","commit":"b".repeat(40)}});
        assert!(valid_spec_reference(&git));
        let future = json!({"path":"docs/spec.md","revision":{"kind":"working","content_sha256":"a".repeat(64),"future":"keep"}});
        assert!(!editable_spec_reference(&future));
        let incomplete =
            json!([{"path":"docs/spec.md","revision":{"kind":"working","content_sha256":""}}]);
        draft
            .edited
            .insert("spec_refs_json".into(), json!(incomplete.to_string()));
        assert!(draft
            .validation_error(crate::settings::Locale::English)
            .is_some());
        draft.edited.insert(
            "spec_refs_json".into(),
            json!(json!([reference, git]).to_string()),
        );
        assert!(draft
            .validation_error(crate::settings::Locale::English)
            .is_none());
        assert_eq!(draft.revision, "rev1");
    }

    #[test]
    fn dependency_validation_blocks_self_and_duplicate_links() {
        let mut draft =
            PlanDraft::from_response(&observed("rev1"), "plan_release", "task_ui").unwrap();
        let link = json!({"plan_id":"plan_release","task_id":"task_ui"});
        draft
            .edited
            .insert("depends_on_json".into(), json!(json!([link]).to_string()));
        assert!(draft
            .validation_error(crate::settings::Locale::English)
            .is_some());
        let link = json!({"plan_id":"plan_release","task_id":"task_backend"});
        draft.edited.insert(
            "depends_on_json".into(),
            json!(json!([link, link]).to_string()),
        );
        assert!(draft
            .validation_error(crate::settings::Locale::English)
            .is_some());
    }
}
