use super::super::*;
use crate::knowledge_workflow::{choice_labels, editor, Section, RESUMED_TASK_LABEL, TASKS_LABEL};

#[path = "i18n/knowledge.rs"]
mod translations;

#[derive(Clone, Copy)]
enum KnowledgeEnum {
    RecordKind,
    Layer,
    Freshness,
    EditorMode,
}

fn knowledge_enum_copy(group: KnowledgeEnum, raw: &str) -> Option<&'static str> {
    let pairs: &[(&str, &str)] = match group {
        KnowledgeEnum::RecordKind => &[
            ("requirement", "Requirement"),
            ("process", "Process"),
            ("entity", "Entity"),
            ("feature", "Feature"),
            ("business_rule", "Business rule"),
            ("observation", "Observation"),
            ("integration", "Integration"),
            ("glossary", "Glossary term"),
            ("runbook", "Runbook"),
            ("finding", "Finding"),
            ("review", "Review record"),
            ("handoff", "Task handoff"),
            ("task", "Task record"),
            ("memory", "Memory record"),
            ("incident", "Incident record"),
            ("question", "Question record"),
        ],
        KnowledgeEnum::Layer => &[
            ("intended", "Intended behavior"),
            ("observed", "Observed behavior"),
            ("interpretation", "Interpretation"),
        ],
        KnowledgeEnum::Freshness => &[
            ("fresh", "Fresh"),
            ("stale", "Stale"),
            ("unknown", "Unknown"),
            ("matching_sources", "Matching sources"),
        ],
        KnowledgeEnum::EditorMode => &[
            ("shared", "Shared"),
            ("review_only", "Review only"),
            ("read_only", "Read only"),
        ],
    };
    pairs
        .iter()
        .find_map(|(value, label)| (*value == raw).then_some(*label))
}

fn knowledge_enum_label(
    locale: crate::settings::Locale,
    group: KnowledgeEnum,
    raw: &str,
) -> String {
    knowledge_enum_copy(group, raw)
        .map(|copy| translations::text(locale, copy).to_owned())
        .unwrap_or_else(|| raw.to_owned())
}

fn knowledge_enum_tooltip(locale: crate::settings::Locale, raw: &str) -> String {
    format!("{}: {raw}", translations::text(locale, "Stored value"))
}

fn knowledge_heading(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    title: &'static str,
    description: &'static str,
) {
    ui.label(theme::title(translations::text(locale, title), 18.0));
    if !description.is_empty() {
        ui.add(
            egui::Label::new(
                egui::RichText::new(translations::text(locale, description))
                    .small()
                    .color(theme::muted(ui)),
            )
            .wrap(),
        );
    }
}

fn knowledge_primary(ui: &mut egui::Ui, label: &str, enabled: bool) -> egui::Response {
    ui.add_enabled_ui(enabled, |ui| theme::primary_button(ui, label))
        .inner
}

fn declaration_steps(locale: crate::settings::Locale, ui: &mut egui::Ui, active: usize) {
    ui.horizontal_wrapped(|ui| {
        for (index, label) in ["Write", "Review", "Save"].into_iter().enumerate() {
            let color = if index == active {
                theme::accent(ui)
            } else {
                theme::muted(ui)
            };
            theme::badge(ui, &(index + 1).to_string(), color);
            ui.label(egui::RichText::new(translations::text(locale, label)).color(color));
        }
    });
}

fn knowledge_text(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    label: &'static str,
    value: &Value,
) {
    if let Some(text) = value.as_str().filter(|text| !text.trim().is_empty()) {
        theme::section(ui, translations::text(locale, label));
        ui.add(egui::Label::new(text).wrap());
        ui.add_space(5.0);
    }
}

fn knowledge_list(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    label: &'static str,
    value: &Value,
) {
    if let Some(rows) = value.as_array().filter(|rows| !rows.is_empty()) {
        ui.horizontal_wrapped(|ui| {
            theme::section(ui, translations::text(locale, label));
            let color = theme::muted(ui);
            theme::badge(ui, &rows.len().to_string(), color);
        });
        for (index, row) in rows.iter().take(64).filter_map(Value::as_str).enumerate() {
            ui.horizontal_top(|ui| {
                ui.label(
                    egui::RichText::new(format!("{:02}", index + 1))
                        .small()
                        .weak(),
                );
                ui.add(egui::Label::new(row).wrap());
            });
        }
        if rows.len() > 64 {
            ui.small(
                translations::text(locale, "Showing 64 of {count} entries")
                    .replace("{count}", &rows.len().to_string()),
            );
        }
        ui.add_space(5.0);
    }
}

fn handoff_contract(locale: crate::settings::Locale, ui: &mut egui::Ui, contract: &Value) {
    knowledge_text(locale, ui, "Goal", &contract["goal"]);
    knowledge_text(locale, ui, "Context", &contract["description"]);
    knowledge_list(
        locale,
        ui,
        "Acceptance criteria",
        &contract["acceptance_criteria"],
    );
    knowledge_list(locale, ui, "Constraints", &contract["constraints"]);
    knowledge_list(locale, ui, "Out of scope", &contract["non_goals"]);
}

fn knowledge_sources(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    record: &Value,
    freshness: Option<&str>,
) {
    let sources = record["evidence"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or(&[]);
    let links = record["relations"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or(&[]);
    if sources.is_empty() && links.is_empty() && !record["payload"]["source_assertion"].is_object()
    {
        return;
    }
    let summary = translations::text(
        locale,
        "{sources} source references · {relationships} relationships{freshness}",
    )
    .replace("{sources}", &sources.len().to_string())
    .replace("{relationships}", &links.len().to_string())
    .replace(
        "{freshness}",
        &freshness
            .map(|state| {
                format!(
                    " · {}",
                    knowledge_enum_label(locale, KnowledgeEnum::Freshness, state)
                )
            })
            .unwrap_or_default(),
    );
    ui.small(summary).on_hover_text(
        freshness
            .map(|state| knowledge_enum_tooltip(locale, state))
            .unwrap_or_default(),
    );
    if !sources.is_empty() || !links.is_empty() || record["payload"]["source_assertion"].is_object()
    {
        ui.collapsing(
            translations::text(locale, "Sources and relationships"),
            |ui| {
                for source in sources.iter().take(16) {
                    ui.horizontal_wrapped(|ui| {
                        ui.monospace(
                            source["path"]
                                .as_str()
                                .unwrap_or(translations::text(locale, "Source path unavailable")),
                        );
                        if let Some(start) = source["start_line"].as_u64() {
                            ui.small(
                                translations::text(locale, "lines {start}–{end}")
                                    .replace("{start}", &start.to_string())
                                    .replace(
                                        "{end}",
                                        &source["end_line"].as_u64().unwrap_or(start).to_string(),
                                    ),
                            );
                        }
                    });
                }
                if let Some(path) = record["payload"]["source_assertion"]["path"].as_str() {
                    ui.label(format!(
                        "{}: {path}",
                        translations::text(locale, "Static source assertion")
                    ));
                    ui.small(translations::text(
                        locale,
                        "A static declaration does not establish runtime behavior.",
                    ));
                }
                for link in links.iter().take(32) {
                    ui.label(format!(
                        "{} · {} · {}",
                        link["type"]
                            .as_str()
                            .unwrap_or(translations::text(locale, "Relationship")),
                        link["target_kind"]
                            .as_str()
                            .unwrap_or(translations::text(locale, "record")),
                        link["target_id"]
                            .as_str()
                            .unwrap_or(translations::text(locale, "Unknown"))
                    ));
                }
            },
        );
    }
}

#[derive(Clone, Copy, Debug, Hash)]
enum KnowledgeResultScope {
    Record,
    Export,
    Resume,
}

fn handoff_outcome(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    scope: KnowledgeResultScope,
    outcome: &crate::knowledge_workflow::Outcome,
) {
    let color = theme::status_color(ui, Some(outcome.confirmed));
    theme::card(ui)
        .stroke(egui::Stroke::new(1.0, color))
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            theme::badge(
                ui,
                if outcome.confirmed {
                    translations::text(locale, "Confirmed")
                } else {
                    translations::text(locale, "Needs verification")
                },
                color,
            );
            ui.add(egui::Label::new(&outcome.message).wrap());
            egui::CollapsingHeader::new(translations::text(locale, "Response details"))
                .id_salt(("knowledge_result", scope, "response"))
                .show(ui, |ui| {
                    ui.monospace(
                        serde_json::to_string_pretty(&crate::inspector::sanitized_record(
                            &outcome.detail,
                        ))
                        .unwrap_or_default(),
                    );
                });
        });
}

