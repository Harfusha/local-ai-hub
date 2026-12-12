use super::*;
#[path = "i18n/changes.rs"]
mod translations;

use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;

const REVIEW_MODES: &[(&str, &str)] = &[
    ("summary", "Change groups"),
    ("details", "Files & hunks"),
    ("semantic", "Suggested commit messages"),
    ("pr", "Pull request summary"),
    ("release", "Release summary"),
];

#[derive(Clone, Default)]
struct CommitStepUi {
    paths: Vec<String>,
    hunks: BTreeMap<String, Vec<String>>,
    message: String,
}

#[derive(Clone, Default)]
enum ChangePage {
    #[default]
    First,
    Observation(String),
    Projection { offset: i64, revision: String },
}

impl ChangePage {
    fn next(snapshot: &Value) -> Option<Self> {
        if let Some(token) = snapshot["continuation_token"]
            .as_str()
            .filter(|token| !token.is_empty())
        {
            return Some(Self::Observation(token.to_owned()));
        }
        Some(Self::Projection {
            offset: snapshot["next_offset"].as_i64()?,
            revision: snapshot["observed_change_set_id"]
                .as_str()
                .filter(|revision| !revision.is_empty())?
                .to_owned(),
        })
    }
}

#[derive(Clone)]
pub(crate) struct State {
    change_page: ChangePage,
    change_mode: String,
    change_base: String,
    change_head: String,
    selected_change_paths: BTreeSet<String>,
    change_path_catalog: BTreeMap<String, String>,
    change_catalog_revision: String,
    change_stage_hunks: BTreeMap<String, BTreeSet<String>>,
    change_revision: String,
    change_tree: String,
    change_stage_preview_ready: bool,
    change_mixed: bool,
    change_operation: String,
    selected_annotation_atoms: BTreeSet<String>,
    change_annotation_actor: String,
    change_annotation_task: String,
    change_annotation_status: String,
    change_sequence_steps: Vec<CommitStepUi>,
    change_staged_hunk_catalog: BTreeMap<String, Vec<String>>,
    change_unstaged_hunk_catalog: BTreeMap<String, Vec<String>>,
    change_verification_environment: String,
    change_verification_commands: Vec<Vec<String>>,
    change_preview_digest: String,
}

impl Default for State {
    fn default() -> Self {
        Self {
            change_page: ChangePage::First,
            change_mode: "summary".into(),
            change_base: String::new(),
            change_head: "HEAD".into(),
            selected_change_paths: BTreeSet::new(),
            change_path_catalog: BTreeMap::new(),
            change_catalog_revision: String::new(),
            change_stage_hunks: BTreeMap::new(),
            change_revision: String::new(),
            change_tree: String::new(),
            change_stage_preview_ready: false,
            change_mixed: false,
            change_operation: String::new(),
            selected_annotation_atoms: BTreeSet::new(),
            change_annotation_actor: String::new(),
            change_annotation_task: String::new(),
            change_annotation_status: "reviewed".into(),
            change_sequence_steps: Vec::new(),
            change_staged_hunk_catalog: BTreeMap::new(),
            change_unstaged_hunk_catalog: BTreeMap::new(),
            change_verification_environment: String::new(),
            change_verification_commands: Vec::new(),
            change_preview_digest: String::new(),
        }
    }
}

impl State {
    pub(crate) fn has_draft(&self) -> bool {
        self.change_mode != "summary"
            || !self.change_base.is_empty()
            || self.change_head != "HEAD"
            || self.change_mixed
            || !self.change_operation.is_empty()
            || !self.selected_change_paths.is_empty()
            || !self.change_stage_hunks.is_empty()
            || !self.selected_annotation_atoms.is_empty()
            || !self.change_annotation_actor.is_empty()
            || !self.change_annotation_task.is_empty()
            || self.change_annotation_status != "reviewed"
            || !self.change_sequence_steps.is_empty()
            || !self.change_verification_environment.is_empty()
            || !self.change_verification_commands.is_empty()
    }

    pub(crate) fn estimated_bytes(&self) -> usize {
        let page_bytes = match &self.change_page {
            ChangePage::First => 0,
            ChangePage::Observation(token) => token.len(),
            ChangePage::Projection { revision, .. } => revision.len(),
        };
        self.change_base.len()
            + self.change_head.len()
            + page_bytes
            + self.change_mode.len()
            + self.change_operation.len()
            + self.change_revision.len()
            + self.change_tree.len()
            + self.change_catalog_revision.len()
            + self.change_annotation_actor.len()
            + self.change_annotation_task.len()
            + self.change_annotation_status.len()
            + self.change_verification_environment.len()
            + self.change_preview_digest.len()
            + self
                .change_path_catalog
                .iter()
                .map(|(path, status)| path.len() + status.len())
                .sum::<usize>()
            + self
                .change_staged_hunk_catalog
                .iter()
                .chain(&self.change_unstaged_hunk_catalog)
                .map(|(path, ids)| path.len() + ids.iter().map(String::len).sum::<usize>())
                .sum::<usize>()
            + self
                .change_stage_hunks
                .iter()
                .map(|(path, ids)| path.len() + ids.iter().map(String::len).sum::<usize>())
                .sum::<usize>()
            + self
                .selected_change_paths
                .iter()
                .chain(&self.selected_annotation_atoms)
                .map(String::len)
                .sum::<usize>()
            + self
                .change_sequence_steps
                .iter()
                .map(|step| {
                    step.message.len()
                        + step.paths.iter().map(String::len).sum::<usize>()
                        + step
                            .hunks
                            .iter()
                            .map(|(path, ids)| {
                                path.len() + ids.iter().map(String::len).sum::<usize>()
                            })
                            .sum::<usize>()
                })
                .sum::<usize>()
            + self
                .change_verification_commands
                .iter()
                .flatten()
                .map(String::len)
                .sum::<usize>()
    }

