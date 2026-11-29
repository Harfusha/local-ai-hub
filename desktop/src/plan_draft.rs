use eframe::egui;
use serde_json::{json, Value};

pub(super) struct PlanDraft {
    pub(super) plan_id: String,
    pub(super) task_id: String,
    pub(super) revision: String,
    pub(super) original: serde_json::Map<String, Value>,
    pub(super) edited: serde_json::Map<String, Value>,
}
impl PlanDraft {
    pub(super) fn from_response(response: &Value, plan_id: &str, task_id: &str) -> Option<Self> {
        if response["success"] != true || response["plan"]["id"].as_str()? != plan_id {
            return None;
        }
        let revision = response["file_revision"].as_str()?.to_owned();
        if revision.is_empty() {
            return None;
        }
        let plan = &response["plan"];
        let source = if task_id.is_empty() {
            plan
        } else {
            plan.get("tasks")?.get(task_id)?
        };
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
        })
    }
    pub(super) fn matches(&self, plan_id: &str, task_id: &str, revision: &str) -> bool {
        self.plan_id == plan_id && self.task_id == task_id && self.revision == revision
    }
    pub(super) fn patch(&self) -> serde_json::Map<String, Value> {
        self.edited
            .iter()
            .filter(|(key, value)| self.original.get(*key) != Some(*value))
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect()
    }
    pub(super) fn render(&mut self, ui: &mut egui::Ui) {
        for (key, label, multiline) in [
            ("title", "Title", false),
            ("description", "Description", true),
            ("criteria", "Acceptance criteria (one per line)", true),
            ("next_action", "Next action", true),
            ("accountable_role", "Accountable role", false),
            ("blocker", "Blocker", true),
            (
                "spec_refs_json",
                "Specification references (JSON array: path + revision)",
                true,
            ),
            (
                "default_target_ref",
                "Default target ref (refs/heads/…; blank = none)",
                false,
            ),
            ("order", "Task order (0–1000000000)", false),
            (
                "depends_on_json",
                "Dependencies (JSON array of plan_id / task_id objects)",
                true,
            ),
        ] {
            if let Some(Value::String(text)) = self.edited.get_mut(key) {
                ui.label(label);
                if multiline {
                    ui.text_edit_multiline(text);
                } else {
                    ui.text_edit_singleline(text);
                }
            } else if !self.task_id.is_empty() && key == "criteria" {
                ui.small("Criteria unavailable for lossless line editing; preserved unchanged.");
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
                    ui.label(label);
                    egui::ComboBox::from_id_salt(("draft_choice", key))
                        .selected_text(if value.is_empty() {
                            "Not specified"
                        } else {
                            value.as_str()
                        })
                        .show_ui(ui, |ui| {
                            for choice in choices {
                                ui.selectable_value(value, (*choice).to_owned(), *choice);
                            }
                        });
                });
            }
        }
        ui.small("Only changed fields are sent. Completion and source delivery still require the canonical verification workflow.");
    }
}