fn handoff_preview_details(
    locale: crate::settings::Locale,
    ui: &mut egui::Ui,
    scope: KnowledgeResultScope,
    title: &'static str,
    fields: &[(&'static str, &str)],
) -> egui::Response {
    egui::CollapsingHeader::new(translations::text(locale, title))
        .id_salt(("knowledge_result", scope, "receipt"))
        .show(ui, |ui| {
            for (label, value) in fields {
                ui.small(translations::text(locale, label));
                ui.monospace(if value.is_empty() {
                    translations::text(locale, "New record")
                } else {
                    value
                });
            }
        })
        .header_response
}

fn knowledge_action_disabled_reason(
    root_ready: bool,
    inputs_ready: bool,
    registered: bool,
    unique_operation_id: bool,
) -> Option<&'static str> {
    if !root_ready {
        Some("Select a repository root before using this action.")
    } else if !registered {
        Some("This action is not available in the loaded Hub operator catalog.")
    } else if !unique_operation_id {
        Some("Choose an operation ID that is not assigned to another mutation.")
    } else if !inputs_ready {
        Some("Complete the required fields above to enable this action.")
    } else {
        None
    }
}

impl Desktop {
    fn run_knowledge_draft(
        &mut self,
        ctx: &egui::Context,
        label: &str,
        operation: &str,
        fields: Value,
    ) {
        let Some(entry) = self
            .operator_catalog
            .iter()
            .find(|entry| entry["name"] == operation)
        else {
            return;
        };
        if self.repo.trim().is_empty() {
            return;
        }
        let confirmed = entry["requires_confirmation"] == true;
        let payload = operator_request(operation, &self.repo, fields, confirmed);
        if confirmed {
            self.confirm(label, payload);
        } else {
            self.submit(ctx, label.into(), payload);
        }
    }

    fn knowledge_editor_busy(&self) -> bool {
        !self.can_navigate()
            || self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id
                    && (operation.label.starts_with("Knowledge")
                        || [editor::SAVE, editor::RECOVER].contains(&operation.label.as_str()))
            })
    }

    fn knowledge_editor(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.knowledge_workflow.editor.locale = self.locale;
        let busy = self.knowledge_editor_busy();
        let unresolved = self.knowledge_workflow.editor.recovery_ready();
        let ready = !self.repo.trim().is_empty() && !busy;
        declaration_steps(
            self.locale,
            ui,
            if self
                .knowledge_workflow
                .editor
                .outcome
                .as_ref()
                .is_some_and(|outcome| outcome.confirmed)
            {
                2
            } else if self.knowledge_workflow.editor.preview.is_some() {
                1
            } else {
                0
            },
        );
        ui.horizontal_wrapped(|ui| {
            if self.handoff_button(ui, "Refresh catalog", "Knowledge catalog", true, busy) {
                self.run_operator_operation(ctx, "Knowledge catalog", json!({}));
            }
            if knowledge_primary(
                ui,
                translations::text(self.locale, "New declaration"),
                ready
                    && !unresolved
                    && self
                        .knowledge_workflow
                        .editor
                        .pending_selection_title()
                        .is_none()
                    && self.knowledge_workflow.editor.loaded
                    && self.knowledge_workflow.editor.mode != "read_only",
            )
            .clicked()
            {
                self.knowledge_workflow.editor.new_record();
            }
            if self.knowledge_workflow.editor.loaded {
                ui.small(
                    translations::text(self.locale, "{count} loaded · {mode}")
                        .replace(
                            "{count}",
                            &self.knowledge_workflow.editor.records.len().to_string(),
                        )
                        .replace(
                            "{mode}",
                            &knowledge_enum_label(
                                self.locale,
                                KnowledgeEnum::EditorMode,
                                &self.knowledge_workflow.editor.mode,
                            ),
                        ),
                )
                .on_hover_text(knowledge_enum_tooltip(
                    self.locale,
                    &self.knowledge_workflow.editor.mode,
                ));
            }
        });
        if !self.knowledge_workflow.editor.loaded && self.knowledge_workflow.editor.draft.is_none()
        {
            theme::empty_state(ui, translations::text(self.locale, "Declarations not loaded"), translations::text(self.locale, "Load the catalog to select or write a declaration. Find repository setup under Advanced."));
        }
        if let Some(notice) = &self.knowledge_workflow.editor.notice {
            ui.colored_label(ui.visuals().warn_fg_color, notice);
        }
        if self.knowledge_workflow.editor.incomplete {
            ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "This catalog is incomplete. Only loaded, valid records can be selected; missing records have not been ruled out."));
        }
        let choices = self
            .knowledge_workflow
            .editor
            .records
            .iter()
            .enumerate()
            .filter(|(_, item)| self.knowledge_workflow.editor.can_select_record(item))
            .map(|(index, item)| {
                (
                    index,
                    item["record"]["id"].as_str().unwrap_or_default().to_owned(),
                    item["record"]["payload"]["title"]
                        .as_str()
                        .unwrap_or_default()
                        .to_owned(),
                    item["record"]["kind"]
                        .as_str()
                        .unwrap_or_default()
                        .to_owned(),
                )
            })
            .collect::<Vec<_>>();
        if !choices.is_empty() {
            let selected_id = self
                .knowledge_workflow
                .editor
                .draft
                .as_ref()
                .and_then(|draft| draft.record["id"].as_str())
                .unwrap_or_default()
                .to_owned();
            let selected = choices
                .iter()
                .find(|(_, id, _, _)| id == &selected_id)
                .map(|(_, _, title, _)| title.clone())
                .unwrap_or_else(|| {
                    translations::text(self.locale, "Select a declaration to edit…").into()
                });
            ui.add_enabled_ui(
                ready
                    && !unresolved
                    && self
                        .knowledge_workflow
                        .editor
                        .pending_selection_title()
                        .is_none(),
                |ui| {
                    egui::ComboBox::from_id_salt("knowledge_edit_record")
                        .selected_text(selected)
                        .width(ui.available_width().min(640.0))
                        .show_ui(ui, |ui| {
                            for (index, id, title, kind) in choices {
                                let response = ui.selectable_label(
                                    selected_id == id,
                                    format!(
                                        "{title} · {}",
                                        knowledge_enum_label(
                                            self.locale,
                                            KnowledgeEnum::RecordKind,
                                            &kind,
                                        )
                                    ),
                                );
                                let clicked = response.clicked();
                                response.on_hover_text(knowledge_enum_tooltip(self.locale, &kind));
                                if clicked {
                                    self.knowledge_workflow.editor.select(index);
                                }
                            }
                        });
                },
            );
        }
        if let Some(target) = self
            .knowledge_workflow
            .editor
            .pending_selection_title()
            .map(|title| {
                if title == "New declaration" {
                    translations::text(self.locale, "New declaration").to_owned()
                } else {
                    title.to_owned()
                }
            })
        {
            ui.add_space(10.0);
            theme::card(ui).show(ui, |ui| {
                ui.strong(translations::text(
                    self.locale,
                    "Unsaved declaration changes",
                ));
                ui.label(translations::text(
                    self.locale,
                    "Switching declarations will discard the changes in the current form.",
                ));
                ui.label(
                    translations::text(self.locale, "Continue to: {target}")
                        .replace("{target}", &target),
                );
                ui.horizontal_wrapped(|ui| {
                    if ui
                        .button(translations::text(self.locale, "Keep editing"))
                        .clicked()
                    {
                        self.knowledge_workflow.editor.keep_editing();
                    }
                    if ui
                        .add_enabled(
                            ready && !unresolved,
                            egui::Button::new(translations::text(
                                self.locale,
                                "Discard and continue",
                            )),
                        )
                        .clicked()
                    {
                        self.knowledge_workflow.editor.discard_and_continue();
                    }
                });
            });
        }
        let switching = self
            .knowledge_workflow
            .editor
            .pending_selection_title()
            .is_some();
        let mut edited = false;
        if let Some(draft) = &mut self.knowledge_workflow.editor.draft {
            ui.add_space(10.0);
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.add_enabled_ui(ready && !unresolved && !switching && self.knowledge_workflow.editor.mode != "read_only", |ui| {
                    ui.horizontal_wrapped(|ui| {
                        let mut kind = draft.record["kind"].as_str().unwrap_or("requirement").to_owned();
                        if draft.new_record {
                            let before = kind.clone();
                            egui::ComboBox::from_id_salt("knowledge_record_kind")
                                .selected_text(editor::KINDS.iter().find(|(value, _)| *value == kind).map(|(_, label)| translations::text(self.locale, label)).unwrap_or(translations::text(self.locale, "Record type")))
                                .show_ui(ui, |ui| { for (value, label) in editor::KINDS { ui.selectable_value(&mut kind, (*value).into(), translations::text(self.locale, label)); } });
                            if kind != before { draft.record["kind"] = json!(kind); edited = true; }
                        } else {
                            ui.strong(knowledge_enum_label(self.locale, KnowledgeEnum::RecordKind, &kind))
                                .on_hover_text(knowledge_enum_tooltip(self.locale, &kind));
                        }
                        let before = draft.layer.clone();
                        egui::ComboBox::from_id_salt("knowledge_record_layer")
                            .selected_text(knowledge_enum_label(self.locale, KnowledgeEnum::Layer, &draft.layer))
                            .show_ui(ui, |ui| {
                            for (value, label) in [("intended", translations::text(self.locale, "Intended behavior")), ("observed", translations::text(self.locale, "Observed behavior")), ("interpretation", translations::text(self.locale, "Interpretation"))] {
                                ui.selectable_value(&mut draft.layer, value.into(), label);
                            }
                        }).response.on_hover_text(knowledge_enum_tooltip(self.locale, &draft.layer));
                        edited |= before != draft.layer;
                    });
                    let label = ui.label(translations::text(self.locale, "Title"));
                    edited |= ui.add(egui::TextEdit::singleline(&mut draft.title).desired_width(f32::INFINITY)
                        .hint_text(translations::text(self.locale, "A specific, readable name"))).labelled_by(label.id).changed();
                    let label = ui.label(translations::text(self.locale, "Statement"));
                    edited |= ui.add(egui::TextEdit::multiline(&mut draft.statement).desired_rows(5)
                        .desired_width(f32::INFINITY).hint_text(translations::text(self.locale, "Describe the requirement, behavior, or operational knowledge."))).labelled_by(label.id).changed();
                    ui.small(translations::text(self.locale, "{title} / 160 title characters · {statement} / 2,000 statement characters").replace("{title}", &draft.title.chars().count().to_string()).replace("{statement}", &draft.statement.chars().count().to_string()));
                });
                knowledge_sources(self.locale, ui, &draft.record, None);
                if let Err(reason) = draft.materialize(self.locale) { ui.small(reason); }
            });
        }
        if edited {
            self.knowledge_workflow.editor.discard_review();
        }
        let valid = self
            .knowledge_workflow
            .editor
            .draft
            .as_ref()
            .is_some_and(|draft| draft.materialize(self.locale).is_ok());
        if self.handoff_button(
            ui,
            "Review changes",
            "Knowledge batch preview",
            valid && !unresolved && !switching,
            busy,
        ) {
            match self.knowledge_workflow.editor.begin_preview() {
                Ok(fields) => self.run_knowledge_draft(
                    ctx,
                    editor::PREVIEW,
                    "Knowledge batch preview",
                    fields,
                ),
                Err(error) => self.knowledge_workflow.editor.notice = Some(error),
            }
        }
        if let Some(preview) = self.knowledge_workflow.editor.preview.clone() {
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                knowledge_heading(
                    self.locale,
                    ui,
                    "Reviewed publication",
                    "Check this exact declaration before saving.",
                );
                knowledge_text(
                    self.locale,
                    ui,
                    "Title",
                    &preview.record["payload"]["title"],
                );
                knowledge_text(
                    self.locale,
                    ui,
                    "Statement",
                    &preview.record["payload"]["statement"],
                );
                ui.small(translations::text(
                    self.locale,
                    if preview.revision.is_empty() {
                        "Creates a new declaration in this repository."
                    } else {
                        "Updates only the exact revision selected from the catalog."
                    },
                ));
                if !preview.writable {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        translations::text(
                            self.locale,
                            "Repository knowledge is read only. This preview cannot be saved.",
                        ),
                    );
                }
                handoff_preview_details(
                    self.locale,
                    ui,
                    KnowledgeResultScope::Record,
                    "Bound review receipt",
                    &[
                        ("Expected revision", &preview.revision),
                        ("Preview digest", &preview.digest),
                    ],
                );
                if self.handoff_button(
                    ui,
                    "Save reviewed record",
                    "Knowledge batch apply",
                    self.knowledge_workflow.editor.apply_ready(),
                    busy,
                ) {
                    if let Some(fields) = self.knowledge_workflow.editor.apply_fields(false) {
                        self.run_knowledge_draft(
                            ctx,
                            editor::SAVE,
                            "Knowledge batch apply",
                            fields,
                        );
                    }
                }
            });
        }
        if let Some(outcome) = &self.knowledge_workflow.editor.outcome {
            handoff_outcome(self.locale, ui, KnowledgeResultScope::Record, outcome);
        }
        if self.knowledge_workflow.editor.recovery_ready() {
            if self.handoff_button(
                ui,
                "Recover the reviewed save",
                "Knowledge batch recovery",
                true,
                busy,
            ) {
                if let Some(fields) = self.knowledge_workflow.editor.apply_fields(true) {
                    self.run_knowledge_draft(
                        ctx,
                        editor::RECOVER,
                        "Knowledge batch recovery",
                        fields,
                    );
                }
            }
            if let Some(path) = self.knowledge_workflow.editor.retained_path() {
                ui.collapsing(
                    translations::text(self.locale, "Retained recovery input"),
                    |ui| {
                        ui.monospace(path);
                    },
                );
            }
        }
        ui.small(translations::text(self.locale, "Finding reviews and JSON imports are available under Advanced. Generated records keep their original provenance."));
    }

    fn knowledge_browse_pending(&self) -> Option<&'static str> {
        self.operations.iter().find_map(|operation| {
            if operation.scope_id != self.scope_id {
                return None;
            }
            match operation.label.as_str() {
                "Knowledge query" => Some("Searching declarations…"),
                "Knowledge catalog" => Some("Loading declaration catalog…"),
                _ => None,
            }
        })
    }

    fn knowledge_catalog_results(&mut self, ui: &mut egui::Ui) {
        if let Some(message) = self.knowledge_browse_pending() {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(self.locale, message));
            });
            return;
        }
        if let Some(message) = &self.knowledge_workflow.browse_error {
            theme::empty_state(
                ui,
                translations::text(self.locale, "Could not load declarations"),
                translations::text(
                    self.locale,
                    "Run another search or choose Browse all to load the catalog.",
                ),
            );
            if !message.is_empty() {
                ui.label(message);
            }
            return;
        }
        let can_select = !self.knowledge_editor_busy()
            && !self.knowledge_workflow.editor.recovery_ready()
            && self
                .knowledge_workflow
                .editor
                .pending_selection_title()
                .is_none();
        let search = self.knowledge_workflow.search_result.as_ref();
        let rows = if let Some(search) = search {
            search["records"].as_array().cloned().unwrap_or_default()
        } else {
            self.knowledge_workflow.editor.records.clone()
        };
        if search.is_none() && !self.knowledge_workflow.editor.loaded {
            ui.add_space(8.0);
            ui.label(
                egui::RichText::new(translations::text(
                    self.locale,
                    "Search a topic, or browse all declarations in this project.",
                ))
                .color(theme::muted(ui)),
            );
            return;
        }
        ui.add_space(4.0);
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(if search.is_some() { translations::text(self.locale, "Search results") } else { translations::text(self.locale, "Repository declarations") }, 17.0));
            ui.small(translations::text(self.locale, "{count} loaded").replace("{count}", &rows.len().to_string()))
                .on_hover_text(translations::text(self.locale, "Declarations describe intended, observed or interpreted behavior. Source freshness and runtime verification are separate."));
        });
        if rows.is_empty() {
            let (title, detail) = match search {
                Some(result) if result["complete"] != true || result["truncated"] == true => (
                    translations::text(self.locale, "No declarations in these results"),
                    translations::text(
                        self.locale,
                        "The search was incomplete. Try a more specific query.",
                    ),
                ),
                Some(_) => (
                    translations::text(self.locale, "No matching declarations"),
                    translations::text(self.locale, "Try a different query or choose Browse all."),
                ),
                None => (
                    translations::text(self.locale, "No declarations yet"),
                    translations::text(
                        self.locale,
                        "Open Declarations to write the first record for this project.",
                    ),
                ),
            };
            theme::empty_state(ui, title, detail);
            return;
        }
        if search.is_some_and(|search| search["complete"] != true || search["truncated"] == true) {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Some search results may be missing. Try a more specific query.",
                ),
            );
        }
        if let Some(error) = search.and_then(|search| search["error"].as_str()) {
            ui.label(error);
        }
        for (index, item) in rows.iter().enumerate().take(128) {
            let record = &item["record"];
            let title = record["payload"]["title"]
                .as_str()
                .unwrap_or(translations::text(self.locale, "Untitled declaration"));
            ui.push_id(("knowledge_result", index), |ui| {
                theme::card(ui).inner_margin(8).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 4.0;
                    ui.add(egui::Label::new(theme::title(title, 17.0)).wrap());
                    let statement = record["payload"]["statement"].as_str().unwrap_or_default();
                    let expansion_id = ui.scope_id().with((
                        "statement",
                        self.scope_id,
                        record["id"].as_str().unwrap_or_default(),
                    ));
                    let mut expanded =
                        ui.data(|data| data.get_temp::<bool>(expansion_id).unwrap_or(false));
                    let long = statement.chars().count() > 260;
                    let display = if long && !expanded {
                        format!("{}…", statement.chars().take(260).collect::<String>())
                    } else {
                        statement.to_owned()
                    };
                    ui.add(egui::Label::new(display).wrap());
                    if long
                        && ui
                            .small_button(translations::text(
                                self.locale,
                                if expanded {
                                    "Show less"
                                } else {
                                    "Read full statement"
                                },
                            ))
                            .clicked()
                    {
                        expanded = !expanded;
                        ui.data_mut(|data| data.insert_temp(expansion_id, expanded));
                    }
                    ui.horizontal_wrapped(|ui| {
                        let color = theme::accent(ui);
                        theme::badge(
                            ui,
                            &knowledge_enum_label(
                                self.locale,
                                KnowledgeEnum::RecordKind,
                                record["kind"].as_str().unwrap_or("unknown"),
                            ),
                            color,
                        )
                        .on_hover_text(knowledge_enum_tooltip(
                            self.locale,
                            record["kind"].as_str().unwrap_or("unknown"),
                        ));
                        let color = theme::muted(ui);
                        theme::badge(
                            ui,
                            &knowledge_enum_label(
                                self.locale,
                                KnowledgeEnum::Layer,
                                record["payload"]["layer"].as_str().unwrap_or("unknown"),
                            ),
                            color,
                        )
                        .on_hover_text(knowledge_enum_tooltip(
                            self.locale,
                            record["payload"]["layer"].as_str().unwrap_or("unknown"),
                        ));
                        if let Some(freshness) = item["freshness"].as_str() {
                            let color = theme::state_color(ui, freshness);
                            theme::badge(
                                ui,
                                &translations::text(self.locale, "Sources: {state}").replace(
                                    "{state}",
                                    &knowledge_enum_label(
                                        self.locale,
                                        KnowledgeEnum::Freshness,
                                        freshness,
                                    ),
                                ),
                                color,
                            )
                            .on_hover_text(knowledge_enum_tooltip(self.locale, freshness));
                        }
                    });
                    knowledge_sources(self.locale, ui, record, item["freshness"].as_str());
                    if self.knowledge_workflow.editor.mode != "read_only"
                        && self.knowledge_workflow.editor.can_select_record(item)
                        && ui
                            .add_enabled(
                                can_select,
                                egui::Button::new(translations::text(
                                    self.locale,
                                    "Edit this declaration",
                                )),
                            )
                            .on_hover_text(
                                translations::text(self.locale, "{id} · revision {revision}")
                                    .replace(
                                        "{id}",
                                        record["id"].as_str().unwrap_or(translations::text(
                                            self.locale,
                                            "Unknown record",
                                        )),
                                    )
                                    .replace(
                                        "{revision}",
                                        item["revision"]
                                            .as_str()
                                            .unwrap_or(translations::text(self.locale, "Unknown")),
                                    ),
                            )
                            .clicked()
                    {
                        self.knowledge_workflow.editor.select_record(item);
                        self.knowledge_workflow.section = Section::Records;
                    }
                });
            });
            ui.add_space(10.0);
        }
        if rows.len() > 128 {
            ui.small(translations::text(self.locale, "Showing 128 of {count} returned declarations. Refine the search to find a specific record.").replace("{count}", &rows.len().to_string()));
        }
    }

    fn handoff_button(
        &self,
        ui: &mut egui::Ui,
        label: &'static str,
        operation: &str,
        ready: bool,
        busy: bool,
    ) -> bool {
        let registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == operation)
            && KNOWLEDGE_OPERATIONS.contains(&operation);
        let reason = if busy {
            Some(translations::text(
                self.locale,
                "Wait for the current handoff operation to finish.",
            ))
        } else {
            knowledge_action_disabled_reason(!self.repo.trim().is_empty(), ready, registered, true)
                .map(|text| translations::text(self.locale, text))
        };
        let primary = match operation {
            "Knowledge batch preview" => {
                label == "Review changes" && self.knowledge_workflow.editor.preview.is_none()
            }
            "Knowledge batch apply" => label == "Save reviewed record",
            "Handoff export preview" => self.knowledge_workflow.export_preview.is_none(),
            "Handoff resume preview" => self.knowledge_workflow.resume_preview.is_none(),
            "Handoff export apply" | "Handoff resume apply" => true,
            _ => false,
        };
        let response = if primary {
            knowledge_primary(ui, translations::text(self.locale, label), reason.is_none())
        } else {
            ui.add_enabled(
                reason.is_none(),
                egui::Button::new(translations::text(self.locale, label)),
            )
        };
        if let Some(reason) = reason {
            response.on_disabled_hover_text(reason).clicked()
        } else {
            response.clicked()
        }
    }

    fn knowledge_handoffs(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let busy = self.pending.is_some()
            || self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id
                    && (operation.label.starts_with("Handoff")
                        || operation.label == "List task handoffs")
            });
        let ready = !self.repo.trim().is_empty() && !busy;
        ui.label(translations::text(self.locale, "Publish the task's intent and checkpoint, or create a fresh local task from a shared handoff."));
        ui.small(translations::text(self.locale, "Historical results are context. Every resumed task verifies its own acceptance criteria in this checkout."));
        if busy {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(translations::text(
                    self.locale,
                    "Checking the current repository…",
                ));
            });
        }
        if let Some(notice) = &self.knowledge_workflow.notice {
            ui.colored_label(ui.visuals().warn_fg_color, notice);
        }
        ui.add_space(10.0);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Publish a task handoff", "1. Choose a task from this repository");
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Find a task"));
                ui.add_enabled(ready, egui::TextEdit::singleline(&mut self.knowledge_workflow.task_query)
                    .hint_text(translations::text(self.locale, "Search by goal or task")).desired_width(300.0)).labelled_by(label.id);
                if ui.add_enabled(ready, egui::Button::new(if self.knowledge_workflow.tasks_loaded {
                    "Search tasks"
                } else { "Load tasks" })).clicked() {
                    self.knowledge_workflow.task_back.clear();
                    let fields = self.knowledge_workflow.task_page(&self.repo, 0);
                    self.submit(ctx, TASKS_LABEL.into(), request("task_page", fields));
                }
            });
            if self.knowledge_workflow.tasks_loaded {
                if self.knowledge_workflow.tasks.is_empty() {
                    ui.label(translations::text(self.locale, "No tasks matched this search in the selected repository."));
                } else {
                    let choices = self.knowledge_workflow.tasks.clone();
                    let labels = choice_labels(&choices, "");
                    let selected_index = choices.iter()
                        .position(|task| Some(&task.id) == self.knowledge_workflow.task_selection.as_ref());
                    let selected = selected_index.map(|index| labels[index].clone())
                        .unwrap_or_else(|| "Choose a task…".into());
                    ui.add_enabled_ui(ready, |ui| {
                        let response = egui::ComboBox::new("knowledge_export_task", translations::text(self.locale, "Source task"))
                            .selected_text(selected).width(ui.available_width().min(640.0)).show_ui(ui, |ui| {
                                for (task, label) in choices.iter().zip(&labels) {
                                    let selected = self.knowledge_workflow.task_selection.as_ref() == Some(&task.id);
                                    if ui.selectable_label(selected, label)
                                        .on_hover_text(translations::text(self.locale, "Select this task to review its handoff export.")).clicked() {
                                        self.knowledge_workflow.select_task(&task.id);
                                    }
                                }
                            });
                        if selected_index.is_some() {
                            response.response.on_hover_text(translations::text(self.locale, "Selected source task for handoff export."));
                        }
                    });
                }
                ui.horizontal_wrapped(|ui| {
                    ui.small(translations::text(self.locale, "{count} tasks loaded · page {page}").replace("{count}", &self.knowledge_workflow.tasks.len().to_string()).replace("{page}", &(self.knowledge_workflow.task_offset / 100 + 1).to_string()));
                    if ui.add_enabled(ready && !self.knowledge_workflow.task_back.is_empty(), egui::Button::new(translations::text(self.locale, "Previous"))).clicked() {
                        if let Some(offset) = self.knowledge_workflow.task_back.pop() {
                            let fields = self.knowledge_workflow.task_page(&self.repo, offset);
                            self.submit(ctx, TASKS_LABEL.into(), request("task_page", fields));
                        }
                    }
                    if ui.add_enabled(ready && self.knowledge_workflow.task_next.is_some()
                        && self.knowledge_workflow.task_back.len() < 500, egui::Button::new(translations::text(self.locale, "Next"))).clicked() {
                        if let Some(offset) = self.knowledge_workflow.task_next {
                            self.knowledge_workflow.task_back.push(self.knowledge_workflow.task_offset);
                            let fields = self.knowledge_workflow.task_page(&self.repo, offset);
                            self.submit(ctx, TASKS_LABEL.into(), request("task_page", fields));
                        }
                    }
                });
                if self.knowledge_workflow.tasks_incomplete {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The bounded search is incomplete. Narrow the search to find a specific task."));
                }
            }
            if let Some(task) = self.knowledge_workflow.tasks.iter()
                .find(|task| Some(&task.id) == self.knowledge_workflow.task_selection.as_ref()) {
                ui.strong(&task.title);
                let color = theme::state_color(ui, &task.status);
                theme::badge(ui, &translations::text(self.locale, "Current state: {status}").replace("{status}", &task.status), color);
                knowledge_text(self.locale, ui, "Next action", &task.detail["checkpoint"]["next_action"]);
            }
            let mut historical = self.knowledge_workflow.historical;
            if ui.add_enabled(ready, egui::Checkbox::new(&mut historical, translations::text(self.locale, "Include historical verification summaries"))).changed() {
                self.knowledge_workflow.set_historical(historical);
            }
            ui.small(translations::text(self.locale, "Shares bounded summaries; historical verification does not become current proof."));
            if self.handoff_button(ui, "Preview handoff", "Handoff export preview",
                self.knowledge_workflow.task_selection.is_some(), busy) {
                if let Some(fields) = self.knowledge_workflow.begin_export_preview() {
                    self.run_operator_operation(ctx, "Handoff export preview", fields);
                }
            }
            if let Some(preview) = self.knowledge_workflow.export_preview.clone() {
                ui.separator();
                ui.strong(translations::text(self.locale, "2. Review what will be shared"));
                handoff_contract(self.locale, ui, &preview.record["payload"]["contract"]);
                let checkpoint = &preview.record["payload"]["checkpoint"];
                knowledge_text(self.locale, ui, "Checkpoint phase", &checkpoint["phase"]);
                knowledge_text(self.locale, ui, "Suggested next action", &checkpoint["next_action"]);
                knowledge_list(self.locale, ui, "Known blockers", &checkpoint["blockers"]);
                knowledge_list(self.locale, ui, "Affected paths", &checkpoint["affected_paths"]);
                let dependencies = preview.record["payload"]["source_dependencies"].as_array().map_or(0, Vec::len);
                ui.small(translations::text(self.locale, "{dependencies} source dependencies will be checked when this handoff is resumed.").replace("{dependencies}", &dependencies.to_string()));
                if preview.revision.is_empty() { ui.label(translations::text(self.locale, "This creates a new shared handoff.")); }
                else { ui.label(translations::text(self.locale, "This updates the existing shared handoff at its reviewed revision.")); }
                handoff_preview_details(self.locale, ui, KnowledgeResultScope::Export, "Bound review receipt", &[
                    ("Source task", &preview.task_id), ("Handoff", &preview.handoff_id),
                    ("Expected revision", &preview.revision), ("Preview digest", &preview.digest),
                    ("Publication operation", &preview.operation_id),
                ]);
                let fields = self.knowledge_workflow.export_fields();
                if self.handoff_button(ui, "Publish reviewed handoff", "Handoff export apply", fields.is_some(), busy) {
                    if let Some(fields) = fields { self.run_operator_operation(ctx, "Handoff export apply", fields); }
                }
            } else {
                ui.small(translations::text(self.locale, "The preview captures the exact task, source state, and revision for publication."));
            }
            if let Some(outcome) = &self.knowledge_workflow.export_outcome { handoff_outcome(self.locale, ui, KnowledgeResultScope::Export, outcome); }
        });
        ui.add_space(14.0);
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Resume a shared handoff", "1. Choose a handoff available in this checkout");
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                if self.handoff_button(ui, if self.knowledge_workflow.handoffs_loaded { "Refresh handoffs" } else { "Load shared handoffs" },
                    "List task handoffs", true, busy) {
                    self.run_operator_operation(ctx, "List task handoffs", json!({"limit":"64"}));
                }
                if self.handoff_button(ui, "Check task handoff readiness", "Handoff preflight", true, busy) {
                    self.run_operator_operation(ctx, "Handoff preflight", json!({"limit":"64"}));
                }
            });
            if self.knowledge_workflow.handoffs_loaded {
                if self.knowledge_workflow.handoffs.is_empty() {
                    ui.label(translations::text(self.locale, "No shared handoffs were found. Publish a task above or update this checkout from the shared repository."));
                } else {
                    let choices = self.knowledge_workflow.handoffs.clone();
                    let labels = choice_labels(&choices, "previously ");
                    let selected_index = choices.iter()
                        .position(|row| Some(&row.id) == self.knowledge_workflow.handoff_selection.as_ref());
                    let selected = selected_index.map(|index| labels[index].clone())
                        .unwrap_or_else(|| "Choose a shared handoff…".into());
                    ui.add_enabled_ui(ready, |ui| {
                        let response = egui::ComboBox::new("knowledge_resume_handoff", translations::text(self.locale, "Shared handoff"))
                            .selected_text(selected).width(ui.available_width().min(640.0)).show_ui(ui, |ui| {
                                for (handoff, label) in choices.iter().zip(&labels) {
                                    let selected = self.knowledge_workflow.handoff_selection.as_ref() == Some(&handoff.id);
                                    if ui.selectable_label(selected, label)
                                        .on_hover_text(translations::text(self.locale, "Review current source checks before creating a local task.")).clicked() {
                                        self.knowledge_workflow.select_handoff(&handoff.id);
                                    }
                                }
                            });
                        if selected_index.is_some() {
                            response.response.on_hover_text(translations::text(self.locale, "Selected shared handoff for source revalidation."));
                        }
                    });
                }
                if self.knowledge_workflow.handoffs_incomplete {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "The handoff inventory is incomplete. Only validated records in the loaded batch are shown."));
                }
            }
            if self.handoff_button(ui, "Preview local task", "Handoff resume preview", self.knowledge_workflow.handoff_selection.is_some(), busy) {
                if let Some(fields) = self.knowledge_workflow.begin_resume_preview() {
                    self.run_operator_operation(ctx, "Handoff resume preview", fields);
                }
            }
            if let Some(preview) = self.knowledge_workflow.resume_preview.clone() {
                ui.separator();
                ui.strong(translations::text(self.locale, "2. Review the new task and current source checks"));
                handoff_contract(self.locale, ui, &preview.detail["contract"]);
                if preview.allowed {
                    ui.label(translations::text(self.locale, "Source checks passed for this preview. The new task starts with its own verification requirements."));
                } else {
                    ui.colored_label(ui.visuals().warn_fg_color, translations::text(self.locale, "This preview does not authorize task creation. Review the source checks, resolve any missing or changed dependencies, then preview again."));
                }
                if let Some(rows) = preview.detail["dependencies"]["paths"].as_array() {
                    for row in rows.iter().take(64) {
                        ui.horizontal_wrapped(|ui| {
                            let status = row["status"].as_str().unwrap_or(translations::text(self.locale, "Unknown"));
                            let color = theme::state_color(ui, status);
                            theme::badge(ui, status, color);
                            ui.monospace(row["path"].as_str().unwrap_or(translations::text(self.locale, "Source path unavailable")));
                        });
                    }
                }
                handoff_preview_details(self.locale, ui, KnowledgeResultScope::Resume, "Bound review receipt", &[
                    ("Shared handoff", &preview.handoff_id), ("Handoff revision", &preview.revision),
                    ("Preview digest", &preview.digest), ("New local task", &preview.task_id),
                ]);
                let fields = self.knowledge_workflow.resume_fields();
                if self.handoff_button(ui, "Create reviewed local task", "Handoff resume apply", fields.is_some(), busy) {
                    if let Some(fields) = fields { self.run_operator_operation(ctx, "Handoff resume apply", fields); }
                }
            }
            if let Some(outcome) = &self.knowledge_workflow.resume_outcome { handoff_outcome(self.locale, ui, KnowledgeResultScope::Resume, outcome); }
            if let Some(task_id) = self.knowledge_workflow.resumed_task_id().map(str::to_owned) {
                if self.knowledge_workflow.resume_outcome.is_some()
                    && ui.add_enabled(ready, egui::Button::new(translations::text(self.locale, "Check created task"))).clicked() {
                    self.submit(ctx, RESUMED_TASK_LABEL.into(), request("task", json!({"root":self.repo,
                        "id":task_id,"action":"get","reason":"","status":"","confirmed":true})));
                }
            }
        });
        if let Some(preflight) = &self.knowledge_workflow.preflight {
            ui.add_space(10.0);
            theme::card(ui).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                knowledge_heading(
                    self.locale,
                    ui,
                    "Task handoff readiness report",
                    "Readiness of the returned tasks",
                );
                if let Some(rows) = preflight["tasks"]
                    .as_array()
                    .or_else(|| preflight["records"].as_array())
                {
                    for row in rows.iter().take(64) {
                        ui.horizontal_wrapped(|ui| {
                            ui.strong(
                                row["state"]
                                    .as_str()
                                    .unwrap_or(translations::text(self.locale, "Unknown")),
                            );
                            ui.label(
                                row["goal"]
                                    .as_str()
                                    .unwrap_or(translations::text(self.locale, "Task")),
                            );
                            if let Some(reason) = row["reason"].as_str() {
                                ui.label(reason);
                            }
                        });
                    }
                }
                ui.collapsing(translations::text(self.locale, "Technical details"), |ui| {
                    ui.monospace(serde_json::to_string_pretty(preflight).unwrap_or_default());
                });
            });
        }
    }

    fn knowledge_button(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        label: &'static str,
        operation: &str,
        fields: Value,
        inputs_ready: bool,
    ) -> bool {
        let root_ready = !self.repo.trim().is_empty();
        let registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == operation)
            && KNOWLEDGE_OPERATIONS.contains(&operation);
        let operation_id = fields["operation-id"].as_str().unwrap_or_default();
        let known_ids = [
            self.knowledge_init_operation_id.as_str(),
            self.knowledge_save_operation_id.as_str(),
            self.knowledge_review_operation_id.as_str(),
            self.knowledge_batch_operation_id.as_str(),
        ];
        let unique_operation_id = knowledge_operation_id_is_unique(operation_id, &known_ids);
        let disabled_reason = knowledge_action_disabled_reason(
            root_ready,
            inputs_ready,
            registered,
            unique_operation_id,
        )
        .map(|text| translations::text(self.locale, text));
        let response = if operation == "Knowledge query" {
            knowledge_primary(
                ui,
                translations::text(self.locale, label),
                disabled_reason.is_none(),
            )
        } else {
            ui.add_enabled(
                disabled_reason.is_none(),
                egui::Button::new(translations::text(self.locale, label)),
            )
        };
        let clicked = response.clicked();
        if clicked {
            if matches!(
                operation,
                "Knowledge batch preview" | "Handoff export preview" | "Handoff resume preview"
            ) {
                self.knowledge_preview_digest.clear();
            }
            self.run_operator_operation(ctx, operation, fields);
        }
        if let Some(reason) = disabled_reason {
            response.on_disabled_hover_text(translations::text(self.locale, reason));
        }
        clicked
    }

    fn knowledge_search(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let ready = self.knowledge_browse_pending().is_none() && self.can_navigate();
        let mut enter = false;
        let mut clicked = false;
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing = egui::vec2(6.0, 4.0);
            let label = ui.strong(translations::text(self.locale, "Search"));
            let query = ui
                .add(
                    egui::TextEdit::singleline(&mut self.knowledge_query)
                        .hint_text(translations::text(
                            self.locale,
                            "A behavior, requirement or source…",
                        ))
                        .desired_width((ui.available_width() - 190.0).max(80.0)),
                )
                .labelled_by(label.id);
            enter = query.enabled()
                && query.lost_focus()
                && ui.input(|input| input.key_pressed(egui::Key::Enter));
            clicked = ui
                .add_enabled_ui(ready, |ui| {
                    self.knowledge_button(
                ui,
                ctx,
                "Search knowledge",
                "Knowledge query",
                json!({"query":self.knowledge_query,"limit":self.knowledge_limit.to_string()}),
                !self.knowledge_query.trim().is_empty()
                    && self.knowledge_query.chars().count() <= 2000,
            )
                })
                .inner;
        });
        let query_valid =
            !self.knowledge_query.trim().is_empty() && self.knowledge_query.chars().count() <= 2000;
        let root_ready = !self.repo.trim().is_empty();
        let search_registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == "Knowledge query");
        let search_reason = (query_valid || !root_ready)
            .then(|| {
                knowledge_action_disabled_reason(root_ready, query_valid, search_registered, true)
            })
            .flatten();
        let catalog_registered = self
            .operator_catalog
            .iter()
            .any(|entry| entry["name"] == "Knowledge catalog");
        let browse_reason =
            knowledge_action_disabled_reason(root_ready, true, catalog_registered, true);
        let can_search = query_valid && search_reason.is_none();
        if enter && !clicked && can_search && ready {
            self.run_operator_operation(
                ctx,
                "Knowledge query",
                json!({"query":self.knowledge_query,"limit":self.knowledge_limit.to_string()}),
            );
        }
        if self.knowledge_query.chars().count() > 2000 {
            ui.colored_label(
                ui.visuals().warn_fg_color,
                translations::text(
                    self.locale,
                    "Shorten the query to 2,000 characters or fewer.",
                ),
            );
        }
        if let Some(reason) = search_reason {
            ui.small(translations::text(self.locale, reason));
        }
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing = egui::vec2(6.0, 4.0);
            ui.add_enabled_ui(ready, |ui| {
                self.knowledge_button(ui, ctx, "Browse all", "Knowledge catalog", json!({}), true);
            });
            if browse_reason != search_reason {
                if let Some(reason) = browse_reason {
                    ui.small(translations::text(self.locale, reason));
                }
            }
            ui.menu_button(translations::text(self.locale, "Search options"), |ui| {
                ui.horizontal(|ui| {
                    let label = ui.label(translations::text(self.locale, "Result limit"));
                    ui.add(egui::DragValue::new(&mut self.knowledge_limit).range(1..=32))
                        .labelled_by(label.id);
                });
            });
            ui.menu_button(translations::text(self.locale, "Index tools"), |ui| {
                for (label, operation) in [
                    ("Validate index", "Knowledge validate"),
                    ("Audit index", "Knowledge audit"),
                    ("Sync status", "Knowledge sync status"),
                ] {
                    if self.knowledge_button(ui, ctx, label, operation, json!({}), true) {
                        ui.close();
                    }
                }
            });
        });
    }

    fn knowledge_changes(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(
                self.locale,
                ui,
                "Repository changes",
                "Compare revisions or inspect the impact of changed files.",
            );
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Base revision"));
                ui.text_edit_singleline(&mut self.knowledge_base)
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Head revision"));
                ui.text_edit_singleline(&mut self.knowledge_head)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Compare knowledge revisions",
                "Knowledge diff",
                json!({"base":self.knowledge_base,"head":self.knowledge_head}),
                !self.knowledge_base.trim().is_empty(),
            );
            let label = ui.label(translations::text(
                self.locale,
                "Changed repository-relative paths, one per line",
            ));
            ui.text_edit_multiline(&mut self.knowledge_paths)
                .labelled_by(label.id);
            self.knowledge_button(
                ui,
                ctx,
                "Inspect impact",
                "Knowledge impact",
                json!({"changed-path":self.knowledge_paths}),
                !self.knowledge_paths.trim().is_empty(),
            );
        });
    }

    pub(super) fn knowledge(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        self.knowledge_workflow.locale = self.locale;
        self.knowledge_workflow.editor.locale = self.locale;
        self.knowledge_workflow
            .ensure_scope(self.scope_id, &self.repo);
        if self.operator_catalog.is_empty() {
            if self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id
                    && operation.key.starts_with("operator_catalog:")
            }) {
                ui.horizontal(|ui| {
                    ui.spinner();
                    ui.label(translations::text(
                        self.locale,
                        "Loading knowledge actions…",
                    ));
                });
                return;
            }
            ui.label(translations::text(
                self.locale,
                "Knowledge actions have not been loaded.",
            ));
            if theme::primary_button(
                ui,
                translations::text(self.locale, "Load knowledge actions"),
            )
            .clicked()
            {
                self.refresh(ctx);
            }
            return;
        }
        let root_ready = !self.repo.trim().is_empty();
        if root_ready
            && !std::path::Path::new(&self.repo).is_dir()
            && self
                .response_error
                .as_ref()
                .is_some_and(|failure| failure.selected_project_unavailable_for(&self.repo))
        {
            let select_another = self.response_error.as_ref().is_some_and(|failure| {
                failure.render_project_unavailable(self.locale, ui, self.can_navigate())
            });
            if select_another {
                self.select_registered_project();
            }
            return;
        }
        if !root_ready {
            ui.label(translations::text(
                self.locale,
                "Select the repository root in the toolbar first.",
            ));
        }

        ui.horizontal_wrapped(|ui| {
            for (section, label) in [
                (Section::Explore, "Browse"),
                (Section::Records, "Declarations"),
                (Section::Handoffs, "Task handoffs"),
                (Section::Advanced, "Advanced"),
            ] {
                if theme::tab(
                    ui,
                    translations::text(self.locale, label),
                    self.knowledge_workflow.section == section,
                )
                .clicked()
                {
                    self.knowledge_workflow.section = section;
                }
            }
        });
        ui.add_space(4.0);
        let section = self.knowledge_workflow.section;
        let advanced_key = ui
            .scope_id()
            .with(("knowledge_advanced_panel", self.scope_id));
        let mut advanced_panel = ui.data(|data| data.get_temp::<usize>(advanced_key).unwrap_or(0));
        if section == Section::Advanced {
            ui.horizontal_wrapped(|ui| {
                for (index, label) in [
                    "Finding remediation",
                    "Setup, import & reviews",
                    "Batch operations & projection",
                    "Repository changes",
                ]
                .iter()
                .enumerate()
                {
                    if theme::tab(
                        ui,
                        translations::text(self.locale, label),
                        advanced_panel == index,
                    )
                    .clicked()
                    {
                        advanced_panel = index;
                    }
                }
            });
            ui.data_mut(|data| data.insert_temp(advanced_key, advanced_panel));
            ui.add_space(10.0);
        }
        if section == Section::Handoffs {
            self.knowledge_handoffs(ui, ctx);
            return;
        }
        if section == Section::Records {
            self.knowledge_editor(ui, ctx);
            return;
        }

        if section == Section::Explore {
            self.knowledge_search(ui, ctx);
            self.knowledge_catalog_results(ui);
        }
        if section == Section::Advanced && advanced_panel == 3 {
            self.knowledge_changes(ui, ctx);
        }

        if section == Section::Advanced && advanced_panel == 0 {
            theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Finding remediation", "Review a finding, preview its proposed repair, then create a new Agent OS task.");
            ui.add_space(8.0);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Finding ID"));
                ui.text_edit_singleline(&mut self.knowledge_finding).labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Subject digest"));
                ui.text_edit_singleline(&mut self.knowledge_subject).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview remediation",
                "Knowledge remediation preview",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject}),
                !self.knowledge_finding.trim().is_empty() && !self.knowledge_subject.trim().is_empty(),
            );
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "New Agent OS task ID"));
                ui.text_edit_singleline(&mut self.knowledge_task_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Create remediation task",
                "Knowledge remediation apply",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject,"task-id":self.knowledge_task_id}),
                !self.knowledge_finding.trim().is_empty()
                    && !self.knowledge_subject.trim().is_empty()
                    && !self.knowledge_task_id.trim().is_empty(),
            );
        });
        }

        if section == Section::Advanced && advanced_panel == 1 {
            theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Initialization, JSON import, and finding decisions", "Set up repository knowledge, import a record or record a review.");
            ui.add_space(8.0);
            theme::section(ui, translations::text(self.locale, "Initialize this repository"));
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Project UUID"));
                ui.text_edit_singleline(&mut self.knowledge_project_id).labelled_by(label.id);
                ui.label(translations::text(self.locale, "Mode"));
                let modes = [
                    ("shared", "Shared"),
                    ("review_only", "Review only"),
                    ("read_only", "Read only"),
                ];
                let selected_mode = modes
                    .iter()
                    .find_map(|(value, label)| {
                        (*value == self.knowledge_mode.as_str())
                            .then_some(translations::text(self.locale, label))
                    })
                    .unwrap_or(self.knowledge_mode.as_str());
                egui::ComboBox::from_label(translations::text(self.locale, "Knowledge mode"))
                    .selected_text(selected_mode)
                    .show_ui(ui, |ui| {
                        for (mode, label) in modes {
                            ui.selectable_value(
                                &mut self.knowledge_mode,
                                mode.into(),
                                translations::text(self.locale, label),
                            );
                        }
                    })
                    .response
                    .on_hover_text(knowledge_enum_tooltip(self.locale, &self.knowledge_mode));
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Initialization operation ID (reuse only to retry)"));
                ui.text_edit_singleline(&mut self.knowledge_init_operation_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Initialize knowledge",
                "Initialize knowledge",
                json!({"project-id":self.knowledge_project_id,"knowledge-mode":self.knowledge_mode,"operation-id":self.knowledge_init_operation_id}),
                true,
            );

            ui.add_space(14.0);
            ui.separator();
            theme::section(ui, translations::text(self.locale, "Import a knowledge record"));
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Record JSON file"));
                ui.text_edit_singleline(&mut self.knowledge_record_file).labelled_by(label.id);
                if ui.button(translations::text(self.locale, "Browse…")).clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter("JSON files", &["json"])
                        .pick_file()
                    {
                        self.knowledge_record_file = path.to_string_lossy().into_owned();
                    }
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Expected revision (blank for create)"));
                ui.text_edit_singleline(&mut self.knowledge_revision).labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Save operation ID (reuse only to retry)"));
                ui.text_edit_singleline(&mut self.knowledge_save_operation_id).labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Preview record batch",
                "Knowledge batch preview",
                json!({"record-file":self.knowledge_record_file}),
                !self.knowledge_record_file.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Save knowledge record",
                "Save knowledge record",
                json!({"record-file":self.knowledge_record_file,"expected-revision":self.knowledge_revision,"operation-id":self.knowledge_save_operation_id}),
                !self.knowledge_record_file.trim().is_empty(),
            );

            ui.add_space(14.0);
            ui.separator();
            theme::section(ui, translations::text(self.locale, "Review a finding"));
            self.knowledge_button(
                ui,
                ctx,
                "Refresh finding inbox",
                "Knowledge audit",
                json!({}),
                true,
            );
            if let Some(findings) = self
                .snapshot
                .as_ref()
                .filter(|_| self.snapshot_view == "Knowledge audit")
                .filter(|result| result["success"] == true && result["exit_code"] == 0)
                .and_then(|result| result["report"]["findings"].as_array())
            {
                ui.label(translations::text(self.locale, "Findings returned: {count}").replace("{count}", &findings.len().to_string()));
                egui::ComboBox::from_label(translations::text(self.locale, "Finding inbox"))
                    .height(300.0)
                    .selected_text(if self.knowledge_finding.is_empty() {
                        translations::text(self.locale, "Select a finding")
                    } else {
                        self.knowledge_finding.as_str()
                    })
                    .show_ui(ui, |ui| {
                        for finding in findings {
                            let (Some(id), Some(subject)) = (
                                finding["id"].as_str().filter(|id| !id.is_empty()),
                                finding["subject_digest"].as_str().filter(|digest| !digest.is_empty()),
                            ) else {
                                continue;
                            };
                            let label = format!(
                                "{} · {id}",
                                finding["type"].as_str().unwrap_or("finding")
                            );
                            if ui
                                .selectable_label(
                                    self.knowledge_finding == id
                                        && self.knowledge_subject == subject,
                                    label,
                                )
                                .clicked()
                            {
                                self.knowledge_finding = id.into();
                                self.knowledge_subject = subject.into();
                            }
                        }
                    });
            }
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Finding ID"));
                ui.text_edit_singleline(&mut self.knowledge_finding)
                    .labelled_by(label.id);
                let label = ui.label(translations::text(self.locale, "Subject digest"));
                ui.text_edit_singleline(&mut self.knowledge_subject)
                    .labelled_by(label.id);
            });
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Decision"));
                let decisions = [
                    ("acceptable", "Acceptable"),
                    ("expected", "Expected"),
                    ("confirmed_issue", "Confirmed issue"),
                    ("false_positive", "False positive"),
                    ("deferred", "Deferred"),
                ];
                let selected_decision = decisions
                    .iter()
                    .find_map(|(value, label)| {
                        (*value == self.knowledge_decision.as_str())
                            .then_some(translations::text(self.locale, label))
                    })
                    .unwrap_or(self.knowledge_decision.as_str());
                egui::ComboBox::from_label(translations::text(self.locale, "Knowledge decision"))
                    .selected_text(selected_decision)
                    .show_ui(ui, |ui| {
                        for (decision, label) in decisions {
                            ui.selectable_value(
                                &mut self.knowledge_decision,
                                decision.into(),
                                translations::text(self.locale, label),
                            );
                        }
                    });
                let label = ui.label(translations::text(self.locale, "Expected revision"));
                ui.text_edit_singleline(&mut self.knowledge_revision)
                    .labelled_by(label.id);
            });
            let label = ui.label(translations::text(self.locale, "Reason for review decision"));
            ui.text_edit_multiline(&mut self.knowledge_reason)
                .labelled_by(label.id);
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(translations::text(self.locale, "Review operation ID (reuse only to retry)"));
                ui.text_edit_singleline(&mut self.knowledge_review_operation_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Record finding review",
                "Review knowledge finding",
                json!({"finding-id":self.knowledge_finding,"subject-digest":self.knowledge_subject,"decision":self.knowledge_decision,"reason":self.knowledge_reason,"expected-revision":self.knowledge_revision,"operation-id":self.knowledge_review_operation_id}),
                !self.knowledge_finding.trim().is_empty()
                    && !self.knowledge_subject.trim().is_empty()
                    && !self.knowledge_reason.trim().is_empty(),
            );
        });
        }

        if section == Section::Advanced && advanced_panel == 2 {
            theme::card(ui).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            knowledge_heading(self.locale, ui, "Batch operations and projection", "Apply the reviewed batch, recover a save or rebuild the projection.");
            ui.add_space(8.0);
            ui.label(translations::text(self.locale, "Preview digest is captured from the latest successful preview."));
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Preview digest"));
                ui.monospace(if self.knowledge_preview_digest.is_empty() {
                    "Run preview first"
                } else {
                    &self.knowledge_preview_digest
                });
                let label = ui.label(translations::text(self.locale, "Batch operation ID (retain for recovery)"));
                ui.text_edit_singleline(&mut self.knowledge_batch_operation_id)
                    .labelled_by(label.id);
            });
            self.knowledge_button(
                ui,
                ctx,
                "Apply batch",
                "Knowledge batch apply",
                json!({"record-file":self.knowledge_record_file,"preview-digest":self.knowledge_preview_digest,"operation-id":self.knowledge_batch_operation_id}),
                !self.knowledge_record_file.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty()
                    && !self.knowledge_batch_operation_id.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Recover batch",
                "Knowledge batch recovery",
                json!({"record-file":self.knowledge_record_file,"preview-digest":self.knowledge_preview_digest,"operation-id":self.knowledge_batch_operation_id}),
                !self.knowledge_record_file.trim().is_empty()
                    && !self.knowledge_preview_digest.trim().is_empty()
                    && !self.knowledge_batch_operation_id.trim().is_empty(),
            );
            self.knowledge_button(
                ui,
                ctx,
                "Rebuild projection",
                "Rebuild knowledge projection",
                json!({}),
                true,
            );
        });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::knowledge_workflow::{ExportPreview, Outcome, ResumePreview};

    #[test]
    fn knowledge_catalog_shows_loading_only_for_its_current_scope() {
        let mut app = Desktop::new();
        let (_sender, receiver) = mpsc::channel();
        app.operations.push(RunningOperation {
            request_id: 1,
            scope_id: app.scope_id,
            key: "operator_catalog:{}".into(),
            conflict_scope: app.repo.clone(),
            label: "Operator catalog".into(),
            mutating: false,
            lifecycle_restart: false,
            receiver,
        });
        let ctx = egui::Context::default();
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(&ctx, egui::RawInput::default(), |ui| {
                app.knowledge(ui, &ctx)
            })
        };
        let loading = rendered_text(&frame(&mut app));
        assert!(loading.contains("Loading knowledge actions…"));
        assert!(!loading.contains("Load knowledge actions"));

        app.scope_id += 1;
        let idle = rendered_text(&frame(&mut app));
        assert!(idle.contains("Load knowledge actions"));
        assert!(!idle.contains("Loading knowledge actions…"));
    }

    #[test]
    fn known_knowledge_enums_have_ui_copy_and_unknown_values_stay_raw() {
        for (group, raw, expected) in [
            (KnowledgeEnum::RecordKind, "requirement", "Requirement"),
            (KnowledgeEnum::RecordKind, "process", "Process"),
            (KnowledgeEnum::RecordKind, "entity", "Entity"),
            (KnowledgeEnum::RecordKind, "feature", "Feature"),
            (KnowledgeEnum::RecordKind, "business_rule", "Business rule"),
            (KnowledgeEnum::RecordKind, "observation", "Observation"),
            (KnowledgeEnum::RecordKind, "integration", "Integration"),
            (KnowledgeEnum::RecordKind, "glossary", "Glossary term"),
            (KnowledgeEnum::RecordKind, "runbook", "Runbook"),
            (KnowledgeEnum::RecordKind, "finding", "Finding"),
            (KnowledgeEnum::RecordKind, "review", "Review record"),
            (KnowledgeEnum::RecordKind, "handoff", "Task handoff"),
            (KnowledgeEnum::RecordKind, "task", "Task record"),
            (KnowledgeEnum::RecordKind, "memory", "Memory record"),
            (KnowledgeEnum::RecordKind, "incident", "Incident record"),
            (KnowledgeEnum::RecordKind, "question", "Question record"),
            (KnowledgeEnum::Layer, "intended", "Intended behavior"),
            (KnowledgeEnum::Layer, "observed", "Observed behavior"),
            (KnowledgeEnum::Layer, "interpretation", "Interpretation"),
            (KnowledgeEnum::Freshness, "fresh", "Fresh"),
            (KnowledgeEnum::Freshness, "stale", "Stale"),
            (KnowledgeEnum::Freshness, "unknown", "Unknown"),
            (
                KnowledgeEnum::Freshness,
                "matching_sources",
                "Matching sources",
            ),
            (KnowledgeEnum::EditorMode, "shared", "Shared"),
            (KnowledgeEnum::EditorMode, "review_only", "Review only"),
            (KnowledgeEnum::EditorMode, "read_only", "Read only"),
        ] {
            assert_eq!(knowledge_enum_copy(group, raw), Some(expected));
        }
        assert_eq!(
            knowledge_enum_label(
                crate::settings::Locale::Czech,
                KnowledgeEnum::RecordKind,
                "business_rule"
            ),
            "Obchodní pravidlo"
        );
        assert_eq!(
            knowledge_enum_label(
                crate::settings::Locale::English,
                KnowledgeEnum::EditorMode,
                "review_only"
            ),
            "Review only"
        );
        for group in [
            KnowledgeEnum::RecordKind,
            KnowledgeEnum::Layer,
            KnowledgeEnum::Freshness,
            KnowledgeEnum::EditorMode,
        ] {
            assert_eq!(knowledge_enum_copy(group, "future_value"), None);
            assert_eq!(
                knowledge_enum_label(crate::settings::Locale::Czech, group, "future_value"),
                "future_value"
            );
        }
        assert_eq!(
            knowledge_enum_tooltip(crate::settings::Locale::Czech, "future_value"),
            "Uložená hodnota: future_value"
        );
    }

    fn browse_fixture() -> Desktop {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.install.root = "/nonexistent-knowledge-layout-fixture".into();
        app.repo = "/fixture-repository".into();
        (app.page, app.view) = view_destination("Knowledge").unwrap();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.operator_catalog = KNOWLEDGE_OPERATIONS
            .iter()
            .map(|name| json!({"name":name}))
            .collect();
        let project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb";
        let records: Vec<_> = [("first", "a"), ("second", "b")].into_iter().map(|(id, revision)| json!({
            "revision":revision.repeat(64), "freshness":"fresh", "record":{
                "schema_version":1,"project_id":project,"id":id,"kind":"requirement",
                "payload":{"title":"Keep source evidence with every decision", "statement":"Review the declaration and its source before changing the implementation.", "layer":"intended"},
                "provenance":{"origin_kind":"manual"},"evidence":[],"relations":[]
            }
        })).collect();
        app.knowledge_workflow.editor.observe("Knowledge catalog", &json!({
            "success":true,"exit_code":0,"report":{"project_id":project,"mode":"shared","complete":true,"records":records}
        }));
        app
    }

    #[test]
    fn selected_project_missing_has_one_recovery_action_in_knowledge() {
        let mut app = browse_fixture();
        app.repo = "/nonexistent-knowledge-ui-test-root".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.response_error = Some(crate::feedback::Failure::new(
            "Knowledge catalog",
            "[WinError 3] The system cannot find the path specified: '/nonexistent-knowledge-ui-test-root'",
        ));
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        theme::install(&ctx);
        let output = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(390.0, 700.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge(ui, &ctx),
        );
        let tree = output.platform_output.accesskit_update.unwrap();
        let labels: Vec<_> = tree
            .nodes
            .iter()
            .flat_map(|(_, node)| [node.label(), node.value()])
            .flatten()
            .collect();
        assert!(labels.contains(&"Selected project unavailable"));
        assert!(labels.contains(&"Select another project"));
        assert!(labels.contains(&"Error details"));
        assert!(!labels.contains(&"Browse all"));
    }

    #[test]
    fn selected_project_missing_renders_one_human_card_while_other_errors_stay_visible() {
        for (detail, expected) in [
            (
                "[WinError 3] The system cannot find the path specified: '/nonexistent-knowledge-ui-test-root'",
                "Selected project unavailable",
            ),
            (
                "[WinError 5] Access is denied: '/nonexistent-knowledge-ui-test-root'",
                "Request failed",
            ),
        ] {
            let mut app = browse_fixture();
            app.repo = "/nonexistent-knowledge-ui-test-root".into();
            app.knowledge_workflow
                .ensure_scope(app.scope_id, &app.repo);
            app.response_error = Some(crate::feedback::Failure::new("Knowledge catalog", detail));
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            theme::install(&ctx);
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
            let update = output.platform_output.accesskit_update.unwrap();
            let text: Vec<_> = update
                .nodes
                .iter()
                .filter_map(|(_, node)| node.label().or_else(|| node.value()))
                .collect();
            if expected == "Selected project unavailable" {
                assert!(text.contains(&expected));
                assert!(!text.contains(&"Request failed"));
                let action_count = update
                    .nodes
                    .iter()
                    .filter(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some("Select another project")
                    })
                    .count();
                assert_eq!(action_count, 1);
            } else {
                assert!(text.contains(&expected));
            }
        }
    }

    #[test]
    fn knowledge_record_preview_status_copy_uses_czech_locale() {
        let mut app = browse_fixture();
        app.locale = crate::settings::Locale::Czech;
        app.knowledge_workflow.section = Section::Records;
        app.knowledge_workflow.editor.preview = Some(editor::Preview {
            digest: "a".repeat(64),
            record: json!({"payload":{"title":"Ukázkový záznam","statement":"Ukázkové tvrzení"}}),
            revision: String::new(),
            writable: false,
        });
        let context = egui::Context::default();
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1100.0, 900.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge(ui, &context),
        );
        let text = rendered_text(&output);

        assert!(text.contains("V tomto repozitáři vytvoří novou deklaraci."));
        assert!(text
            .contains("Znalostní báze repozitáře je pouze pro čtení. Tento náhled nelze uložit."));
        assert!(!text.contains("Creates a new declaration in this repository."));
        assert!(!text.contains("Repository knowledge is read only."));
    }

    #[test]
    fn browse_keeps_search_and_first_statement_visible_in_the_compact_window() {
        for size in [
            egui::vec2(390.0, 700.0),
            egui::vec2(800.0, 500.0),
            egui::vec2(1200.0, 760.0),
        ] {
            let mut app = browse_fixture();
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    },
                    |ui| app.render_ui(ui),
                )
            };
            let _ = frame(&mut app);
            let output = frame(&mut app);
            let tree = output.platform_output.accesskit_update.as_ref().unwrap();
            for label in [
                "Browse",
                "Declarations",
                "Task handoffs",
                "Advanced",
                "Search knowledge",
                "Browse all",
                "Index tools",
            ] {
                let bounds = tree
                    .nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing {label}"));
                assert!(
                    bounds.x0 >= 0.0 && bounds.x1 <= size.x as f64 && bounds.y1 <= size.y as f64,
                    "{label}: {bounds:?}"
                );
            }
            let button_bounds = |label| {
                tree.nodes
                    .iter()
                    .find(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button && node.label() == Some(label)
                    })
                    .and_then(|(_, node)| node.bounds())
                    .unwrap_or_else(|| panic!("Missing {label}"))
            };
            let search_bounds = button_bounds("Search knowledge");
            let browse_bounds = button_bounds("Browse all");
            assert!(
                browse_bounds.y0 >= search_bounds.y1,
                "Browse all must follow Search: search={search_bounds:?}, browse={browse_bounds:?}"
            );
            let statement =
                "Review the declaration and its source before changing the implementation.";
            let statement_layouts: Vec<_> = output
                .shapes
                .iter()
                .filter_map(|shape| match &shape.shape {
                    egui::Shape::Text(text) if text.galley.text() == statement => Some((
                        text.galley.rect.translate(text.pos.to_vec2()),
                        shape.clip_rect,
                    )),
                    _ => None,
                })
                .collect();
            let visible = statement_layouts
                .iter()
                .any(|(text, clip)| clip.contains_rect(*text));
            assert!(
                visible,
                "The first statement must be painted inside its clip at {size:?}: {statement_layouts:?}"
            );
            assert!(!rendered_text(&output).contains("Base revision"));
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn knowledge_browse_availability_reason_is_accessible_without_duplicate_noise() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            for (action_unavailable, action_available, query, root_ready, reason) in [
                (
                    "Browse all",
                    vec!["Knowledge query"],
                    "",
                    true,
                    Some("This action is not available in the loaded Hub operator catalog."),
                ),
                (
                    "Search knowledge",
                    vec!["Knowledge catalog"],
                    "exact query",
                    true,
                    Some("This action is not available in the loaded Hub operator catalog."),
                ),
                (
                    "Browse all",
                    vec![],
                    "exact query",
                    true,
                    Some("This action is not available in the loaded Hub operator catalog."),
                ),
                ("Browse all", vec![], "exact query", false, None),
                (
                    "Search knowledge",
                    vec!["Knowledge catalog"],
                    "",
                    true,
                    None,
                ),
            ] {
                let mut app = browse_fixture();
                app.locale = locale;
                app.operator_catalog = action_available
                    .iter()
                    .map(|name| json!({"name":name}))
                    .collect();
                if app.operator_catalog.is_empty() {
                    // Empty means the operator catalog has not loaded at all;
                    // keep this fixture in the loaded-but-partial state.
                    app.operator_catalog
                        .push(json!({"name":"Unrelated operator action"}));
                }
                app.knowledge_query = query.to_owned();
                if !root_ready {
                    app.repo.clear();
                }
                let ctx = egui::Context::default();
                theme::install(&ctx);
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
                        |ui| app.render_ui(ui),
                    )
                };
                let _ = frame(&mut app, vec![]);
                let output = frame(&mut app, vec![]);
                let tree = output.platform_output.accesskit_update.as_ref().unwrap();
                let count_text = |text: &str| {
                    tree.nodes
                        .iter()
                        .filter(|(_, node)| {
                            node.role() == egui::accesskit::Role::Label
                                && node.value() == Some(text)
                        })
                        .count()
                };
                if !root_ready {
                    let recovery = match locale {
                        crate::settings::Locale::English => "Select registered project…",
                        crate::settings::Locale::Czech => "Vybrat registrovaný projekt…",
                    };
                    assert!(tree.nodes.iter().any(|(_, node)| {
                        node.role() == egui::accesskit::Role::Button
                            && node.label() == Some(recovery)
                            && !node.is_disabled()
                    }));
                    assert!(!tree.nodes.iter().any(|(_, node)| {
                        node.label() == Some(translations::text(locale, action_unavailable))
                    }));
                }
                if let Some(reason) = reason {
                    let translated_reason = translations::text(locale, reason);
                    assert_eq!(
                        count_text(translated_reason),
                        1,
                        "{locale:?}, {action_unavailable}, {action_available:?}: expected one accessible reason: {translated_reason}"
                    );
                    let reason_bounds = tree
                        .nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Label
                                && node.value() == Some(translated_reason)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .expect("Accessible action reason");
                    let action_label = translations::text(locale, action_unavailable);
                    let action_bounds = tree
                        .nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(action_label)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .expect("Unavailable action button");
                    let vertical_gap = if reason_bounds.y1 < action_bounds.y0 {
                        action_bounds.y0 - reason_bounds.y1
                    } else if action_bounds.y1 < reason_bounds.y0 {
                        reason_bounds.y0 - action_bounds.y1
                    } else {
                        0.0
                    };
                    assert!(
                        vertical_gap <= 48.0,
                        "{locale:?}, {action_unavailable}: reason must stay beside its action: reason={reason_bounds:?}, action={action_bounds:?}"
                    );
                } else {
                    assert_eq!(
                        count_text(translations::text(
                            locale,
                            "This action is not available in the loaded Hub operator catalog.",
                        )),
                        0
                    );
                }
                if root_ready {
                    let statement =
                        "Review the declaration and its source before changing the implementation.";
                    assert!(
                        output.shapes.iter().any(|shape| match &shape.shape {
                            egui::Shape::Text(text) if text.galley.text() == statement => {
                                shape
                                    .clip_rect
                                    .contains_rect(text.galley.rect.translate(text.pos.to_vec2()))
                            }
                            _ => false,
                        }),
                        "The first statement must remain visible with the available Browse control"
                    );
                }
                if root_ready {
                    let translated_button = translations::text(locale, action_unavailable);
                    let bounds = tree
                        .nodes
                        .iter()
                        .find(|(_, node)| {
                            node.role() == egui::accesskit::Role::Button
                                && node.label() == Some(translated_button)
                        })
                        .and_then(|(_, node)| node.bounds())
                        .expect("Unavailable action button");
                    let pos = egui::pos2(
                        ((bounds.x0 + bounds.x1) / 2.0) as f32,
                        ((bounds.y0 + bounds.y1) / 2.0) as f32,
                    );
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
                }
                assert!(app.pending.is_none() && app.operations.is_empty());
            }
        }
    }

    #[test]
    fn knowledge_sources_expose_paths_and_unavailable_references_accessibly() {
        for locale in [
            crate::settings::Locale::English,
            crate::settings::Locale::Czech,
        ] {
            let context = egui::Context::default();
            context.enable_accesskit();
            let record = json!({
                "evidence":[
                    {"path":"src/main.rs","start_line":7,"end_line":9},
                    {"start_line":20,"end_line":21}
                ],
                "relations":[]
            });
            let frame = |events| {
                crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(800.0, 500.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| knowledge_sources(locale, ui, &record, Some("stale")),
                )
            };
            let collapsed = frame(vec![]);
            let tree = collapsed.platform_output.accesskit_update.as_ref().unwrap();
            let bounds = tree
                .nodes
                .iter()
                .find(|(_, node)| {
                    node.label() == Some(translations::text(locale, "Sources and relationships"))
                })
                .and_then(|(_, node)| node.bounds())
                .expect("Sources and relationships disclosure");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
            let _ = frame(vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ]);
            let opened = frame(vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: false,
                    modifiers: egui::Modifiers::NONE,
                },
            ]);
            let tree = opened.platform_output.accesskit_update.as_ref().unwrap();
            let line = translations::text(locale, "lines {start}–{end}")
                .replace("{start}", "7")
                .replace("{end}", "9");
            for expected in [
                "src/main.rs".to_owned(),
                line,
                translations::text(locale, "Source path unavailable").to_owned(),
            ] {
                assert!(
                    tree.nodes.iter().any(|(_, node)| {
                        node.label() == Some(expected.as_str())
                            || node.value() == Some(expected.as_str())
                    }),
                    "Missing accessible source detail: {expected}"
                );
            }
        }
    }

    #[test]
    fn browse_replaces_previous_hits_during_loading_and_after_failure() {
        let mut app = browse_fixture();
        let ctx = egui::Context::default();
        let frame = |app: &mut Desktop| {
            rendered_text(&crate::run_ui_frame(
                &ctx,
                egui::RawInput::default(),
                |ui| app.knowledge_catalog_results(ui),
            ))
        };
        let mut hit = app.knowledge_workflow.editor.records[0].clone();
        hit["record"]["payload"]["title"] = json!("Previous search hit");
        let query = "Knowledge query";
        let catalog = "Knowledge catalog";
        let observe = |app: &mut Desktop, label: &str, body: Value| {
            app.knowledge_workflow
                .observe(app.scope_id, &app.repo, label, &body);
        };
        let search =
            |records: Vec<Value>| json!({"success":true,"complete":true,"records":records});
        observe(&mut app, query, search(vec![hit]));
        assert!(frame(&mut app).contains("Previous search hit"));

        for (operation, loading) in [
            (query, "Searching declarations…"),
            (catalog, "Loading declaration catalog…"),
        ] {
            let (_sender, receiver) = std::sync::mpsc::channel();
            app.operations.push(crate::RunningOperation {
                request_id: 1,
                scope_id: app.scope_id,
                key: operation.into(),
                conflict_scope: app.repo.clone(),
                label: operation.into(),
                mutating: false,
                lifecycle_restart: false,
                receiver,
            });
            let text = frame(&mut app);
            assert!(text.contains(loading) && !text.contains("Previous search hit"));
            app.operations.clear();
        }

        app.knowledge_workflow
            .observe_error(app.scope_id, &app.repo, query, "Read interrupted");
        let failed = frame(&mut app);
        assert!(
            failed.contains("Could not load declarations") && failed.contains("Read interrupted")
        );
        assert!(!failed.contains("Previous search hit"));
        observe(&mut app, query, search(vec![]));
        let empty = frame(&mut app);
        assert!(empty.contains("No matching declarations") && !empty.contains("Read interrupted"));

        observe(
            &mut app,
            catalog,
            json!({"success":false,"error":"Catalog unavailable"}),
        );
        let failed = frame(&mut app);
        assert!(
            failed.contains("Catalog unavailable") && !failed.contains("Repository declarations")
        );
        let records = app.knowledge_workflow.editor.records.clone();
        observe(
            &mut app,
            catalog,
            json!({"success":true,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared","complete":true,"records":records}),
        );
        let catalog = frame(&mut app);
        assert!(
            catalog.contains("Repository declarations") && !catalog.contains("Catalog unavailable")
        );
        assert_eq!(app.knowledge_workflow.editor.records, records);
    }

    #[test]
    fn search_enter_preserves_exact_query_scope_and_catalog_authority() {
        for registered in [true, false] {
            let mut app = browse_fixture();
            // A reviewed test-catalog operation keeps the real keyboard request
            // observable before transport, without spawning a backend process.
            app.operator_catalog = if registered {
                vec![
                    json!({"name":"Knowledge query","requires_confirmation":true,"requires_root":true}),
                ]
            } else {
                vec![]
            };
            app.knowledge_query = "Přihlášení / exact=literal".into();
            app.knowledge_limit = 7;
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let frame = |app: &mut Desktop, events| {
                crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(700.0, 300.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ui| app.knowledge_search(ui, &ctx),
                )
            };
            let output = frame(&mut app, vec![]);
            let bounds = output
                .platform_output
                .accesskit_update
                .unwrap()
                .nodes
                .into_iter()
                .find(|(_, node)| node.value() == Some("Přihlášení / exact=literal"))
                .and_then(|(_, node)| node.bounds())
                .expect("Search field");
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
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
            frame(
                &mut app,
                vec![egui::Event::Key {
                    key: egui::Key::Enter,
                    physical_key: Some(egui::Key::Enter),
                    pressed: true,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                }],
            );
            if registered {
                let pending = app
                    .pending
                    .as_ref()
                    .expect("Enter should use the registered operator path");
                assert_eq!(pending.label, "Knowledge query");
                assert_eq!(pending.payload["args"]["root"], "/fixture-repository");
                assert_eq!(
                    pending.payload["args"]["fields"],
                    json!({"query":"Přihlášení / exact=literal","limit":"7"})
                );
            } else {
                assert!(app.pending.is_none());
            }
            assert!(app.operations.is_empty());
        }
    }

    #[test]
    fn equal_title_result_actions_select_the_exact_record_and_revision() {
        for search in [false, true] {
            assert_equal_title_result_action(search);
        }
    }

    fn assert_equal_title_result_action(search: bool) {
        let mut app = browse_fixture();
        if search {
            let editor = std::mem::take(&mut app.knowledge_workflow.editor);
            app.knowledge_workflow.observe(
                app.scope_id,
                &app.repo,
                "Knowledge query",
                &json!({"success":true,"complete":true,"project_id":editor.project_id,
                    "mode":editor.mode,"records":editor.records}),
            );
            assert!(!app.knowledge_workflow.editor.loaded);
            assert!(app.knowledge_workflow.editor.records.is_empty());
        }
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(800.0, 1000.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.knowledge_catalog_results(ui),
            )
        };
        let output = frame(&mut app, vec![]);
        let mut buttons: Vec<_> = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .filter(|(_, node)| {
                node.role() == egui::accesskit::Role::Button
                    && node.label() == Some("Edit this declaration")
            })
            .filter_map(|(_, node)| node.bounds())
            .collect();
        buttons.sort_by(|left, right| left.y0.total_cmp(&right.y0));
        assert_eq!(buttons.len(), 2);
        let second = buttons[1];
        let pos = egui::pos2(
            ((second.x0 + second.x1) / 2.0) as f32,
            ((second.y0 + second.y1) / 2.0) as f32,
        );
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
        let draft = app
            .knowledge_workflow
            .editor
            .draft
            .as_ref()
            .expect("Selected declaration");
        assert_eq!(draft.record["id"], "second");
        assert_eq!(draft.revision, "b".repeat(64));
        assert_eq!(app.knowledge_workflow.editor.mode, "shared");
        assert!(app.knowledge_workflow.section == Section::Records);
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn advanced_review_controls_localize_labels_without_changing_values() {
        let mut app = browse_fixture();
        app.locale = crate::settings::Locale::Czech;
        app.knowledge_workflow.section = Section::Advanced;
        app.knowledge_mode = "review_only".into();
        app.knowledge_decision = "confirmed_issue".into();
        app.snapshot_view = "Knowledge audit".into();
        app.snapshot = Some(json!({
            "success":true,
            "exit_code":0,
            "report":{"findings":[{
                "id":"finding-1",
                "subject_digest":"subject-1",
                "type":"missing_source"
            }]}
        }));

        let context = egui::Context::default();
        for (mode, mode_label) in [
            ("shared", "Sdílený"),
            ("review_only", "Pouze pro kontrolu"),
            ("read_only", "Pouze pro čtení"),
        ] {
            for (decision, decision_label) in [
                ("acceptable", "Přijatelné"),
                ("expected", "Očekávané"),
                ("confirmed_issue", "Potvrzený problém"),
                ("false_positive", "Falešně pozitivní"),
                ("deferred", "Odložené"),
            ] {
                app.knowledge_mode = mode.into();
                app.knowledge_decision = decision.into();
                let output = crate::run_ui_frame(
                    &context,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(1100.0, 1800.0),
                        )),
                        ..Default::default()
                    },
                    |ui| {
                        let key = ui
                            .scope_id()
                            .with(("knowledge_advanced_panel", app.scope_id));
                        ui.data_mut(|data| data.insert_temp(key, 1_usize));
                        app.knowledge(ui, &context);
                    },
                );

                let text = rendered_text(&output);
                for expected in [
                    "Režim znalostní báze",
                    mode_label,
                    "Doručená pošta nálezů",
                    "Vyberte nález",
                    "Rozhodnutí o znalostní bázi",
                    decision_label,
                ] {
                    assert!(text.contains(expected), "Missing {expected}: {text}");
                }
                assert!(!text.contains(mode), "{text}");
                assert!(!text.contains(decision), "{text}");
                assert_eq!(app.knowledge_mode, mode);
                assert_eq!(app.knowledge_decision, decision);
            }
        }

        app.knowledge_mode = "future_mode".into();
        app.knowledge_decision = "future_decision".into();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            let key = ui
                .scope_id()
                .with(("knowledge_advanced_panel", app.scope_id));
            ui.data_mut(|data| data.insert_temp(key, 1_usize));
            app.knowledge(ui, &context);
        });
        let text = rendered_text(&output);
        assert!(text.contains("future_mode") && text.contains("future_decision"));
        assert_eq!(app.knowledge_mode, "future_mode");
        assert_eq!(app.knowledge_decision, "future_decision");
    }

    #[test]
    fn advanced_panels_keep_operations_reachable_and_preserve_inputs() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-knowledge".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        app.knowledge_workflow.section = Section::Advanced;
        app.knowledge_finding = "finding-to-review".into();
        app.knowledge_record_file = "/fixture/reviewed.json".into();
        app.operator_catalog = KNOWLEDGE_OPERATIONS
            .iter()
            .map(|name| json!({"name":name}))
            .collect();
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let frame = |app: &mut Desktop, events: Vec<egui::Event>| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1100.0, 1800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.knowledge(ui, &ctx),
            )
        };
        for (tab, actions) in [
            (
                "Finding remediation",
                &["Preview remediation", "Create remediation task"][..],
            ),
            (
                "Setup, import & reviews",
                &[
                    "Initialize knowledge",
                    "Preview record batch",
                    "Save knowledge record",
                    "Refresh finding inbox",
                    "Record finding review",
                ][..],
            ),
            (
                "Batch operations & projection",
                &["Apply batch", "Recover batch", "Rebuild projection"][..],
            ),
            (
                "Repository changes",
                &["Compare knowledge revisions", "Inspect impact"][..],
            ),
        ] {
            let output = frame(&mut app, vec![]);
            let update = output.platform_output.accesskit_update.unwrap();
            let bounds = update
                .nodes
                .iter()
                .find_map(|(_, node)| {
                    (node.label() == Some(tab) && node.role() == egui::accesskit::Role::Button)
                        .then(|| node.bounds())
                        .flatten()
                })
                .unwrap_or_else(|| panic!("Missing panel selector: {tab}"));
            let pos = egui::pos2(
                ((bounds.x0 + bounds.x1) / 2.0) as f32,
                ((bounds.y0 + bounds.y1) / 2.0) as f32,
            );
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
            let output = frame(&mut app, vec![]);
            let update = output.platform_output.accesskit_update.unwrap();
            for action in actions {
                assert!(
                    update
                        .nodes
                        .iter()
                        .any(|(_, node)| node.label() == Some(action)),
                    "Missing operation {action} in {tab}"
                );
            }
            assert_eq!(app.knowledge_finding, "finding-to-review");
            assert_eq!(app.knowledge_record_file, "/fixture/reviewed.json");
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    fn rendered_text(output: &egui::FullOutput) -> String {
        fn collect(shape: &egui::epaint::Shape, text: &mut Vec<String>) {
            match shape {
                egui::epaint::Shape::Text(shape) => text.push(shape.galley.text().to_owned()),
                egui::epaint::Shape::Vec(shapes) => {
                    for shape in shapes {
                        collect(shape, text);
                    }
                }
                _ => {}
            }
        }
        let mut text = Vec::new();
        for shape in &output.shapes {
            collect(&shape.shape, &mut text);
        }
        text.join("\n")
    }

    fn editor_frame(
        app: &mut Desktop,
        context: &egui::Context,
        events: Vec<egui::Event>,
    ) -> egui::FullOutput {
        crate::run_ui_frame(
            context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(800.0, 900.0),
                )),
                events,
                ..Default::default()
            },
            |ui| app.knowledge_editor(ui, context),
        )
    }

    fn click_editor_control(app: &mut Desktop, context: &egui::Context, text: &str) {
        let output = editor_frame(app, context, vec![]);
        let update = output.platform_output.accesskit_update.unwrap();
        let bounds = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label().or_else(|| node.value()) == Some(text)
                    && matches!(
                        node.role(),
                        egui::accesskit::Role::Button
                            | egui::accesskit::Role::ComboBox
                            | egui::accesskit::Role::ListBoxOption
                    ))
                .then(|| node.bounds().unwrap())
            })
            .unwrap_or_else(|| {
                panic!(
                    "Missing interactive {text}: {:?}",
                    update
                        .nodes
                        .iter()
                        .map(|(_, node)| (node.role(), node.label(), node.value()))
                        .collect::<Vec<_>>()
                )
            });
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            let _ = editor_frame(
                app,
                context,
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
    fn declaration_switch_confirmation_keeps_or_discards_only_after_a_real_choice() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        let project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb";
        let records: Vec<_> = ["first", "second"]
            .iter()
            .map(|id| {
                json!({
                    "revision":"a".repeat(64), "record":{"schema_version":1,"project_id":project,
                        "id":id,"kind":"business_rule","payload":{"title":format!("{id} declaration"),
                            "statement":"Saved declaration text","layer":"intended"},
                        "provenance":{"origin_kind":"manual"},"evidence":[],"relations":[]}
                })
            })
            .collect();
        app.knowledge_workflow.editor.observe(
            "Knowledge catalog",
            &json!({
                "success":true,"exit_code":0,"report":{"project_id":project,"mode":"shared",
                    "complete":true,"records":records}
            }),
        );
        app.knowledge_workflow.editor.select(0);
        app.knowledge_workflow
            .editor
            .draft
            .as_mut()
            .unwrap()
            .statement = "My unsaved declaration text".into();
        let context = egui::Context::default();
        theme::install(&context);
        context.enable_accesskit();

        click_editor_control(&mut app, &context, "first declaration");
        click_editor_control(&mut app, &context, "second declaration · Business rule");
        assert_eq!(
            app.knowledge_workflow.editor.pending_selection_title(),
            Some("second declaration")
        );
        assert_eq!(
            app.knowledge_workflow.editor.draft.as_ref().unwrap().record["id"],
            "first"
        );
        let output = editor_frame(&mut app, &context, vec![]);
        assert!(rendered_text(&output).contains("Unsaved declaration changes"));
        assert!(rendered_text(&output).contains("Continue to: second declaration"));
        click_editor_control(&mut app, &context, "Keep editing");
        assert!(app
            .knowledge_workflow
            .editor
            .pending_selection_title()
            .is_none());
        assert_eq!(
            app.knowledge_workflow
                .editor
                .draft
                .as_ref()
                .unwrap()
                .statement,
            "My unsaved declaration text"
        );

        click_editor_control(&mut app, &context, "New declaration");
        assert_eq!(
            app.knowledge_workflow.editor.pending_selection_title(),
            Some("New declaration")
        );
        assert_eq!(
            app.knowledge_workflow
                .editor
                .draft
                .as_ref()
                .unwrap()
                .statement,
            "My unsaved declaration text"
        );
        click_editor_control(&mut app, &context, "Discard and continue");
        let draft = app.knowledge_workflow.editor.draft.as_ref().unwrap();
        assert!(draft.new_record && draft.title.is_empty() && draft.statement.is_empty());
        assert_ne!(draft.record["id"], "first");
        assert!(app
            .knowledge_workflow
            .editor
            .pending_selection_title()
            .is_none());
        assert!(!app.knowledge_workflow.editor.has_unsaved_changes());
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn duplicate_choices_keep_their_distinct_label_when_selected() {
        use crate::knowledge_workflow::Choice;

        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        app.knowledge_workflow.ensure_scope(app.scope_id, &app.repo);
        let choice = |id: &str| Choice {
            id: id.into(),
            title: "Continue the review".into(),
            status: "active".into(),
            detail: json!({}),
        };
        app.knowledge_workflow.tasks = vec![choice("task-A12345678"), choice("task-B12345678")];
        app.knowledge_workflow.handoffs =
            vec![choice("handoff-C12345678"), choice("handoff-D12345678")];
        app.knowledge_workflow.tasks_loaded = true;
        app.knowledge_workflow.handoffs_loaded = true;
        app.knowledge_workflow.select_task("task-B12345678");
        app.knowledge_workflow.select_handoff("handoff-C12345678");
        let context = egui::Context::default();
        for reverse in [false, true] {
            if reverse {
                app.knowledge_workflow.tasks.reverse();
                app.knowledge_workflow.handoffs.reverse();
            }
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 1600.0),
                    )),
                    ..Default::default()
                },
                |ui| app.knowledge_handoffs(ui, &context),
            );
            let text = rendered_text(&output);
            let task_ordinal = if reverse { 1 } else { 2 };
            let handoff_ordinal = if reverse { 2 } else { 1 };
            assert!(
                text.contains(&format!(
                    "Continue the review · active · option {task_ordinal} of 2"
                )),
                "{text}"
            );
            assert!(
                text.contains(&format!(
                    "Continue the review · previously active · option {handoff_ordinal} of 2"
                )),
                "{text}"
            );
            assert!(text.contains("Source task") && text.contains("Shared handoff"));
            assert_eq!(
                app.knowledge_workflow.begin_export_preview().unwrap()["task-id"],
                "task-B12345678"
            );
            assert_eq!(
                app.knowledge_workflow.begin_resume_preview().unwrap()["handoff-id"],
                "handoff-C12345678"
            );
            assert!(app.operations.is_empty() && app.pending.is_none());
        }
    }

    #[test]
    fn export_and_resume_results_render_together_without_widget_id_clashes() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "/fixture-repository".into();
        let workflow = &mut app.knowledge_workflow;
        workflow.ensure_scope(app.scope_id, &app.repo);
        workflow.export_preview = Some(ExportPreview {
            task_id: "original-task".into(),
            handoff_id: "shared-handoff".into(),
            revision: String::new(),
            digest: "a".repeat(64),
            operation_id: "export-operation".into(),
            historical: false,
            record: json!({"payload":{"contract":{"goal":"Review the desktop"}}}),
            applied: true,
        });
        workflow.resume_preview = Some(ResumePreview {
            handoff_id: "shared-handoff".into(),
            revision: "b".repeat(64),
            digest: "c".repeat(64),
            task_id: "created-task".into(),
            allowed: true,
            detail: json!({"contract":{"goal":"Continue the desktop review"}}),
            applied: true,
        });
        workflow.export_outcome = Some(Outcome {
            confirmed: true,
            message: "Export was confirmed.".into(),
            detail: json!({"success":true}),
        });
        workflow.resume_outcome = Some(Outcome {
            confirmed: true,
            message: "Resume was confirmed.".into(),
            detail: json!({"success":true}),
        });
        let context = egui::Context::default();
        context.options_mut(|options| options.warn_on_id_clash = true);
        let output = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 2200.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge_handoffs(ui, &context),
        );
        let text = rendered_text(&output);
        assert!(text.contains("Export was confirmed.") && text.contains("Resume was confirmed."));
        assert_eq!(text.matches("Bound review receipt").count(), 2, "{text}");
        assert_eq!(text.matches("Response details").count(), 2, "{text}");
        assert!(
            !text.contains("use of") || !text.contains(" ID "),
            "egui reported a duplicate ID:\n{text}"
        );
        app.knowledge_workflow.observe(
            app.scope_id,
            &app.repo,
            RESUMED_TASK_LABEL,
            &json!({
                "success":true, "task":{"task_id":"created-task", "status":"blocked",
                    "contract":{"goal":"Continue the desktop review"}}
            }),
        );
        let checked = crate::run_ui_frame(
            &context,
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(1200.0, 2200.0),
                )),
                ..Default::default()
            },
            |ui| app.knowledge_handoffs(ui, &context),
        );
        let checked_text = rendered_text(&checked);
        assert!(checked_text.contains("Created task checked in this repository."));
        assert!(checked_text.contains("Goal: Continue the desktop review"));
        assert!(checked_text.contains("Current state: Blocked."));
        assert!(!checked_text.contains("Resume was confirmed."));
        assert!(checked_text.contains("Export was confirmed."));
        assert!(!checked_text.contains("use of") || !checked_text.contains(" ID "));
        assert!(app.operations.is_empty() && app.pending.is_none());
    }

    #[test]
    fn receipt_expansion_is_scoped_and_stays_with_its_workflow_when_reordered() {
        let context = egui::Context::default();
        context.global_style_mut(|style| style.animation_time = 0.0);
        let receipts = [
            (KnowledgeResultScope::Record, "Record receipt details only"),
            (KnowledgeResultScope::Export, "Export receipt details only"),
            (KnowledgeResultScope::Resume, "Resume receipt details only"),
        ];
        let mut ids = Vec::new();
        let _ = crate::run_ui_frame(&context, Default::default(), |ui| {
            for (scope, label) in receipts {
                ids.push(
                    handoff_preview_details(
                        crate::settings::Locale::English,
                        ui,
                        scope,
                        "Bound review receipt",
                        &[(label, "fixture")],
                    )
                    .id,
                );
            }
        });
        assert_ne!(ids[0], ids[1]);
        assert_ne!(ids[0], ids[2]);
        assert_ne!(ids[1], ids[2]);
        let mut export = egui::collapsing_header::CollapsingState::load(&context, ids[1]).unwrap();
        export.set_open(true);
        export.store(&context);
        let mut reordered_ids = Vec::new();
        let output = crate::run_ui_frame(&context, Default::default(), |ui| {
            for (scope, label) in [receipts[2], receipts[0], receipts[1]] {
                reordered_ids.push(
                    handoff_preview_details(
                        crate::settings::Locale::English,
                        ui,
                        scope,
                        "Bound review receipt",
                        &[(label, "fixture")],
                    )
                    .id,
                );
            }
        });
        assert_eq!(reordered_ids, [ids[2], ids[0], ids[1]]);
        let text = rendered_text(&output);
        assert!(text.contains("Export receipt details only"), "{text}");
        assert!(!text.contains("Record receipt details only"));
        assert!(!text.contains("Resume receipt details only"));
    }

    #[test]
    fn knowledge_actions_explain_why_they_are_disabled() {
        assert_eq!(
            knowledge_action_disabled_reason(false, false, false, false),
            Some("Select a repository root before using this action.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, false, true),
            Some("This action is not available in the loaded Hub operator catalog.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, true, false),
            Some("Choose an operation ID that is not assigned to another mutation.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, false, true, true),
            Some("Complete the required fields above to enable this action.")
        );
        assert_eq!(
            knowledge_action_disabled_reason(true, true, true, true),
            None
        );
    }
}