    pub(crate) fn observe(&mut self, label: &str, value: &Value) {
        if label == "Changes & commits" {
            if let Some(revision) = value["observed_change_set_id"].as_str() {
                if self.change_catalog_revision != revision {
                    self.change_path_catalog.clear();
                    self.change_staged_hunk_catalog.clear();
                    self.change_unstaged_hunk_catalog.clear();
                    self.selected_change_paths.clear();
                    self.change_stage_hunks.clear();
                    self.selected_annotation_atoms.clear();
                    self.change_sequence_steps.clear();
                    self.change_preview_digest.clear();
                    self.change_stage_preview_ready = false;
                    self.change_tree = value["prospective_index_tree_oid"]
                        .as_str()
                        .or_else(|| {
                            value
                                .pointer("/git_snapshot_metadata/index_tree_oid")
                                .and_then(Value::as_str)
                        })
                        .unwrap_or("")
                        .into();
                }
                self.change_catalog_revision = revision.into();
                self.change_revision = revision.into();
                if self.change_mode == "details" {
                    self.change_path_catalog.extend(change_path_catalog(value));
                    self.change_staged_hunk_catalog
                        .extend(hunk_catalog(value, "staged"));
                    self.change_unstaged_hunk_catalog
                        .extend(hunk_catalog(value, "unstaged"));
                }
            }
        } else if is_operation_label(label, "Stage preview") {
            let tree = value["prospective_tree_oid"].as_str().filter(|tree| {
                (tree.len() == 40 || tree.len() == 64)
                    && tree.bytes().all(|byte| byte.is_ascii_hexdigit())
            });
            self.change_stage_preview_ready = value["success"] == true && tree.is_some();
            if self.change_stage_preview_ready {
                self.change_tree = tree.unwrap_or_default().into();
            } else {
                self.change_tree.clear();
            }
        } else if is_operation_label(label, "Apply reviewed staging") {
            self.change_stage_preview_ready = false;
            self.change_tree.clear();
        }
        if (is_operation_label(label, "Sequence preview")
            || is_operation_label(label, "Verification receipt status"))
            && value["success"] == true
        {
            if let Some(digest) = value["preview_digest"].as_str().filter(|digest| {
                digest.len() == 64 && digest.bytes().all(|byte| byte.is_ascii_hexdigit())
            }) {
                self.change_preview_digest = digest.into();
            }
        }
    }

    pub(crate) fn request(&self, root: &str, path: &str) -> Value {
        let (offset, revision) = match &self.change_page {
            ChangePage::Projection { offset, revision } => (*offset, revision.as_str()),
            _ => (0, ""),
        };
        let mut args = json!({
            "root": root, "mode": self.change_mode, "base": self.change_base,
            "head": self.change_head, "path": path, "offset": offset,
            "expected_revision": revision,
        });
        if let ChangePage::Observation(token) = &self.change_page {
            args["continuation_token"] = json!(token);
        }
        request("change_plan", args)
    }

    pub(crate) fn confirmed(&mut self, label: &str) {
        invalidate_commit_preview_for_operation(&mut self.change_preview_digest, label);
    }
}

fn sequence_steps(value: &Value) -> Vec<CommitStepUi> {
    value
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|step| {
            let paths = step
                .get("paths")?
                .as_array()?
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect();
            let hunks = step
                .get("hunks")
                .and_then(Value::as_object)
                .map(|items| {
                    items
                        .iter()
                        .map(|(path, ids)| {
                            (
                                path.clone(),
                                ids.as_array()
                                    .into_iter()
                                    .flatten()
                                    .filter_map(Value::as_str)
                                    .map(str::to_owned)
                                    .collect(),
                            )
                        })
                        .collect()
                })
                .unwrap_or_default();
            Some(CommitStepUi {
                paths,
                hunks,
                message: step.get("message")?.as_str()?.to_owned(),
            })
        })
        .collect()
}
fn change_path_catalog(value: &Value) -> BTreeMap<String, String> {
    let mut paths = BTreeMap::new();
    for group in value["clusters"].as_array().into_iter().flatten() {
        for change in group["changes"].as_array().into_iter().flatten() {
            if let (Some(path), Some(status)) = (change["path"].as_str(), change["status"].as_str())
            {
                paths.insert(path.to_owned(), status.to_owned());
            }
        }
    }
    paths
}
fn hunk_catalog(value: &Value, scope: &str) -> BTreeMap<String, Vec<String>> {
    let mut catalog = BTreeMap::new();
    let mut ambiguous = BTreeSet::new();
    for group in value["clusters"].as_array().into_iter().flatten() {
        for change in group["changes"].as_array().into_iter().flatten() {
            let Some(path) = change["path"].as_str() else {
                continue;
            };
            for atom in change["atoms"].as_array().into_iter().flatten() {
                if atom["scope"] != scope
                    || atom["content_kind"] != "text"
                    || atom["hunks_truncated"] != false
                {
                    continue;
                }
                let Some(hunks) = atom["hunks"].as_array() else {
                    continue;
                };
                let ids: Vec<String> = hunks
                    .iter()
                    .filter_map(|hunk| hunk["hunk_id"].as_str())
                    .filter(|id| {
                        id.len() == 64
                            && id
                                .bytes()
                                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                    })
                    .map(str::to_owned)
                    .collect();
                if atom["hunk_count"].as_u64() == Some(ids.len() as u64)
                    && !ids.is_empty()
                    && ids.len() <= 64
                    && !ambiguous.contains(path)
                    && catalog.insert(path.to_owned(), ids).is_some()
                {
                    catalog.remove(path);
                    ambiguous.insert(path.to_owned());
                }
            }
        }
    }
    catalog
}
fn selected_stage_hunks(
    paths: &BTreeSet<String>,
    selected: &BTreeMap<String, BTreeSet<String>>,
) -> Option<Vec<String>> {
    let has_hunks = selected.values().any(|ids| !ids.is_empty());
    if has_hunks && paths.len() != 1 {
        return None;
    }
    Some(
        paths
            .iter()
            .next()
            .and_then(|path| selected.get(path))
            .into_iter()
            .flatten()
            .cloned()
            .collect(),
    )
}
fn build_verification_manifest(environment_id: &str, commands: &[Vec<String>]) -> Option<Value> {
    if environment_id.len() != 64
        || !environment_id
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        || !(1..=4).contains(&commands.len())
        || commands.iter().any(|argv| {
            !(1..=32).contains(&argv.len())
                || !PathBuf::from(&argv[0]).is_absolute()
                || argv
                    .iter()
                    .any(|arg| arg.is_empty() || arg.len() > 4096 || arg.contains('\0'))
        })
    {
        return None;
    }
    Some(json!({"environment_id": environment_id, "commands": commands}))
}
fn verification_command_editor(
    ui: &mut egui::Ui,
    command: &mut Vec<String>,
    locale: crate::settings::Locale,
) -> bool {
    let mut changed = false;
    let mut remove = None;
    for (index, argument) in command.iter_mut().enumerate() {
        ui.horizontal(|ui| {
            changed |= labelled_input(
                ui,
                translations::text(locale, if index == 0 { "Executable" } else { "Argument" }),
                argument,
            )
            .changed();
            if index > 0
                && ui
                    .button(format!(
                        "{} {index}",
                        translations::text(locale, "Remove argument")
                    ))
                    .clicked()
            {
                remove = Some(index);
            }
        });
    }
    if let Some(index) = remove {
        command.remove(index);
        changed = true;
    }
    if ui
        .add_enabled(
            command.len() < 32,
            egui::Button::new(translations::text(locale, "Add argument")),
        )
        .clicked()
    {
        command.push(String::new());
        changed = true;
    }
    changed
}

fn verification_commands(value: &Value) -> Vec<Vec<String>> {
    value["commands"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|command| {
            Some(
                command
                    .as_array()?
                    .iter()
                    .map(Value::as_str)
                    .collect::<Option<Vec<_>>>()?
                    .into_iter()
                    .map(str::to_owned)
                    .collect(),
            )
        })
        .collect()
}
fn annotation_atom_catalog(value: &Value) -> Vec<(String, String, String)> {
    value["clusters"]
        .as_array()
        .into_iter()
        .flatten()
        .flat_map(|group| group["changes"].as_array().into_iter().flatten())
        .flat_map(|change| {
            let path = change["path"].as_str().unwrap_or("").to_owned();
            change["atoms"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(move |atom| {
                    let id = atom["atom_id"].as_str()?;
                    let scope = atom["scope"].as_str()?;
                    (id.len() == 64
                        && id
                            .bytes()
                            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                        && matches!(scope, "staged" | "unstaged" | "untracked"))
                    .then(|| (id.to_owned(), path.clone(), scope.to_owned()))
                })
        })
        .collect()
}
fn review_annotation_record(
    atom_ids: &BTreeSet<String>,
    actor: &str,
    task_id: &str,
    status: &str,
) -> Option<Value> {
    let actor = actor.trim();
    let task_id = task_id.trim();
    if atom_ids.is_empty()
        || atom_ids.len() > 64
        || atom_ids.iter().any(|id| {
            id.len() != 64
                || !id
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        })
        || actor.is_empty()
        || actor.len() > 128
        || task_id.len() > 128
        || actor.chars().chain(task_id.chars()).any(char::is_control)
        || !matches!(
            status,
            "assigned" | "reviewed" | "needs_review" | "withdrawn"
        )
    {
        return None;
    }
    Some(json!({"atom_ids": atom_ids, "actor": actor, "task_id": task_id, "status": status}))
}
fn invalidate_commit_preview_for_operation(preview_digest: &mut String, label: &str) {
    if label == "Record local review declaration"
        || label
            == translations::text(
                crate::settings::Locale::Czech,
                "Record local review declaration",
            )
    {
        preview_digest.clear();
    }
}

fn is_operation_label(label: &str, english: &'static str) -> bool {
    label == english || label == translations::text(crate::settings::Locale::Czech, english)
}

impl Desktop {
    fn invalidate_change_preview(&mut self) {
        self.changes.change_preview_digest.clear();
        self.view_id = self.view_id.wrapping_add(1);
    }

    pub(super) fn changes(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let mode_name = REVIEW_MODES
            .iter()
            .find_map(|&(value, label)| {
                (self.changes.change_mode == value)
                    .then_some(translations::text(self.locale, label))
            })
            .unwrap_or(translations::text(self.locale, "Change groups"));
        ui.horizontal_wrapped(|ui| {
            if egui::ComboBox::from_label(translations::text(self.locale, "Review mode"))
                .selected_text(mode_name)
                .show_ui(ui, |ui| {
                    let mut changed = false;
                    for &(mode, label) in REVIEW_MODES {
                        changed |= ui
                            .selectable_value(
                                &mut self.changes.change_mode,
                                mode.into(),
                                translations::text(self.locale, label),
                            )
                            .changed();
                    }
                    changed
                })
                .inner
                .unwrap_or(false)
            {
                self.changes.change_page = ChangePage::First;
                self.invalidate_change_preview();
                self.clear_response();
            }
            if labelled_input(
                ui,
                translations::text(self.locale, "Base (optional)"),
                &mut self.changes.change_base,
            )
            .changed()
            {
                self.changes.change_page = ChangePage::First;
                self.invalidate_change_preview();
                self.clear_response();
            }
            if labelled_input(
                ui,
                translations::text(self.locale, "Head"),
                &mut self.changes.change_head,
            )
            .changed()
            {
                self.changes.change_page = ChangePage::First;
                self.invalidate_change_preview();
                self.clear_response();
            }
        });
        if labelled_input(
            ui,
            translations::text(self.locale, "File path (optional, for Files & hunks)"),
            &mut self.entity,
        )
        .changed()
        {
            self.changes.change_page = ChangePage::First;
            self.invalidate_change_preview();
            self.clear_response();
        }
        ui.horizontal_wrapped(|ui| {
            if theme::primary_button(ui, translations::text(self.locale, "Load changes")).clicked()
            {
                self.changes.change_page = ChangePage::First;
                self.refresh(ctx);
            }
            if ui
                .add_enabled(
                    !self.repo.trim().is_empty(),
                    egui::Button::new(translations::text(self.locale, "Show worktrees")),
                )
                .clicked()
            {
                self.submit(
                    ctx,
                    translations::text(self.locale, "Git worktrees").into(),
                    request("worktrees", json!({"root": self.repo})),
                );
            }
            let next = self.snapshot.as_ref().and_then(ChangePage::next);
            if ui
                .add_enabled(
                    next.is_some(),
                    egui::Button::new(translations::text(self.locale, "Next change groups")),
                )
                .clicked()
            {
                if let Some(page) = next {
                    self.changes.change_page = page;
                    self.refresh(ctx);
                }
            }
        });
        if matches!(self.changes.change_mode.as_str(), "pr" | "release") {
            ui.small(translations::text(
                self.locale,
                "Enter the base ref to compare with Head.",
            ));
        }
        ui.separator();
        egui::CollapsingHeader::new(translations::text(self.locale, "Stage and commit reviewed changes"))
            .default_open(true)
            .show(ui, |ui| {
            ui.small(translations::text(self.locale, "Local only. No push. Confirm the exact paths, revision and tree; a successful transaction is not proof of verification."));
            ui.label(translations::text(self.locale, "Select observed repository paths"));
            if self.changes.change_path_catalog.is_empty() {
                ui.small(translations::text(self.locale, "Choose Files & hunks and select Load changes to review paths for staging."));
            }
            let path_catalog = self.changes.change_path_catalog.clone();
            let mut selection_changed = false;
            egui::ScrollArea::vertical().max_height(160.0).show(ui, |ui| {
                for (path, status) in &path_catalog {
                    let mut selected = self.changes.selected_change_paths.contains(path);
                    if ui.checkbox(&mut selected, format!("{status}  {path}")).changed() {
                        if selected {
                            self.changes.selected_change_paths.insert(path.clone());
                        } else {
                            self.changes.selected_change_paths.remove(path);
                            self.changes.change_stage_hunks.remove(path);
                        }
                        selection_changed = true;
                    }
                }
            });
            let paths: Vec<String> = self.changes.selected_change_paths.iter().cloned().collect();
            let multiple_paths = paths.len() != 1;
            if multiple_paths && paths.len() > 1 {
                ui.small(translations::text(self.locale, "Partial staging selects hunks from one path at a time."));
            }
            let unstaged_hunks = self.changes.change_unstaged_hunk_catalog.clone();
            for path in &paths {
                if let Some(ids) = unstaged_hunks.get(path) {
                    ui.collapsing(format!("{} {path}", translations::text(self.locale, "Unstaged hunks:")), |ui| {
                        for (index, id) in ids.iter().enumerate() {
                            let mut selected = self.changes.change_stage_hunks.get(path)
                                .is_some_and(|items| items.contains(id));
                            if ui.add_enabled_ui(!multiple_paths, |ui| {
                                ui.checkbox(&mut selected, format!("{} {} ({})", translations::text(self.locale, "Hunk"), index + 1, &id[..8]))
                            }).inner.changed() {
                                let items = self.changes.change_stage_hunks.entry(path.clone()).or_default();
                                if selected { items.insert(id.clone()); } else { items.remove(id); }
                                if items.is_empty() { self.changes.change_stage_hunks.remove(path); }
                                selection_changed = true;
                            }
                        }
                    });
                }
            }
            if selection_changed {
                self.changes.change_sequence_steps.clear();
                self.changes.change_stage_preview_ready = false;
                self.invalidate_change_preview();
                self.changes.change_tree.clear();
            }
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Observed change-set ID"));
                ui.monospace(if self.changes.change_revision.is_empty() { translations::text(self.locale, "unknown") } else { &self.changes.change_revision });
            });
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Approved tree ID"));
                ui.monospace(if self.changes.change_tree.is_empty() { translations::text(self.locale, "unknown") } else { &self.changes.change_tree });
            });
            if ui.checkbox(&mut self.changes.change_mixed, translations::text(self.locale, "Explicitly leave remaining hunks unstaged")).changed() {
                self.changes.change_stage_preview_ready = false;
                self.changes.change_tree.clear();
                self.invalidate_change_preview();
            }
            let hunks = selected_stage_hunks(
                &self.changes.selected_change_paths,
                &self.changes.change_stage_hunks,
            );
            let ready = !paths.is_empty() && self.changes.change_revision.len() == 64
                && hunks.is_some();
            let tree_ready = self.changes.change_tree.len() == 40 || self.changes.change_tree.len() == 64;
            let payload = |action: &str, confirmed: bool| request("change_transaction", json!({
                "action": action, "root": self.repo, "paths": paths, "hunk_ids": hunks.clone().unwrap_or_default(),
                "expected_revision": self.changes.change_revision, "expected_tree": self.changes.change_tree,
                "allow_mixed_staged": self.changes.change_mixed, "confirmed": confirmed
            }));
            let preview = payload("stage-preview", false);
            let stage = payload("stage-apply", true);
            ui.horizontal_wrapped(|ui| {
                if ui.add_enabled(ready, egui::Button::new(translations::text(self.locale, "Preview staging"))).clicked() {
                    self.submit(ctx, translations::text(self.locale, "Stage preview").into(), preview);
                }
                if ui.add_enabled(ready && tree_ready && self.changes.change_stage_preview_ready, egui::Button::new(translations::text(self.locale, "Apply reviewed staging"))).clicked() {
                    self.changes.change_stage_preview_ready = false;
                    self.changes.change_tree.clear();
                    self.confirm(translations::text(self.locale, "Apply reviewed staging"), stage);
                }
            });
            ui.small(translations::text(self.locale, "After staging, refresh the plan and use the new observed revision and staged tree ID. Publish only through the verified sequence panel below."));
            });
        ui.collapsing(translations::text(self.locale, "Review and assign observed atoms"), |ui| {
            ui.small(translations::text(self.locale, "Local declarations only; not authenticated ownership or verification. Use the observed revision above."));
            labelled_input(ui, translations::text(self.locale, "Actor"), &mut self.changes.change_annotation_actor);
            labelled_input(ui, translations::text(self.locale, "Optional task ID"), &mut self.changes.change_annotation_task);
            let review_status_label = match self.changes.change_annotation_status.as_str() {
                "assigned" => translations::text(self.locale, "Assigned"),
                "reviewed" => translations::text(self.locale, "Reviewed"),
                "needs_review" => translations::text(self.locale, "Needs review"),
                "withdrawn" => translations::text(self.locale, "Withdrawn"),
                other => other,
            };
            egui::ComboBox::from_label(translations::text(self.locale, "Review status"))
                .selected_text(review_status_label)
                .show_ui(ui, |ui| {
                    for (status, label) in [
                        ("assigned", "Assigned"),
                        ("reviewed", "Reviewed"),
                        ("needs_review", "Needs review"),
                        ("withdrawn", "Withdrawn"),
                    ] {
                        ui.selectable_value(
                            &mut self.changes.change_annotation_status,
                            status.into(),
                            translations::text(self.locale, label),
                        );
                    }
                });
            let atom_options = self.snapshot.as_ref()
                .map(annotation_atom_catalog).unwrap_or_default();
            ui.small(translations::text(self.locale, "Choose up to 64 atoms from the displayed observation."));
            for (id, path, scope) in atom_options {
                let mut selected = self.changes.selected_annotation_atoms.contains(&id);
                let enabled = selected || self.changes.selected_annotation_atoms.len() < 64;
                if ui.add_enabled_ui(enabled, |ui| {
                    ui.checkbox(&mut selected, format!("{path} [{scope}] ({})", &id[..8]))
                }).inner.changed() {
                    if selected { self.changes.selected_annotation_atoms.insert(id); }
                    else { self.changes.selected_annotation_atoms.remove(&id); }
                }
            }
            let record = review_annotation_record(
                &self.changes.selected_annotation_atoms,
                &self.changes.change_annotation_actor,
                &self.changes.change_annotation_task,
                &self.changes.change_annotation_status,
            );
            if ui.add_enabled(record.is_some() && self.changes.change_revision.len() == 64, egui::Button::new(translations::text(self.locale, "Record declaration"))).clicked() {
                if let Some(record) = record {
                    self.confirm(translations::text(self.locale, "Record local review declaration"), request("change_transaction", json!({
                        "action": "annotate", "root": self.repo, "expected_revision": self.changes.change_revision,
                        "record": record, "confirmed": true
                    })));
                }
            }
        });
        ui.collapsing(translations::text(self.locale, "Ordered staged commit sequence"), |ui| {
            ui.small(translations::text(self.locale, "Use the exact staged paths, revision and tree above. Preview first. Inspect receipt status or explicitly run configured git_commit policy checks. For other local checks use hubctl sequence-verify. Checks run as your OS user, not in a security sandbox."));
            if ui.button(translations::text(self.locale, "Suggest sequence from staged changes")).clicked() {
                self.submit(ctx, translations::text(self.locale, "Sequence suggestion").into(), request("change_transaction", json!({
                    "action": "sequence-suggest", "root": self.repo
                })));
            }
            if ui.button(translations::text(self.locale, "Load displayed suggestion")).clicked() {
                if let Some(value) = self.snapshot.as_ref() {
                    if let (Some(sequence), Some(paths), Some(revision), Some(tree)) = (
                        value["sequence"].as_array(), value["selected_paths"].as_array(),
                        value["observed_change_set_id"].as_str(), value["tree_oid"].as_str()
                    ) {
                        self.changes.change_sequence_steps = sequence_steps(&Value::Array(sequence.clone()));
                        self.changes.selected_change_paths = paths.iter().filter_map(Value::as_str).map(str::to_owned).collect();
                        self.changes.change_revision = revision.into();
                        self.changes.change_tree = tree.into();
                        self.invalidate_change_preview();
                    }
                }
            }
            let mut sequence_changed = false;
            if ui.button(translations::text(self.locale, "Add commit step")).clicked() {
                self.changes.change_sequence_steps.push(CommitStepUi {
                    paths: Vec::new(), hunks: BTreeMap::new(),
                    message: "chore: reviewed changes".into(),
                });
                sequence_changed = true;
            }
            ui.small(translations::text(self.locale, "Select whole staged paths or assign each observed staged hunk to one step."));
            if let Some(rows) = self.snapshot.as_ref().and_then(|value| value["atom_accounting"].as_array()) {
                ui.collapsing(translations::text(self.locale, "Change atom accounting"), |ui| {
                    for row in rows {
                        let path = row["path"].as_str().unwrap_or(translations::text(self.locale, "unknown path"));
                        let scope = row["scope"].as_str().unwrap_or(translations::text(self.locale, "unknown scope"));
                        let disposition = row["disposition"].as_str().unwrap_or("unknown");
                        ui.label(format!("{path} · {scope} · {disposition}"));
                        if let Some(atom_id) = row["atom_id"].as_str() {
                            ui.monospace(atom_id);
                        }
                        if let Some(reason) = row["reason"].as_str() {
                            ui.small(format!("{} {reason}", translations::text(self.locale, "Reason:")));
                        }
                        if let Some(steps) = row["step_numbers"].as_array() {
                            let numbers = steps.iter().filter_map(Value::as_u64)
                                .map(|number| number.to_string()).collect::<Vec<_>>().join(", ");
                            ui.small(format!("{} {numbers}", translations::text(self.locale, "Commit steps:")));
                        }
                        if let Some(hunks) = row["hunk_ids"].as_array() {
                            for hunk in hunks.iter().filter_map(Value::as_str) {
                                ui.monospace(hunk);
                            }
                        }
                    }
                });
            }
            let selected_paths: Vec<String> = self.changes.selected_change_paths.iter().cloned().collect();
            let mut remove_step = None;
            let mut move_step = None;
            for step_index in 0..self.changes.change_sequence_steps.len() {
                ui.group(|ui| {
                    ui.horizontal(|ui| {
                        ui.strong(format!("{} {}", translations::text(self.locale, "Commit"), step_index + 1));
                        if ui.add_enabled(step_index > 0, egui::Button::new(translations::text(self.locale, "Move up"))).clicked() {
                            move_step = Some((step_index, step_index - 1));
                        }
                        if ui.add_enabled(step_index + 1 < self.changes.change_sequence_steps.len(),
                            egui::Button::new(translations::text(self.locale, "Move down"))).clicked() {
                            move_step = Some((step_index, step_index + 1));
                        }
                        if ui.button(translations::text(self.locale, "Remove")).clicked() {
                            remove_step = Some(step_index);
                        }
                    });
                    let mut message = self.changes.change_sequence_steps[step_index].message.clone();
                    if labelled_input(ui, translations::text(self.locale, "Commit message"), &mut message).changed() {
                        self.changes.change_sequence_steps[step_index].message = message;
                        sequence_changed = true;
                    }
                    for path in &selected_paths {
                        let mut whole = self.changes.change_sequence_steps[step_index].paths.contains(path);
                        let whole_here = whole;
                        let assigned_elsewhere = self.changes.change_sequence_steps.iter().enumerate().any(|(owner, step)| {
                            owner != step_index && (step.paths.contains(path) || step.hunks.contains_key(path))
                        });
                        let response = ui.add_enabled_ui(!assigned_elsewhere || whole_here, |ui| {
                            ui.checkbox(&mut whole, format!("{} {path}", translations::text(self.locale, "Whole file:")))
                        });
                        if response.inner.changed() {
                            if whole {
                                for step in &mut self.changes.change_sequence_steps {
                                    step.paths.retain(|item| item != path);
                                    step.hunks.remove(path);
                                }
                                self.changes.change_sequence_steps[step_index].paths.push(path.clone());
                            } else {
                                self.changes.change_sequence_steps[step_index].paths.retain(|item| item != path);
                            }
                            sequence_changed = true;
                        }
                        if let Some(ids) = self.changes.change_staged_hunk_catalog.get(path).cloned() {
                            for (hunk_index, hunk_id) in ids.iter().enumerate() {
                                let assigned_elsewhere = self.changes.change_sequence_steps.iter().enumerate().any(|(owner, step)| {
                                    owner != step_index && (step.paths.contains(path)
                                        || step.hunks.get(path).is_some_and(|items| items.contains(hunk_id)))
                                });
                                let whole_here = self.changes.change_sequence_steps[step_index].paths.contains(path);
                                let mut selected = self.changes.change_sequence_steps[step_index].hunks.get(path)
                                    .is_some_and(|items| items.contains(hunk_id));
                                let response = ui.add_enabled_ui(!assigned_elsewhere && !whole_here, |ui| {
                                    ui.checkbox(&mut selected, format!("{} {} ({})", translations::text(self.locale, "Hunk"), hunk_index + 1, &hunk_id[..8]))
                                });
                                if response.inner.changed() {
                                    if selected {
                                        for step in &mut self.changes.change_sequence_steps {
                                            step.paths.retain(|item| item != path);
                                        }
                                        self.changes.change_sequence_steps[step_index].hunks
                                            .entry(path.clone()).or_default().push(hunk_id.clone());
                                    } else if let Some(items) = self.changes.change_sequence_steps[step_index].hunks.get_mut(path) {
                                        items.retain(|item| item != hunk_id);
                                        if items.is_empty() {
                                            self.changes.change_sequence_steps[step_index].hunks.remove(path);
                                        }
                                    }
                                    sequence_changed = true;
                                }
                            }
                        }
                    }
                });
            }
            if let Some(index) = remove_step {
                self.changes.change_sequence_steps.remove(index);
                sequence_changed = true;
            } else if let Some((from, to)) = move_step {
                self.changes.change_sequence_steps.swap(from, to);
                sequence_changed = true;
            }
            if sequence_changed {
                self.invalidate_change_preview();
            }
            ui.horizontal_wrapped(|ui| {
                ui.label(translations::text(self.locale, "Reviewed preview digest"));
                ui.monospace(if self.changes.change_preview_digest.is_empty() { translations::text(self.locale, "not previewed") } else { &self.changes.change_preview_digest });
            });
            if ui.button(translations::text(self.locale, "Resolve configured verification policy")).clicked() {
                self.submit(ctx, translations::text(self.locale, "Project verification policy").into(), request("change_transaction", json!({
                    "action": "verification-policy", "root": self.repo
                })));
            }
            if ui.button(translations::text(self.locale, "Load displayed policy manifest template")).clicked() {
                if let Some(value) = self.snapshot.as_ref().and_then(|v| v.get("verification_manifest")) {
                    self.changes.change_verification_commands = verification_commands(value);
                    self.changes.change_verification_environment = value["environment_id"].as_str().unwrap_or("").into();
                    self.invalidate_change_preview();
                }
            }
            ui.small(translations::text(self.locale, "Supply the actual environment capsule SHA-256; the template never generates or certifies it."));
            if labelled_input(ui, translations::text(self.locale, "Environment capsule SHA-256"), &mut self.changes.change_verification_environment).changed() {
                self.invalidate_change_preview();
            }
            let mut manifest_changed = false;
            if ui.add_enabled(self.changes.change_verification_commands.len() < 4,
                egui::Button::new(translations::text(self.locale, "Add verification command"))).clicked() {
                self.changes.change_verification_commands.push(vec![String::new()]);
                manifest_changed = true;
            }
            let mut remove_command = None;
            for command_index in 0..self.changes.change_verification_commands.len() {
                ui.group(|ui| {
                    ui.horizontal(|ui| {
                        ui.strong(format!("{} {}", translations::text(self.locale, "Command"), command_index + 1));
                        if ui.button(translations::text(self.locale, "Remove command")).clicked() {
                            remove_command = Some(command_index);
                        }
                    });
                    manifest_changed |= verification_command_editor(
                        ui, &mut self.changes.change_verification_commands[command_index], self.locale,
                    );
                });
            }
            if let Some(index) = remove_command {
                self.changes.change_verification_commands.remove(index);
                manifest_changed = true;
            }
            if manifest_changed {
                self.invalidate_change_preview();
            }
            let sequence = json!(self.changes.change_sequence_steps.iter().map(|step| json!({
                "paths": step.paths, "hunks": step.hunks, "message": step.message
            })).collect::<Vec<_>>());
            let manifest = build_verification_manifest(
                &self.changes.change_verification_environment,
                &self.changes.change_verification_commands,
            );
            let paths: Vec<String> = self.changes.selected_change_paths.iter().cloned().collect();
            let sequence_ready = !self.changes.change_sequence_steps.is_empty()
                && self.changes.change_sequence_steps.iter().all(|step| {
                    (!step.paths.is_empty() || !step.hunks.is_empty()) && !step.message.trim().is_empty()
                });
            let ready = !paths.is_empty() && self.changes.change_revision.len() == 64
                && (self.changes.change_tree.len() == 40 || self.changes.change_tree.len() == 64) && sequence_ready;
            let common = json!({
                "root": self.repo, "paths": paths, "expected_revision": self.changes.change_revision,
                "expected_tree": self.changes.change_tree, "sequence": sequence,
                "allow_mixed_staged": self.changes.change_mixed
            });
            if ui.add_enabled(ready, egui::Button::new(translations::text(self.locale, "Preview ordered commits"))).clicked() {
                let mut args = common.clone();
                args["action"] = json!("sequence-preview");
                self.submit(ctx, translations::text(self.locale, "Sequence preview").into(), request("change_transaction", args));
            }
            let verified_input = ready && manifest.is_some() && self.changes.change_preview_digest.len() == 64;
            if ui.add_enabled(verified_input, egui::Button::new(translations::text(self.locale, "Inspect exact-tree receipt status"))).clicked() {
                let mut args = common.clone();
                args["action"] = json!("sequence-status");
                args["verification_manifest"] = json!(manifest.clone());
                args["preview_digest"] = json!(self.changes.change_preview_digest);
                self.submit(ctx, translations::text(self.locale, "Verification receipt status").into(), request("change_transaction", args));
            }
            if ui.add_enabled(verified_input, egui::Button::new(translations::text(self.locale, "Run configured project checks"))).clicked() {
                let mut args = common.clone();
                args["action"] = json!("sequence-verify-policy");
                args["verification_manifest"] = json!(manifest.clone());
                args["preview_digest"] = json!(self.changes.change_preview_digest);
                args["confirmed"] = json!(true);
                self.confirm(translations::text(self.locale, "Run reviewed project policy commands as local user (not sandboxed)"), request("change_transaction", args));
            }
            if ui.add_enabled(verified_input,
                egui::Button::new(translations::text(self.locale, "Publish verified sequence (no push)"))).clicked() {
                let mut args = common;
                args["action"] = json!("sequence-apply");
                args["verification_manifest"] = json!(manifest);
                args["preview_digest"] = json!(self.changes.change_preview_digest);
                args["confirmed"] = json!(true);
                self.confirm(translations::text(self.locale, "Publish exact verified commit sequence (no push)"), request("change_transaction", args));
            }
        });
        ui.collapsing(translations::text(self.locale, "Commit recovery"), |ui| {
            if ui.button(translations::text(self.locale, "List recent local operations")).clicked() {
                self.submit(ctx, translations::text(self.locale, "Commit operations").into(), request("change_transaction",
                    json!({"action":"commit-list", "root": self.repo})));
            }
            labelled_input(ui, translations::text(self.locale, "Operation ID"), &mut self.changes.change_operation);
            if ui.button(translations::text(self.locale, "Inspect operation (no retry)")).clicked() {
                self.submit(ctx, translations::text(self.locale, "Commit inspection").into(), request("change_transaction",
                    json!({"action":"commit-inspect", "root": self.repo, "operation_id": self.changes.change_operation})));
            }
            let reconcile_ready = self.snapshot.as_ref().is_some_and(|value| {
                value["operation_id"].as_str() == Some(self.changes.change_operation.as_str())
                    && value["state"] == "prepared"
                    && value["recovery_status"] == "candidate_is_branch_tip"
            });
            if ui.add_enabled(reconcile_ready, egui::Button::new(translations::text(self.locale, "Reconcile published operation"))).clicked() {
                self.confirm(translations::text(self.locale, "Mark the already-published candidate as complete (no Git retry)"), request("change_transaction",
                    json!({"action":"commit-reconcile", "root": self.repo,
                        "operation_id": self.changes.change_operation, "confirmed": true})));
            }
            ui.small(translations::text(self.locale, "Reconciliation changes only the local journal, and only when inspection shows that exact candidate is already the branch tip."));
        });
    }
}

#[cfg(test)]
mod integration_tests {
    use super::*;
    use crate::read_order_tests::{begin_read, finish_read};

    #[test]
    fn change_pagination_continues_observation_before_projecting_pages() {
        let token = "server-cursor-".repeat(3);
        let mut state = State {
            change_page: ChangePage::next(&json!({"continuation_token": token}))
                .expect("an unfinished observation can continue without a revision"),
            ..Default::default()
        };
        let continuation = state.request("/repo", "");
        assert_eq!(continuation["args"]["continuation_token"], token);
        assert_eq!(continuation["args"]["offset"], 0);
        assert_eq!(continuation["args"]["expected_revision"], "");

        let revision = "a".repeat(64);
        state.change_page = ChangePage::next(&json!({
            "next_offset": 4, "observed_change_set_id": revision,
        }))
        .expect("a finalized observation can project the next groups");
        let projection = state.request("/repo", "");
        assert!(projection["args"].get("continuation_token").is_none());
        assert_eq!(projection["args"]["offset"], 4);
        assert_eq!(projection["args"]["expected_revision"], revision);
        assert!(ChangePage::next(&json!({"next_offset": 4})).is_none());
    }

    #[test]
    fn czech_ref_comparison_keeps_git_head_identifier() {
        assert_eq!(
            translations::text(crate::settings::Locale::Czech, "Head"),
            "HEAD"
        );
        assert_eq!(
            translations::text(
                crate::settings::Locale::Czech,
                "Enter the base ref to compare with Head."
            ),
            "Zadejte základní referenci pro porovnání s HEAD."
        );
    }

    #[test]
    fn editing_a_sequence_fences_an_already_running_preview() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        let pending = begin_read(
            &mut app,
            "Sequence preview",
            request(
                "change_transaction",
                json!({"root":"/repo","action":"sequence-preview"}),
            ),
        );
        app.invalidate_change_preview();
        finish_read(
            &mut app,
            &pending,
            Ok(json!({"success":true,"preview_digest":"a".repeat(64)})),
        );
        assert!(app.changes.change_preview_digest.is_empty());
        assert!(app.background_results.contains_key(&pending.0));
    }

    #[test]
    fn unrelated_preview_cannot_replace_the_reviewed_git_digest() {
        let mut state = State::default();
        state.observe(
            "Sequence preview",
            &json!({"success":true,"preview_digest":"a".repeat(64)}),
        );
        state.observe(
            "Knowledge publication preview",
            &json!({"success":true,"preview_digest":"b".repeat(64)}),
        );
        state.observe(
            "Sequence preview",
            &json!({"success":false,"preview_digest":"c".repeat(64)}),
        );
        assert_eq!(state.change_preview_digest, "a".repeat(64));
    }

    #[test]
    fn stage_review_controls_are_discoverable_on_first_render() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.auto_probe = false;
        (app.page, app.view) = crate::navigation::view_destination("Changes & commits").unwrap();
        app.repo = "/repo".into();
        app.changes.change_mode = "details".into();
        let snapshot = json!({
            "observed_change_set_id": "a".repeat(64),
            "prospective_index_tree_oid": "b".repeat(40),
            "clusters": [{"changes": [{
                "path": "src/lib.rs",
                "status": "modified",
                "atoms": [{
                    "atom_id": "atom-1",
                    "scope": "unstaged",
                    "content_kind": "text",
                    "hunks_truncated": false,
                    "hunk_count": 1,
                    "hunks": [{"hunk_id": "c".repeat(64)}]
                }]
            }]}]
        });
        app.snapshot = Some(snapshot.clone());
        app.changes.observe("Changes & commits", &snapshot);
        app.changes
            .selected_change_paths
            .insert("src/lib.rs".into());
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(900.0, 700.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| app.operations(ui, &ctx),
            )
            .platform_output
            .accesskit_update
            .unwrap()
        };
        let controls = frame(&mut app, vec![]);
        assert!(
            controls.nodes.iter().any(|(_, node)| {
                node.label() == Some("Preview staging")
                    && node
                        .bounds()
                        .is_some_and(|bounds| bounds.x1 > bounds.x0 && bounds.y1 > bounds.y0)
            }),
            "{controls:?}"
        );
        let apply = controls
            .nodes
            .iter()
            .find_map(|(_, node)| (node.label() == Some("Apply reviewed staging")).then_some(node))
            .expect("apply control remains accessible before a preview");
        assert!(
            apply.is_disabled(),
            "staging mutation requires a fresh preview"
        );

        app.changes.observe(
            "Stage preview",
            &json!({"success":true,"prospective_tree_oid":"d".repeat(40)}),
        );
        let previewed = frame(&mut app, vec![]);
        let apply = previewed
            .nodes
            .iter()
            .find_map(|(_, node)| (node.label() == Some("Apply reviewed staging")).then_some(node))
            .expect("apply control remains accessible after a preview");
        assert!(
            !apply.is_disabled(),
            "fresh preview enables the reviewed mutation"
        );
        let checkbox = previewed
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label() == Some("Explicitly leave remaining hunks unstaged"))
                    .then(|| node.bounds())
                    .flatten()
            })
            .expect("mixed-staging option remains accessible");
        let pos = egui::pos2(
            ((checkbox.x0 + checkbox.x1) / 2.0) as f32,
            ((checkbox.y0 + checkbox.y1) / 2.0) as f32,
        );
        frame(
            &mut app,
            vec![
                egui::Event::PointerMoved(pos),
                egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed: true,
                    modifiers: egui::Modifiers::NONE,
                },
            ],
        );
        let changed = frame(
            &mut app,
            vec![egui::Event::PointerButton {
                pos,
                button: egui::PointerButton::Primary,
                pressed: false,
                modifiers: egui::Modifiers::NONE,
            }],
        );
        assert!(
            app.changes.change_tree.is_empty(),
            "input edits must clear the previously approved prospective tree"
        );
        let apply = changed
            .nodes
            .iter()
            .find_map(|(_, node)| (node.label() == Some("Apply reviewed staging")).then_some(node))
            .expect("apply control remains accessible after input edit");
        assert!(
            apply.is_disabled(),
            "editing preview input invalidates approval"
        );
        assert!(
            app.operations.is_empty(),
            "preview and input edit dispatch no mutation"
        );

        app.changes.observe(
            "Stage preview",
            &json!({"success":true,"prospective_tree_oid":"e".repeat(40)}),
        );
        let mut controls = frame(&mut app, vec![]);
        let apply_id = controls
            .nodes
            .iter()
            .find_map(|(id, node)| (node.label() == Some("Apply reviewed staging")).then_some(*id))
            .expect("fresh staging preview exposes the apply control");
        let key_events = |key| {
            [true, false]
                .into_iter()
                .map(|pressed| egui::Event::Key {
                    key,
                    physical_key: Some(key),
                    pressed,
                    repeat: false,
                    modifiers: egui::Modifiers::NONE,
                })
                .collect()
        };
        for _ in 0..64 {
            if controls.focus == apply_id {
                break;
            }
            controls = frame(&mut app, key_events(egui::Key::Tab));
        }
        assert_eq!(controls.focus, apply_id, "Tab must reach the apply control");
        frame(&mut app, key_events(egui::Key::Enter));

        let pending = app.pending.as_ref().expect("Enter opens confirmation");
        assert_eq!(pending.label, "Apply reviewed staging");
        assert_eq!(pending.payload["args"]["action"], "stage-apply");
        assert_eq!(pending.payload["args"]["paths"], json!(["src/lib.rs"]));
        assert_eq!(pending.payload["args"]["expected_revision"], "a".repeat(64));
        assert_eq!(pending.payload["args"]["expected_tree"], "e".repeat(40));
        assert!(app.operations.is_empty(), "confirmation precedes dispatch");
    }

    #[test]
    fn removing_a_middle_verification_argument_keeps_later_arguments_and_does_not_panic() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut command = vec![
            "/usr/bin/python".into(),
            "-m".into(),
            "pytest".into(),
            "-q".into(),
        ];
        let frame = |command: &mut Vec<String>, events| {
            crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(700.0, 400.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ui| {
                    verification_command_editor(ui, command, crate::settings::Locale::English);
                },
            )
        };
        let output = frame(&mut command, vec![]);
        let bounds = output
            .platform_output
            .accesskit_update
            .unwrap()
            .nodes
            .into_iter()
            .find(|(_, node)| node.label() == Some("Remove argument 1"))
            .and_then(|(_, node)| node.bounds())
            .expect("remove argument control");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            frame(
                &mut command,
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
        assert_eq!(command, ["/usr/bin/python", "pytest", "-q"]);
    }
}
