use super::*;
#[path = "changes/file_review.rs"]
mod file_review;
#[path = "i18n/changes.rs"]
mod translations;
use file_review::{change_file_catalog, status_label, ChangedFile, LineCounts};

use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;

const REVIEW_MODES: &[(&str, &str)] = &[
    ("quick", "Working tree overview"),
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
    Projection {
        offset: i64,
        revision: String,
    },
}

impl ChangePage {
    fn next(snapshot: &Value) -> Option<Self> {
        if snapshot["success"] == false {
            return None;
        }
        if let Some(token) = snapshot["continuation_token"]
            .as_str()
            .filter(|token| !token.is_empty())
        {
            return Some(Self::Observation(token.to_owned()));
        }
        // A partial scan may carry a provisional revision and offset. The
        // server only accepts projection requests for finalized observations.
        if snapshot["git_visible_observation_complete"] == false {
            return None;
        }
        Some(Self::Projection {
            offset: snapshot["next_offset"].as_i64()?,
            revision: snapshot["observed_change_set_id"]
                .as_str()
                .filter(|revision| !revision.is_empty())?
                .to_owned(),
        })
    }

    fn estimated_bytes(&self) -> usize {
        match self {
            Self::First => 0,
            Self::Observation(token) => token.len(),
            Self::Projection { revision, .. } => revision.len(),
        }
    }
}

#[derive(Clone, Copy, Default)]
enum StageOutcome {
    #[default]
    Idle,
    PreviewFailed,
    ApplyFailed,
    Applied,
}

#[derive(Clone)]
struct FileDiff {
    layer: &'static str,
    text: String,
    truncated: bool,
    error: Option<String>,
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum ChangeTab {
    Files,
    Stage,
    Commits,
    Recovery,
}

#[derive(Clone)]
pub(crate) struct State {
    tab: ChangeTab,
    narrow_diff: bool,
    change_page: ChangePage,
    change_next_page: Option<ChangePage>,
    change_mode: String,
    quick_total: Option<usize>,
    quick_filter: String,
    quick_folder: Option<String>,
    quick_reveal: bool,
    quick_page: usize,
    quick_kind: usize,
    change_base: String,
    change_head: String,
    selected_change_paths: BTreeSet<String>,
    change_path_catalog: BTreeMap<String, ChangedFile>,
    change_catalog_revision: String,
    inspected_file: Option<String>,
    inspected_diff: Option<FileDiff>,
    change_list_fresh: bool,
    change_list_failed: bool,
    change_scan_incomplete: bool,
    change_stage_hunks: BTreeMap<String, BTreeSet<String>>,
    change_revision: String,
    change_tree: String,
    change_stage_preview_ready: bool,
    stage_outcome: StageOutcome,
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
            tab: ChangeTab::Files,
            narrow_diff: false,
            change_page: ChangePage::First,
            change_next_page: None,
            change_mode: "quick".into(),
            quick_total: None,
            quick_filter: String::new(),
            quick_folder: None,
            quick_reveal: false,
            quick_page: 0,
            quick_kind: 0,
            change_base: String::new(),
            change_head: "HEAD".into(),
            selected_change_paths: BTreeSet::new(),
            change_path_catalog: BTreeMap::new(),
            change_catalog_revision: String::new(),
            inspected_file: None,
            inspected_diff: None,
            change_list_fresh: false,
            change_list_failed: false,
            change_scan_incomplete: false,
            change_stage_hunks: BTreeMap::new(),
            change_revision: String::new(),
            change_tree: String::new(),
            change_stage_preview_ready: false,
            stage_outcome: StageOutcome::Idle,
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
        !matches!(self.change_mode.as_str(), "details" | "quick") || self.has_review_inputs()
    }

    fn has_review_inputs(&self) -> bool {
        !self.change_base.is_empty()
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
        self.change_base.len()
            + self.change_head.len()
            + self.change_page.estimated_bytes()
            + self
                .change_next_page
                .as_ref()
                .map_or(0, ChangePage::estimated_bytes)
            + self.change_mode.len()
            + self.quick_filter.len()
            + self.quick_folder.as_ref().map_or(0, String::len)
            + self.change_operation.len()
            + self.change_revision.len()
            + self.change_tree.len()
            + self.change_catalog_revision.len()
            + self.change_annotation_actor.len()
            + self.change_annotation_task.len()
            + self.change_annotation_status.len()
            + self.change_verification_environment.len()
            + self.change_preview_digest.len()
            + self.inspected_file.as_ref().map_or(0, String::len)
            + self.inspected_diff.as_ref().map_or(0, |diff| {
                diff.text.len() + diff.error.as_ref().map_or(0, String::len)
            })
            + self
                .change_path_catalog
                .iter()
                .map(|(path, file)| {
                    path.len() + file.status.len() + std::mem::size_of::<ChangedFile>()
                })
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
            if value["quick_status"] == true {
                self.change_list_fresh = false;
                self.change_stage_preview_ready = false;
                self.change_revision.clear();
                self.change_catalog_revision.clear();
                self.change_tree.clear();
                self.change_preview_digest.clear();
                self.change_next_page = None;
                self.change_scan_incomplete = false;
                self.change_list_failed = value["success"] != true;
                self.quick_total = value["total_files"].as_u64().map(|n| n as usize);
                self.change_path_catalog = change_file_catalog(value);
                self.quick_reveal = false;
                self.inspected_file = None;
                self.inspected_diff = None;
                self.narrow_diff = false;
                self.change_staged_hunk_catalog.clear();
                self.change_unstaged_hunk_catalog.clear();
                return;
            }
            self.quick_total = None;
            if self.change_mode == "quick" && value["observed_change_set_id"].is_string() {
                self.change_mode = "details".into();
            }
            self.change_list_failed = value["success"] == false;
            self.change_next_page = ChangePage::next(value);
            self.change_scan_incomplete = value["git_visible_observation_complete"] == false;
            self.change_list_fresh = !self.change_list_failed
                && !self.change_scan_incomplete
                && value["observed_change_set_id"].as_str().is_some();
            if let Some(revision) = value["observed_change_set_id"].as_str() {
                if self.change_catalog_revision != revision {
                    self.change_path_catalog.clear();
                    self.inspected_file = None;
                    self.inspected_diff = None;
                    self.change_staged_hunk_catalog.clear();
                    self.change_unstaged_hunk_catalog.clear();
                    self.selected_change_paths.clear();
                    self.change_stage_hunks.clear();
                    self.selected_annotation_atoms.clear();
                    self.change_sequence_steps.clear();
                    self.change_preview_digest.clear();
                    self.change_stage_preview_ready = false;
                    self.stage_outcome = StageOutcome::Idle;
                    self.change_tree.clear();
                }
                if self.change_tree.is_empty() {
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
                    self.change_path_catalog.extend(change_file_catalog(value));
                    self.change_staged_hunk_catalog
                        .extend(hunk_catalog(value, "staged"));
                    self.change_unstaged_hunk_catalog
                        .extend(hunk_catalog(value, "unstaged"));
                }
            }
        } else if is_operation_label(label, "File diff") {
            if value["file_diff"] == true
                && value["path"].as_str().is_some()
                && self.inspected_file.as_deref() == value["path"].as_str()
            {
                self.inspected_diff = Some(FileDiff {
                    layer: if value["layer"] == "staged" {
                        "Git index"
                    } else {
                        "Working tree"
                    },
                    text: value["diff"].as_str().unwrap_or("").into(),
                    truncated: value["truncated"] == true,
                    error: (value["success"] != true)
                        .then(|| value["error"].as_str().unwrap_or("").into()),
                });
            }
        } else if is_operation_label(label, "Stage preview") {
            let tree = value["prospective_tree_oid"].as_str().filter(|tree| {
                (tree.len() == 40 || tree.len() == 64)
                    && tree.bytes().all(|byte| byte.is_ascii_hexdigit())
            });
            self.change_stage_preview_ready = value["success"] == true && tree.is_some();
            if self.change_stage_preview_ready {
                self.change_tree = tree.unwrap_or_default().into();
                self.stage_outcome = StageOutcome::Idle;
            } else {
                self.change_tree.clear();
                self.stage_outcome = StageOutcome::PreviewFailed;
            }
        } else if is_operation_label(label, "Apply reviewed staging") {
            self.change_stage_preview_ready = false;
            self.change_tree.clear();
            self.stage_outcome = if value["success"] == true {
                StageOutcome::Applied
            } else {
                StageOutcome::ApplyFailed
            };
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
        if self.change_mode == "quick" && self.change_base.is_empty() && path.is_empty()
            && self.change_head == "HEAD" && matches!(self.change_page, ChangePage::First)
        {
            return request("change_plan", json!({"root": root, "mode":"quick"}));
        }
        let (offset, revision) = match &self.change_page {
            ChangePage::Projection { offset, revision } => (*offset, revision.as_str()),
            _ => (0, ""),
        };
        let mut args = json!({
            "root": root, "mode": if self.change_mode == "quick" { "details" } else { &self.change_mode }, "base": self.change_base,
            "head": self.change_head, "path": path, "offset": offset,
            "expected_revision": revision,
        });
        if let ChangePage::Observation(token) = &self.change_page {
            args["mode"] = json!("summary");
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

fn combined_line_counts(file: &ChangedFile) -> LineCounts {
    match file.status.as_bytes() {
        b"??" | b"!!" => LineCounts::Unavailable,
        [b' ', _] => file.unstaged,
        [_, b' '] => file.staged,
        [_] => file.committed,
        [_, _] => match (file.staged, file.unstaged) {
            (
                LineCounts::Text { added, removed },
                LineCounts::Text {
                    added: more_added,
                    removed: more_removed,
                },
            ) => LineCounts::Text {
                added: added.saturating_add(more_added),
                removed: removed.saturating_add(more_removed),
            },
            (LineCounts::Binary, _) | (_, LineCounts::Binary) => LineCounts::Binary,
            _ => LineCounts::Unavailable,
        },
        _ => LineCounts::Unavailable,
    }
}

fn line_count_text(locale: crate::settings::Locale, counts: LineCounts) -> String {
    match counts {
        LineCounts::Text { added, removed } => format!("+{added} / −{removed}"),
        LineCounts::Binary => translations::text(locale, "Binary").into(),
        LineCounts::Unavailable => translations::text(locale, "Counts unavailable").into(),
    }
}

fn change_color(ui: &egui::Ui, status: &str) -> egui::Color32 {
    match status {
        "Conflict" | "Deleted" => ui.visuals().error_fg_color,
        "Untracked" => ui.visuals().warn_fg_color,
        "Staged" | "Added" => theme::accent(ui),
        "Ignored" | "Unknown" => theme::muted(ui),
        _ => theme::section_color(ui, 1),
    }
}

fn top_folder(path: &str) -> &str {
    path.find('/').map_or("./", |end| &path[..=end])
}

const QUICK_PAGE_SIZE: usize = 40;

fn quick_category(file: &ChangedFile) -> usize {
    match status_label(&file.status) {
        "Staged" => 1,
        "Unstaged" => 2,
        "Untracked" => 3,
        "Conflict" => 4,
        _ => 0,
    }
}

fn quick_matches(file: &ChangedFile, path: &str, kind: usize, query: &str) -> bool {
    (kind == 0 || kind == quick_category(file) || (matches!(kind, 1 | 2)
        && status_label(&file.status) == "Staged and unstaged"))
        && (query.is_empty() || path.to_lowercase().contains(query))
}

impl State {
    fn quick_review_paths(&self) -> Vec<&str> {
        let query = self.quick_filter.trim().replace('\\', "/").to_lowercase();
        self.change_path_catalog.iter().filter_map(|(path, file)| {
            (self.quick_folder.as_deref().is_none_or(|folder| top_folder(path) == folder)
                && quick_matches(file, path, self.quick_kind, &query)).then_some(path.as_str())
        }).collect()
    }
}

// Count all matching loaded paths before pagination. A quick preview may be partial.
fn matching_folders<'a>(paths: impl Iterator<Item = &'a str>) -> Vec<(String, usize)> {
    let mut folders = BTreeMap::new();
    for path in paths {
        *folders.entry(top_folder(path)).or_insert(0_usize) += 1;
    }
    let mut ranked: Vec<_> = folders.into_iter().map(|(name, n)| (name.to_owned(), n)).collect();
    ranked.sort_by_key(|&(_, count)| std::cmp::Reverse(count));
    ranked
}

fn working_tree_overview(
    ui: &mut egui::Ui,
    locale: crate::settings::Locale,
    folders: &[(String, usize)],
    selected: Option<&str>,
    wide: bool,
) -> Option<String> {
    let tr = |key| translations::text(locale, key);
    let total: usize = folders.iter().map(|(_, count)| *count).sum();
    let mut clicked = None;
    ui.horizontal_wrapped(|ui| {
        if wide {
            ui.label(theme::title(tr("Filter by folder"), 18.0));
        }
        ui.label(format!("{} · {total}", tr("All matching files")));
    });
    egui::ScrollArea::vertical().id_salt("quick_folder_overview").max_height(340.0).show(ui, |ui| {
        for (index, (folder, count)) in folders.iter().enumerate() {
            let color = theme::series_color(ui, index);
            let button = egui::Button::new(egui::RichText::new(folder).monospace())
                .right_text(theme::title(count.to_string(), 16.0).color(color))
                .selected(selected == Some(folder.as_str())).truncate();
            let row = ui.add_sized([ui.available_width(), 30.0], button)
                .on_hover_text(format!("{folder} · {count} / {total}"));
            if row.clicked() {
                clicked = Some(folder.clone());
            }
            theme::progress_track(ui, *count as f32 / total as f32, ui.available_width(), color);
        }
    });
    if wide && selected.is_none_or(|name| folders.iter().any(|(folder, _)| name == folder.as_str())) {
        ui.label(tr("Open a file to see its diff."));
    }
    clicked
}

// Sum the visible Git layers, never infer missing line counts from the diff preview.
fn line_summary<'a>(files: impl Iterator<Item = &'a ChangedFile>) -> (usize, u128, u128) {
    files.fold((0, 0, 0), |(known, plus, minus), file| {
        match combined_line_counts(file) {
            LineCounts::Text { added, removed } => {
                (known + 1, plus + u128::from(added), minus + u128::from(removed))
            }
            _ => (known, plus, minus),
        }
    })
}

fn change_balance(ui: &mut egui::Ui, locale: crate::settings::Locale, files: &BTreeMap<String, ChangedFile>) {
    let (known, added, removed) = line_summary(files.values());
    if known == 0 {
        return;
    }
    let positive = theme::accent(ui);
    let negative = ui.visuals().error_fg_color;
    ui.horizontal_wrapped(|ui| {
        ui.small(translations::text(locale, "Added / removed"));
        ui.label(theme::title(format!("+{added}"), 17.0).color(positive));
        ui.label(theme::title(format!("−{removed}"), 17.0).color(negative));
        if known < files.len() {
            ui.small(format!("{known} / {} {}", files.len(), translations::text(locale, "files shown")));
        }
    });
    if added + removed > 0 {
        let (bar, _) = ui.allocate_exact_size(
            egui::vec2(ui.available_width().max(1.0), 6.0), egui::Sense::hover(),
        );
        let split = bar.left() + bar.width() * (added as f64 / (added + removed) as f64) as f32;
        if added > 0 {
            ui.painter().rect_filled(egui::Rect::from_min_max(bar.min, egui::pos2(split, bar.bottom())), 2.0, positive);
        }
        if removed > 0 {
            ui.painter().rect_filled(egui::Rect::from_min_max(egui::pos2(split, bar.top()), bar.max), 2.0, negative);
        }
    }
}

fn file_diff_layers(file: &ChangedFile) -> (bool, bool) {
    match file.status.as_bytes() {
        b"??" | b"!!" => (false, false),
        [staged, unstaged] => (*staged != b' ', *unstaged != b' '),
        _ => (false, false),
    }
}

impl Desktop {
    pub(crate) fn change_scroll_key(&self, width: f32) -> (u8, bool) {
        let detail = self.changes.tab == ChangeTab::Files && self.changes.narrow_diff
            && width < 880.0 && self.changes.inspected_file.is_some();
        (self.changes.tab as u8, detail)
    }

    fn invalidate_change_preview(&mut self) {
        self.changes.change_preview_digest.clear();
        self.view_id = self.view_id.wrapping_add(1);
    }

    fn reset_changes_query(&mut self) {
        if self.changes.quick_total.take().is_some() {
            self.changes.change_path_catalog.clear();
            self.changes.inspected_file = None;
        }
        self.changes.narrow_diff = false;
        self.changes.change_page = ChangePage::First;
        self.changes.change_next_page = None;
        self.changes.change_list_fresh = false;
        self.changes.change_list_failed = false;
        self.changes.change_scan_incomplete = false;
        self.changes.stage_outcome = StageOutcome::Idle;
        self.changes.change_stage_preview_ready = false;
        self.changes.change_tree.clear();
        self.changes.inspected_diff = None;
        self.invalidate_change_preview();
    }

    fn change_review_options(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let mode_name = REVIEW_MODES
            .iter()
            .find_map(|&(value, label)| {
                (self.changes.change_mode == value)
                    .then_some(translations::text(self.locale, label))
            })
            .unwrap_or(translations::text(self.locale, "Files & hunks"));
        ui.horizontal_wrapped(|ui| {
            if egui::ComboBox::from_label(translations::text(self.locale, "Review mode"))
                .selected_text(mode_name)
                .show_ui(ui, |ui| {
                    let mut changed = false;
                    for &(mode, label) in REVIEW_MODES {
                        if mode == "quick" && (self.changes.has_review_inputs() || !self.entity.is_empty()) {
                            ui.add_enabled(false, egui::Button::new(translations::text(self.locale, label)))
                                .on_disabled_hover_text(translations::text(self.locale, "Clear review inputs first."));
                            continue;
                        }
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
                self.reset_changes_query();
                self.clear_response();
            }
            if self.changes.change_mode == "quick" {
                return;
            }
            if labelled_input(
                ui,
                translations::text(self.locale, "Base (optional)"),
                &mut self.changes.change_base,
            )
            .changed()
            {
                self.reset_changes_query();
                self.clear_response();
            }
            if labelled_input(
                ui,
                translations::text(self.locale, "Head"),
                &mut self.changes.change_head,
            )
            .changed()
            {
                self.reset_changes_query();
                self.clear_response();
            }
        });
        if self.changes.change_mode != "quick" && labelled_input(
            ui,
            translations::text(self.locale, "File path (optional, for Files & hunks)"),
            &mut self.entity,
        )
        .changed()
        {
            self.reset_changes_query();
            self.clear_response();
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
        if matches!(self.changes.change_mode.as_str(), "pr" | "release") {
            ui.small(translations::text(
                self.locale,
                "Enter the base ref to compare with Head.",
            ));
        }
    }

    pub(super) fn changes(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.repo.trim().is_empty() {
            if theme::primary_button(ui, translations::text(self.locale, "Choose project")).clicked() {
                self.select_registered_project();
            }
            return;
        }
        ui.horizontal_wrapped(|ui| {
            for (tab, key) in [
                (ChangeTab::Files, "Files"),
                (ChangeTab::Stage, "Staging"),
                (ChangeTab::Commits, "Commits"),
                (ChangeTab::Recovery, "Recovery"),
            ] {
                let mut label = translations::text(self.locale, key).to_owned();
                if tab == ChangeTab::Stage && !self.changes.selected_change_paths.is_empty() {
                    label.push_str(&format!(" ({})", self.changes.selected_change_paths.len()));
                }
                if theme::tab(ui, &label, self.changes.tab == tab).clicked() {
                    self.changes.tab = tab;
                    self.changes.narrow_diff = false;
                }
            }
        });
        ui.separator();
        match self.changes.tab {
            ChangeTab::Files => {
                if self.changes.narrow_diff && ui.available_width() < 880.0 && self.changes.inspected_file.is_some() {
                    if ui.button(translations::text(self.locale, "Back to changed files")).clicked() {
                        self.changes.narrow_diff = false;
                    }
                    self.change_file_diff(ui, ctx);
                    return;
                }
                ui.collapsing(translations::text(self.locale, "Review options"), |ui| {
                    self.change_review_options(ui, ctx);
                });
                if self.changes.change_mode == "quick" {
                    self.quick_change_files(ui, ctx);
                    return;
                }
                if self.change_file_review(ui, ctx) {
                    self.changes.change_sequence_steps.clear();
                    self.invalidate_stage_selection();
                }
            }
            ChangeTab::Stage if self.changes.change_mode == "quick" => {
                self.load_change_analysis(ui, ctx);
            }
            ChangeTab::Stage => self.change_staging(ui, ctx),
            ChangeTab::Commits => self.change_advanced(ui, ctx),
            ChangeTab::Recovery => self.change_recovery(ui, ctx),
        }
    }

    fn invalidate_stage_selection(&mut self) {
        self.changes.change_stage_preview_ready = false;
        self.changes.stage_outcome = StageOutcome::Idle;
        self.changes.change_tree.clear();
        self.invalidate_change_preview();
    }

    fn load_change_analysis(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.horizontal_wrapped(|ui| self.analysis_button(ui, ctx, true));
    }

    fn analysis_button(&mut self, ui: &mut egui::Ui, ctx: &egui::Context, explain: bool) {
        let locale = self.locale;
        let tr = |key| translations::text(locale, key);
        let detail = tr("Review files and hunks, then choose what to stage. Large projects may take longer.");
        let enabled = self.can_edit_context() && !self.current_read_is_pending();
        if ui.add_enabled_ui(enabled, |ui| {
            theme::primary_button(ui, tr("Analyze for staging"))
        }).inner.on_hover_text(detail).clicked() {
            self.changes.change_mode = "details".into();
            self.changes.tab = ChangeTab::Files;
            self.reset_changes_query();
            self.clear_response();
            self.refresh(ctx);
        }
        if explain {
            ui.add(egui::Label::new(egui::RichText::new(detail).size(14.0).color(theme::muted(ui))).wrap());
        }
    }

    fn quick_change_files(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        const PAGE: usize = QUICK_PAGE_SIZE;
        let locale = self.locale;
        let tr = |key| translations::text(locale, key);
        let Some(total) = self.changes.quick_total else {
            if self.current_read_is_pending() {
                ui.horizontal(|ui| { ui.spinner(); ui.label(tr("Reading Git status…")); });
            } else if ui.button(tr("Load changes")).clicked() {
                self.refresh(ctx);
            }
            return;
        };
        let count = self.changes.change_path_catalog.len();
        if total == 0 {
            theme::empty_state(ui, tr("No changed files in this view."), tr("Refresh after editing files."));
            return;
        }
        let mut counts = [count, 0, 0, 0, 0];
        for file in self.changes.change_path_catalog.values() {
            let kind = quick_category(file);
            if kind > 0 { counts[kind] += 1; }
            if status_label(&file.status) == "Staged and unstaged" {
                counts[1] += 1;
                counts[2] += 1;
            }
        }
        theme::card(ui).inner_margin(12).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                for (i, label) in ["All files", "Staged", "Unstaged", "Untracked", "Conflict"].iter().enumerate() {
                    if i == 4 && counts[i] == 0 && self.changes.quick_kind != i { continue; }
                    let caption = format!("{}  {}", tr(label), counts[i]);
                    let response = ui.selectable_value(&mut self.changes.quick_kind, i, caption);
                    if response.changed() {
                        self.changes.quick_page = 0;
                    }
                    // Counts overlap. Compare each filter to the same loaded inventory.
                    if i != 0 && count > 0 {
                        let bounds = response.rect.shrink(3.0);
                        let left = bounds.left_bottom();
                        let end = left + egui::vec2(bounds.width() * counts[i] as f32 / count as f32, 0.0);
                        let color = change_color(ui, label);
                        ui.painter().line_segment([left, bounds.right_bottom()], (2.5, color.gamma_multiply(0.2)));
                        if counts[i] > 0 {
                            ui.painter().line_segment([left, end], (2.5, color));
                        }
                    }
                }
            });
            ui.horizontal_wrapped(|ui| {
                let label = ui.label(tr("Find file"));
                let width = ui.available_width().clamp(100.0, 380.0);
                let input = ui.add(egui::TextEdit::singleline(&mut self.changes.quick_filter)
                    .desired_width(width).hint_text(tr("Name or folder…"))).labelled_by(label.id);
                if input.changed() { self.changes.quick_page = 0; }
                self.analysis_button(ui, ctx, false);
                if let Some(folder) = self.changes.quick_folder.as_deref() {
                    if ui.button(format!("{folder}  ×")).on_hover_text(tr("Clear folder")).clicked() {
                        self.changes.quick_folder = None;
                        self.changes.quick_page = 0;
                    }
                }
                if (!self.changes.quick_filter.is_empty() || self.changes.quick_kind != 0 || self.changes.quick_folder.is_some())
                    && ui.button(tr("Clear filter")).clicked() {
                    self.changes.quick_filter.clear();
                    self.changes.quick_folder = None;
                    self.changes.quick_kind = 0;
                    self.changes.quick_page = 0;
                }
            });
            if count < total {
                let caption = format!("{} {count} / {total}", tr("Limited preview"));
                let width = ui.available_width();
                let color = ui.visuals().warn_fg_color;
                ui.colored_label(color, caption);
                theme::progress_track(ui, count as f32 / total as f32, width, color);
            }
        });
        if self.changes.change_mode != "quick" {
            return;
        }
        let query = self.changes.quick_filter.trim().replace('\\', "/").to_lowercase();
        let kind = self.changes.quick_kind;
        let mut rows: Vec<_> = self.changes.change_path_catalog.iter().filter(|(path, file)| {
            quick_matches(file, path, kind, &query)
        }).collect();
        let folders = matching_folders(rows.iter().map(|(path, _)| path.as_str()));
        if let Some(folder) = self.changes.quick_folder.as_deref() {
            rows.retain(|(path, _)| top_folder(path) == folder);
        }
        let pages = rows.len().div_ceil(PAGE).max(1);
        self.changes.quick_page = self.changes.quick_page.min(pages - 1);
        let page = &mut self.changes.quick_page;
        ui.horizontal_wrapped(|ui| {
            ui.label(theme::title(format!("{} · {}", tr("Changed files"), rows.len()), 17.0));
            if pages > 1 {
                if ui.add_enabled(*page > 0, egui::Button::new(tr("Previous"))).clicked() { *page -= 1; }
                ui.label(format!("{} / {pages}", *page + 1));
                if ui.add_enabled(*page + 1 < pages, egui::Button::new(tr("Next"))).clicked() { *page += 1; }
            }
        });
        let mut open = None;
        let active_page = *page;
        let visible: Vec<_> = rows.into_iter().skip(active_page * PAGE).take(PAGE)
            .map(|(path, file)| (path.clone(), file.clone())).collect();
        if self.changes.inspected_file.as_ref().is_some_and(|path| !visible.iter().any(|(p, _)| p == path)) {
            self.changes.inspected_file = None;
            self.changes.inspected_diff = None;
            self.changes.narrow_diff = false;
        }
        if folders.is_empty() {
            theme::empty_state(ui, tr("No matching files."), tr("Try another path or clear the filters."));
            return;
        }
        let inspected = self.changes.inspected_file.clone();
        let reveal = std::mem::take(&mut self.changes.quick_reveal);
        let mut list = |ui: &mut egui::Ui| {
            if visible.is_empty() {
                theme::empty_state(ui, tr("No matching files."), tr("Try another path or clear the filters."));
                return;
            }
            let mut last_folder = None;
            for (path, file) in &visible {
                let (folder, name) = path.rsplit_once('/').unwrap_or(("./", path));
                if last_folder != Some(folder) {
                    ui.add(egui::Label::new(egui::RichText::new(folder).size(14.0).color(theme::muted(ui))).truncate())
                        .on_hover_text(folder);
                    last_folder = Some(folder);
                }
                let status = status_label(&file.status);
                let color = change_color(ui, status);
                let row = ui.add_sized([ui.available_width(), 32.0], egui::Button::new(name)
                    .right_text(egui::RichText::new(tr(status)).size(14.0).color(color))
                    .selected(inspected.as_deref() == Some(path.as_str())).truncate())
                    .on_hover_text(format!("{path} · {}", file.status));
                row.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), format!("{} · {path}", tr(status))));
                if reveal && inspected.as_deref() == Some(path.as_str()) {
                    row.scroll_to_me(None);
                }
                if row.clicked() { open = Some(((*path).clone(), file_diff_layers(file))); }
            }
        };
        let wide = ui.available_width() >= 880.0;
        let mut clicked_folder = None;
        if wide {
            ui.columns(2, |cols| {
                egui::ScrollArea::vertical().id_salt(("quick_files", active_page, kind, &query, &self.changes.quick_folder))
                    .max_height(440.0).show(&mut cols[0], &mut list);
                theme::card(&cols[1]).show(&mut cols[1], |ui| {
                    ui.set_min_width(ui.available_width());
                    if inspected.is_none() {
                        clicked_folder = working_tree_overview(ui, locale, &folders, self.changes.quick_folder.as_deref(), true);
                    } else {
                        if ui.small_button(tr("Working tree overview")).clicked() {
                            self.changes.inspected_file = None;
                            self.changes.inspected_diff = None;
                            self.changes.narrow_diff = false;
                        }
                        self.change_file_diff(ui, ctx);
                    }
                });
            });
        } else {
            ui.collapsing(tr("Filter by folder"), |ui| {
                clicked_folder = working_tree_overview(ui, locale, &folders, self.changes.quick_folder.as_deref(), false);
            });
            list(ui);
        }
        if let Some(folder) = clicked_folder {
            self.changes.quick_folder = (self.changes.quick_folder.as_ref() != Some(&folder)).then_some(folder);
            self.changes.quick_page = 0;
        }
        if let Some((path, layers)) = open {
            self.open_quick_file(ctx, path, layers);
        }
    }

    fn open_quick_file(&mut self, ctx: &egui::Context, path: String, (staged, unstaged): (bool, bool)) {
        self.changes.inspected_file = Some(path.clone());
        self.changes.inspected_diff = None;
        self.changes.narrow_diff = true;
        if staged || unstaged {
            self.load_change_file_diff(ctx, &path, if unstaged { "unstaged" } else { "staged" });
        }
    }

    fn quick_file_navigation(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let Some(current) = self.changes.inspected_file.as_deref() else { return };
        let paths = self.changes.quick_review_paths();
        let Ok(index) = paths.binary_search(&current) else { return };
        if paths.len() < 2 { return; }
        let ready = !self.operations.iter().any(|op| {
            op.scope_id == self.scope_id && is_operation_label(&op.label, "File diff")
        });
        let mut target = None;
        ui.horizontal_wrapped(|ui| {
            let previous = translations::text(self.locale, "Previous file");
            let next = translations::text(self.locale, "Next file");
            if ui.add_enabled(ready && index > 0, egui::Button::new(previous)).clicked() {
                target = index.checked_sub(1);
            }
            ui.label(format!("{} / {}", index + 1, paths.len()));
            if ui.add_enabled(ready && index + 1 < paths.len(), egui::Button::new(next)).clicked() {
                target = Some(index + 1);
            }
        });
        if let Some(i) = target {
            let path = paths[i].to_owned();
            let layers = file_diff_layers(&self.changes.change_path_catalog[&path]);
            self.changes.quick_page = i / QUICK_PAGE_SIZE;
            self.changes.quick_reveal = true;
            self.open_quick_file(ctx, path, layers);
        }
    }

    fn change_file_review(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        ui.heading(translations::text(self.locale, "Changed files"));
        let next = self.changes.change_next_page.clone();
        let observed = !self.changes.change_revision.is_empty();
        let rows = self.changes.change_path_catalog.len();
        ui.horizontal_wrapped(|ui| {
            if rows > 0 {
                ui.label(format!(
                    "{rows} {}",
                    translations::text(self.locale, "files shown")
                ));
            }
            let label = if self.changes.change_list_failed {
                "Retry loading changes"
            } else if observed {
                "Refresh changes"
            } else {
                "Load changes"
            };
            ui.add_enabled_ui(!self.repo.trim().is_empty(), |ui| {
                let label = translations::text(self.locale, label);
                let refresh = if observed && !self.changes.change_list_failed {
                    ui.button(label)
                } else {
                    theme::primary_button(ui, label)
                };
                if refresh.clicked() {
                    self.reset_changes_query();
                    self.refresh(ctx);
                }
            });
            if let Some(page) = next {
                let label = match &page {
                    ChangePage::Observation(_) => "Continue scanning changes",
                    _ if self.changes.change_mode == "details" => "Load more files",
                    _ => "Next change groups",
                };
                if ui.button(translations::text(self.locale, label)).clicked() {
                    self.changes.change_page = page;
                    self.refresh(ctx);
                }
            } else if self.changes.change_scan_incomplete
                && self.changes.change_mode == "details"
                && self.entity.is_empty()
                && self.changes.change_base.is_empty()
                && matches!(self.changes.change_head.as_str(), "" | "HEAD")
                && ui.add_enabled(self.can_edit_context(), egui::Button::new(
                    translations::text(self.locale, "Scan change groups"),
                )).clicked()
            {
                self.changes.change_mode = "summary".into();
                self.reset_changes_query();
                self.clear_response();
                self.refresh(ctx);
            }
        });
        if self.changes.change_list_failed {
            ui.label(translations::text(
                self.locale,
                "Changes could not be loaded. Retry to update this view.",
            ));
        } else if self.changes.change_scan_incomplete {
            ui.label(translations::text(self.locale, if self.changes.change_mode == "details" {
                "The scan is incomplete. Choose Change groups in Review options to scan all paths."
            } else {
                "Continue scanning to finish reading the changes."
            }));
        } else if !self.changes.change_list_fresh && rows > 0 {
            ui.label(translations::text(
                self.locale,
                "Showing previous results. Refresh to see the current changes.",
            ));
        }
        if rows == 0 {
            let empty = if self.changes.change_mode != "details" {
                "Select Files & hunks in Review options to list changed files."
            } else if self.changes.change_list_failed {
                return false;
            } else if self.changes.change_list_fresh {
                "No changed files in this view."
            } else {
                "Load changes to see the files Git reports."
            };
            ui.label(translations::text(self.locale, empty));
            return false;
        }
        change_balance(ui, self.locale, &self.changes.change_path_catalog);
        if ui.available_width() >= 880.0 {
            ui.columns(2, |columns| {
                let changed = self.change_file_list(&mut columns[0], ctx);
                self.change_file_diff(&mut columns[1], ctx);
                changed
            })
        } else {
            self.change_file_list(ui, ctx)
        }
    }

    fn change_file_list(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) -> bool {
        let mut selection_changed = false;
        let mut opened_path = None;
        let width = ui.available_width();
        let table = width >= 430.0;
        let catalog = &self.changes.change_path_catalog;
        let inspected = self.changes.inspected_file.as_deref();
        let selected_paths = &mut self.changes.selected_change_paths;
        let selected_hunks = &mut self.changes.change_stage_hunks;
        let locale = self.locale;
        let mut row_controls = |ui: &mut egui::Ui, path: &str| {
            ui.push_id(path, |ui| {
                let mut selected = selected_paths.contains(path);
                let selection = ui.checkbox(&mut selected, "");
                selection.widget_info(|| {
                    egui::WidgetInfo::selected(
                        egui::Role::CheckBox,
                        ui.is_enabled(),
                        selected,
                        format!(
                            "{} {path}",
                            translations::text(locale, "Select for staging")
                        ),
                    )
                });
                if selection.changed() {
                    if selected {
                        selected_paths.insert(path.into());
                    } else {
                        selected_paths.remove(path);
                        selected_hunks.remove(path);
                    }
                    selection_changed = true;
                }
            });
            let active = inspected == Some(path);
            let button = egui::Button::new(path).selected(active);
            let detail = if table {
                button.truncate()
            } else {
                button.wrap()
            };
            if ui.add(detail).on_hover_text(path).clicked() {
                opened_path = Some(path.to_owned());
            }
        };
        if table {
            egui::Grid::new("changed_file_table")
                .num_columns(4)
                .max_col_width((width - 300.0).max(120.0))
                .striped(true)
                .show(ui, |ui| {
                    for heading in ["Stage", "File", "State", "Added / removed"] {
                        ui.strong(translations::text(locale, heading));
                    }
                    ui.end_row();
                    for (path, file) in catalog {
                        row_controls(ui, path);
                        let status = status_label(&file.status);
                        ui.colored_label(change_color(ui, status), translations::text(locale, status));
                        ui.label(line_count_text(locale, combined_line_counts(file)));
                        ui.end_row();
                    }
                });
        } else {
            for (path, file) in catalog {
                ui.horizontal(|ui| row_controls(ui, path));
                ui.horizontal_wrapped(|ui| {
                    let status = status_label(&file.status);
                    ui.colored_label(change_color(ui, status), translations::text(locale, status));
                    ui.label(line_count_text(locale, combined_line_counts(file)));
                });
                ui.separator();
            }
        }
        if let Some(path) = opened_path {
            let (staged, unstaged) = self
                .changes
                .change_path_catalog
                .get(&path)
                .map_or((false, false), file_diff_layers);
            self.changes.inspected_file = Some(path.clone());
            self.changes.narrow_diff = true;
            self.changes.inspected_diff = None;
            if unstaged || staged {
                self.load_change_file_diff(
                    ctx,
                    &path,
                    if unstaged { "unstaged" } else { "staged" },
                );
            }
        }
        selection_changed
    }

    fn load_change_file_diff(&mut self, ctx: &egui::Context, path: &str, layer: &str) {
        self.changes.inspected_diff = None;
        self.submit(
            ctx,
            translations::text(self.locale, "File diff").into(),
            request(
                "change_plan",
                json!({
                    "mode": "file_diff", "root": self.repo, "path": path, "layer": layer
                }),
            ),
        );
    }

    fn change_file_diff(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.heading(theme::title(translations::text(self.locale, "File diff"), 18.0));
        if self.changes.change_mode == "quick" {
            self.quick_file_navigation(ui, ctx);
        }
        let Some(path) = self.changes.inspected_file.clone() else {
            ui.label(translations::text(
                self.locale,
                "Open a file to see its diff.",
            ));
            return;
        };
        let Some(file) = self.changes.change_path_catalog.get(&path) else {
            return;
        };
        ui.add(egui::Label::new(egui::RichText::new(&path).strong()).wrap());
        let (staged, unstaged) = file_diff_layers(file);
        if !staged && !unstaged {
            ui.label(translations::text(
                self.locale,
                "No line diff for this file in the current view.",
            ));
            return;
        }
        let mut clicked_layer = None;
        ui.horizontal_wrapped(|ui| {
            for (available, layer, label, counts) in [
                (unstaged, "unstaged", "Working tree", file.unstaged),
                (staged, "staged", "Git index", file.staged),
            ] {
                if available {
                    let title = translations::text(self.locale, label);
                    let active = self.changes.inspected_diff.as_ref().is_some_and(|diff| diff.layer == label);
                    let label = if self.changes.quick_total.is_some() {
                        title.to_owned()
                    } else {
                        format!("{} · {}", title, line_count_text(self.locale, counts))
                    };
                    if ui.add(egui::Button::new(label).selected(active)).clicked() {
                        clicked_layer = Some(layer);
                    }
                }
            }
        });
        if let Some(layer) = clicked_layer {
            self.load_change_file_diff(ctx, &path, layer);
        }
        let Some(diff) = &self.changes.inspected_diff else {
            if self.operations.iter().any(|operation| {
                operation.scope_id == self.scope_id
                    && is_operation_label(&operation.label, "File diff")
            }) {
                ui.label(translations::text(self.locale, "Loading file diff…"));
            }
            return;
        };
        if let Some(error) = &diff.error {
            ui.label(translations::text(
                self.locale,
                "Diff could not be loaded. Select a layer to retry.",
            ));
            if !error.is_empty() {
                ui.collapsing(translations::text(self.locale, "Git details"), |ui| {
                    ui.add(egui::Label::new(error).wrap());
                });
            }
        } else if !diff.text.is_empty() {
            if diff.truncated {
                ui.label(translations::text(
                    self.locale,
                    "Showing the start of this diff.",
                ));
            }
            egui::ScrollArea::vertical()
                .id_salt(("change_diff", &path, diff.layer))
                .max_height(240.0)
                .show(ui, |ui| {
                    let mut job = egui::text::LayoutJob::default();
                    for line in diff.text.split_inclusive('\n') {
                        let color = if line.starts_with("@@") || line.starts_with("diff --git ") {
                            theme::section_color(ui, 1)
                        } else if line.starts_with('+') {
                            theme::accent(ui)
                        } else if line.starts_with('-') {
                            ui.visuals().error_fg_color
                        } else {
                            ui.visuals().text_color()
                        };
                        job.append(line, 0.0, egui::TextFormat {
                            font_id: egui::TextStyle::Monospace.resolve(ui.style()),
                            color,
                            background: if color != ui.visuals().text_color() {
                                color.gamma_multiply(0.09)
                            } else {
                                egui::Color32::TRANSPARENT
                            },
                            ..Default::default()
                        });
                    }
                    ui.add(
                        egui::Label::new(job)
                            .wrap()
                            .selectable(true),
                    );
                });
        } else {
            ui.label(translations::text(
                self.locale,
                "No line changes in this layer.",
            ));
        }
    }

    fn change_staging(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let mut selection_changed = false;
        theme::feature_heading(ui, translations::text(self.locale, "Stage selected files"));
        let paths: Vec<String> = self.changes.selected_change_paths.iter().cloned().collect();
        if paths.is_empty() {
            if matches!(self.changes.stage_outcome, StageOutcome::Applied) {
                ui.label(translations::text(self.locale, "Selection staged. Refresh changes to see the new Git index."));
            }
            if theme::primary_button(ui, translations::text(self.locale, "Choose changed files")).clicked() {
                self.changes.tab = ChangeTab::Files;
            }
            return;
        }
        let multiple_paths = paths.len() > 1;
        if multiple_paths {
            ui.small(translations::text(
                self.locale,
                "Partial staging selects hunks from one path at a time.",
            ));
        }
        let unstaged_hunks = self.changes.change_unstaged_hunk_catalog.clone();
        for path in &paths {
            if let Some(ids) = unstaged_hunks.get(path).filter(|ids| !ids.is_empty()) {
                ui.collapsing(
                    format!(
                        "{} {path}",
                        translations::text(self.locale, "Unstaged hunks:")
                    ),
                    |ui| {
                        for (index, id) in ids.iter().enumerate() {
                            let mut selected = self
                                .changes
                                .change_stage_hunks
                                .get(path)
                                .is_some_and(|items| items.contains(id));
                            if ui
                                .add_enabled_ui(!multiple_paths, |ui| {
                                    ui.checkbox(
                                        &mut selected,
                                        format!(
                                            "{} {} ({})",
                                            translations::text(self.locale, "Hunk"),
                                            index + 1,
                                            &id[..8]
                                        ),
                                    )
                                })
                                .inner
                                .changed()
                            {
                                let items = self
                                    .changes
                                    .change_stage_hunks
                                    .entry(path.clone())
                                    .or_default();
                                if selected {
                                    items.insert(id.clone());
                                } else {
                                    items.remove(id);
                                }
                                if items.is_empty() {
                                    self.changes.change_stage_hunks.remove(path);
                                }
                                selection_changed = true;
                            }
                        }
                    },
                );
            } else {
                ui.add(egui::Label::new(path.as_str()).wrap().selectable(true));
            }
        }
        if selection_changed {
            self.changes.change_sequence_steps.clear();
        }
        if ui
            .checkbox(
                &mut self.changes.change_mixed,
                translations::text(self.locale, "Explicitly leave remaining hunks unstaged"),
            )
            .changed()
            || selection_changed
        {
            self.invalidate_stage_selection();
        }
        let hunks = selected_stage_hunks(
            &self.changes.selected_change_paths,
            &self.changes.change_stage_hunks,
        );
        let ready = !paths.is_empty()
            && self.changes.change_revision.len() == 64
            && self.changes.change_base.is_empty()
            && self.changes.change_list_fresh
            && !matches!(self.changes.stage_outcome, StageOutcome::Applied)
            && hunks.is_some();
        let tree_ready =
            self.changes.change_tree.len() == 40 || self.changes.change_tree.len() == 64;
        let payload = |action: &str, confirmed: bool| {
            request(
                "change_transaction",
                json!({
                    "action": action, "root": self.repo, "paths": paths, "hunk_ids": hunks.clone().unwrap_or_default(),
                    "expected_revision": self.changes.change_revision, "expected_tree": self.changes.change_tree,
                    "allow_mixed_staged": self.changes.change_mixed, "confirmed": confirmed
                }),
            )
        };
        let preview = payload("stage-preview", false);
        let stage = payload("stage-apply", true);
        let can_apply = ready && tree_ready && self.changes.change_stage_preview_ready;
        let status = match self.changes.stage_outcome {
            StageOutcome::Applied => "Selection staged. Refresh changes to see the new Git index.",
            StageOutcome::ApplyFailed => {
                "Staging did not complete. Refresh changes and preview again."
            }
            StageOutcome::PreviewFailed => {
                "Could not preview staging. Refresh changes and try again."
            }
            StageOutcome::Idle if can_apply => {
                "Preview ready. Review the exact selection before updating the Git index."
            }
            StageOutcome::Idle if !self.changes.change_base.is_empty() => {
                "Clear the comparison base in Files before staging changes."
            }
            StageOutcome::Idle if hunks.is_none() => {
                "Partial staging selects hunks from one path at a time."
            }
            StageOutcome::Idle if !self.changes.change_list_fresh || self.changes.change_revision.len() != 64 => {
                "Refresh changes before previewing this selection."
            }
            StageOutcome::Idle => {
                "Preview shows what the selected changes will add to the Git index."
            }
        };
        let tone = match self.changes.stage_outcome {
            StageOutcome::ApplyFailed | StageOutcome::PreviewFailed => ui.visuals().error_fg_color,
            StageOutcome::Applied => theme::accent(ui),
            StageOutcome::Idle if can_apply => theme::accent(ui),
            StageOutcome::Idle if !ready => ui.visuals().warn_fg_color,
            StageOutcome::Idle => ui.visuals().text_color(),
        };
        ui.separator();
        ui.add(egui::Label::new(egui::RichText::new(translations::text(self.locale, status)).color(tone)).wrap());
        ui.horizontal_wrapped(|ui| {
            let preview_label = translations::text(self.locale, "Preview selected changes");
            let apply_label = translations::text(self.locale, "Stage reviewed selection");
            if ui
                .add_enabled_ui(ready, |ui| {
                    if can_apply {
                        ui.button(preview_label)
                    } else {
                        theme::primary_button(ui, preview_label)
                    }
                })
                .inner
                .clicked()
            {
                self.submit(
                    ctx,
                    translations::text(self.locale, "Stage preview").into(),
                    preview,
                );
            }
            if ui
                .add_enabled_ui(can_apply, |ui| {
                    if can_apply {
                        theme::primary_button(ui, apply_label)
                    } else {
                        ui.button(apply_label)
                    }
                })
                .inner
                .clicked()
            {
                self.changes.change_stage_preview_ready = false;
                self.changes.change_tree.clear();
                self.confirm(
                    translations::text(self.locale, "Apply reviewed staging"),
                    stage,
                );
            }
        });
        ui.collapsing(translations::text(self.locale, "Git details"), |ui| {
            for (title, id) in [
                (
                    "Observed change-set ID",
                    self.changes.change_revision.as_str(),
                ),
                ("Git tree ID", self.changes.change_tree.as_str()),
            ] {
                ui.label(translations::text(self.locale, title));
                ui.add(
                    egui::Label::new(
                        egui::RichText::new(if id.is_empty() {
                            translations::text(self.locale, "unknown")
                        } else {
                            id
                        })
                        .monospace(),
                    )
                    .wrap()
                    .selectable(true),
                );
            }
        });
    }

    fn change_advanced(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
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
    }

    fn change_recovery(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.heading(translations::text(self.locale, "Commit recovery"));
        ui.scope(|ui| {
            if ui.button(translations::text(self.locale, "List recent local operations")).clicked() {
                self.submit(ctx, translations::text(self.locale, "Commit operations").into(), request("change_transaction",
                    json!({"action":"commit-list", "root": self.repo})));
            }
            if let Some(rows) = self.snapshot.as_ref().and_then(|v| v["operations"].as_array()) {
                if rows.is_empty() {
                    ui.small(translations::text(self.locale, "No recent commit operations."));
                } else {
                    egui::ScrollArea::vertical().id_salt("recent_commits").max_height(150.).show(ui, |ui| {
                        for row in rows {
                            let Some(id) = row["id"].as_str() else { continue };
                            let branch = row["branch"].as_str().unwrap_or("").trim_start_matches("refs/heads/");
                            if ui.selectable_label(self.changes.change_operation == id, format!("{branch} · {id}")).clicked() {
                                self.changes.change_operation = id.to_owned();
                            }
                        }
                    });
                }
            }
            labelled_input(ui, translations::text(self.locale, "Operation ID"), &mut self.changes.change_operation);
            let operation = self.changes.change_operation.trim();
            let valid = operation.len() == 32 && operation.bytes().all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase());
            if !valid {
                ui.small(translations::text(self.locale, "Enter the 32-character ID from recent operations (0–9, a–f)."));
            }
            if ui.add_enabled(valid, egui::Button::new(translations::text(self.locale, "Inspect operation (no retry)"))).clicked() {
                self.submit(ctx, translations::text(self.locale, "Commit inspection").into(), request("change_transaction",
                    json!({"action":"commit-inspect", "root": self.repo, "operation_id": operation})));
                return;
            }
            let reconcile_ready = valid && self.snapshot.as_ref().is_some_and(|value| {
                value["success"] == true && value["id"].as_str() == Some(operation)
                    && value["state"] == "prepared"
                    && value["recovery_status"] == "candidate_is_branch_tip"
            });
            if ui.add_enabled(reconcile_ready, egui::Button::new(translations::text(self.locale, "Reconcile published operation"))).clicked() {
                self.confirm(translations::text(self.locale, "Mark the already-published candidate as complete (no Git retry)"), request("change_transaction",
                    json!({"action":"commit-reconcile", "root": self.repo,
                        "operation_id": operation, "confirmed": true})));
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
    fn working_tree_groups_matches_once_and_orders_ties_by_name() {
        let paths = ["src/ui/app.rs", "README.md", "src/lib.rs", "čísla/1", "docs/note.md"];
        assert_eq!(matching_folders(paths.into_iter()), vec![
            ("src/".to_owned(), 2), ("./".to_owned(), 1), ("docs/".to_owned(), 1), ("čísla/".to_owned(), 1),
        ]);
    }

    #[test]
    fn folder_filter_keeps_root_and_nested_names_distinct_across_pages() {
        let paths = (0..81).map(|i| format!("src/{i}.rs")).chain(
            ["src-old/1", "other/src/2", "src"].into_iter().map(str::to_owned),
        ).collect::<Vec<_>>();
        let folders = matching_folders(paths.iter().map(String::as_str));
        assert_eq!(folders[0], ("src/".to_owned(), 81));
        assert_eq!(folders.len(), 4);
        assert_eq!(top_folder("src"), "./");
        assert_eq!(top_folder("other/src/2"), "other/");
    }

    #[test]
    fn next_file_crosses_page_in_filtered_order_without_staging_or_fetching_untracked_files() {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let mut files: Vec<_> = (0..41).map(|i| json!({
            "path": format!("src/file-{i:02}"), "status": "??"
        })).collect();
        files.push(json!({"path":"src/file-39a", "status":" M"}));
        files.push(json!({"path":"src/file-39b", "status":"??"}));
        files.push(json!({"path":"other/file-01", "status":"??"}));
        app.changes.observe("Changes & commits", &json!({
            "success":true, "quick_status":true, "total_files":files.len(),
            "clusters":[{"changes":files}]
        }));
        app.changes.quick_folder = Some("src/".into());
        app.changes.quick_kind = 3;
        app.changes.quick_filter = "FILE-".into();
        app.changes.inspected_file = Some("src/file-39".into());
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(390.0, 460.0))),
                events, ..Default::default()
            }, |ui| app.change_file_diff(ui, &ctx)).platform_output.accesskit_update.unwrap()
        };
        let tree = frame(&mut app, vec![]);
        let button = tree.nodes.iter().find(|(_, n)| n.label() == Some("Next file"))
            .expect("next matching file").1.bounds().unwrap();
        let pos = egui::pos2((button.x0 + button.x1) as f32 * 0.5, (button.y0 + button.y1) as f32 * 0.5);
        frame(&mut app, vec![egui::Event::PointerMoved(pos)]);
        for pressed in [true, false] {
            frame(&mut app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
            }]);
        }
        assert_eq!(app.changes.inspected_file.as_deref(), Some("src/file-39b"));
        assert_eq!(app.changes.quick_page, 1);
        assert!(app.changes.selected_change_paths.is_empty() && app.operations.is_empty());
    }

    #[test]
    fn line_summary_counts_layers_and_excludes_unknown_or_binary_files() {
        let files = change_file_catalog(&json!({"clusters":[{"changes":[
            {"path":"both", "status":"MM", "staged_lines":[3,4], "unstaged_lines":[5,2]},
            {"path":"binary", "status":" M", "unstaged_lines":[null,null]},
            {"path":"missing", "status":"MM", "staged_lines":[100,200]},
            {"path":"new", "status":"??"},
            {"path":"empty", "status":"A ", "staged_lines":[0,0]},
            {"path":"compared", "status":"M", "committed_lines":[1,2]}
        ]}]}));
        assert_eq!(line_summary(files.values()), (3, 9, 8));
    }

    #[test]
    #[ignore = "reads a changed tracked file in LOCAL_AI_HUB_ROOT"]
    fn live_quick_file_search_and_diff() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        ctx.enable_accesskit();
        let mut app = Desktop::new();
        app.repo = std::env::var("LOCAL_AI_HUB_ROOT").unwrap();
        app.auto_probe = false;
        app.auto_live = false;
        app.auto_log = false;
        let (page, view) = view_destination("Changes & commits").unwrap();
        assert!(app.navigate(page, view));
        app.read_after_navigation(&ctx);
        let frame = |app: &mut Desktop, events| {
            crate::run_ui_frame(&ctx, egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1280.0, 850.0))),
                events, ..Default::default()
            }, |ui| app.render_ui(ui)).platform_output.accesskit_update.unwrap()
        };
        let settle = |app: &mut Desktop| {
            let start = std::time::Instant::now();
            while !app.operations.is_empty() || app.busy.is_some() {
                assert!(start.elapsed().as_secs() < 30);
                std::thread::sleep(std::time::Duration::from_millis(60));
                frame(app, vec![]);
            }
            assert!(app.response_error.is_none());
            frame(app, vec![]);
        };
        let click = |app: &mut Desktop, pos| {
            frame(app, vec![egui::Event::PointerMoved(pos)]);
            for pressed in [true, false] {
                frame(app, vec![egui::Event::PointerMoved(pos), egui::Event::PointerButton {
                    pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE,
                }]);
            }
        };
        settle(&mut app);
        assert!(app.changes.quick_total.unwrap() > 0);
        let path = app.changes.change_path_catalog.iter().find(|(_, f)| f.status == " M")
            .expect("a tracked working tree change").0.clone();
        let tree = frame(&mut app, vec![]);
        let input = tree.nodes.iter().filter(|(_, n)| n.role() == egui::accesskit::Role::TextInput)
            .filter_map(|(_,n)| n.bounds()).find(|b| b.x0 > 220.0 && b.y0 > 150.0).unwrap();
        click(&mut app, egui::pos2(input.x0 as f32 + 15.0, (input.y0 + input.y1) as f32 / 2.0));
        frame(&mut app, vec![egui::Event::Text(path.clone())]);
        assert_eq!(app.changes.quick_filter, path);
        let tree = frame(&mut app, vec![]);
        let file = tree.nodes.iter().find(|(_, n)| n.role() == egui::accesskit::Role::Button
            && n.label().is_some_and(|s| s.ends_with(&path))).unwrap().1.bounds().unwrap();
        click(&mut app, egui::pos2(file.x0 as f32 + 20.0, (file.y0 + file.y1) as f32 / 2.0));
        settle(&mut app);
        assert_eq!(app.changes.inspected_file.as_deref(), Some(path.as_str()));
        let diff = app.changes.inspected_diff.as_ref().expect("file diff response");
        assert!(diff.error.is_none() && !diff.text.is_empty());
        assert!(!app.changes.change_list_fresh && app.pending.is_none());
    }

    #[test]
    fn quick_inventory_is_unscoped_and_cannot_authorize_staging() {
        let mut state = State::default();
        assert_eq!(state.request("/repo", "")["args"], json!({"root":"/repo","mode":"quick"}));
        assert_eq!(state.request("/repo", "a.txt")["args"]["mode"], "details");
        state.change_tree = "old".into();
        state.change_revision = "old".into();
        state.change_stage_preview_ready = true;
        state.observe("Changes & commits", &json!({
            "success": true, "quick_status": true, "total_files": 2,
            "clusters":[{"changes":[{"path":"a.txt","status":"MM"},{"path":"b.txt","status":"??"}]}]
        }));
        assert_eq!(state.quick_total, Some(2));
        assert_eq!(file_diff_layers(&state.change_path_catalog["a.txt"]), (true,true));
        assert!(state.change_revision.is_empty() && state.change_tree.is_empty());
        assert!(!state.change_stage_preview_ready && !state.change_list_fresh);
        state.change_base = "HEAD~2".into();
        assert!(state.has_review_inputs());
        assert_eq!(state.request("/repo", "")["args"]["mode"], "details");
    }

    #[test]
    fn change_pagination_continues_observation_before_projecting_pages() {
        let mut partial = json!({
            "git_visible_observation_complete": false,
            "observed_change_set_id": "b".repeat(64), "next_offset": 4,
        });
        assert!(ChangePage::next(&partial).is_none());
        partial["continuation_token"] = json!("next-scan");
        assert!(matches!(ChangePage::next(&partial), Some(ChangePage::Observation(_))));
        partial["success"] = json!(false);
        assert!(ChangePage::next(&partial).is_none());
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
        let mut app = Desktop::ready_for_test();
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
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        (app.page, app.view) = crate::navigation::view_destination("Changes & commits").unwrap();
        app.repo = "/repo".into();
        app.changes.change_mode = "details".into();
        let snapshot = json!({
            "observed_change_set_id": "a".repeat(64),
            "prospective_index_tree_oid": "b".repeat(40),
            "clusters": [{"changes": [{
                "path": "src/lib.rs",
                "status": " M",
                "unstaged_lines": [2, 1],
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
        app.changes.tab = ChangeTab::Stage;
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
                node.label() == Some("Preview selected changes")
                    && node
                        .bounds()
                        .is_some_and(|bounds| bounds.x1 > bounds.x0 && bounds.y1 > bounds.y0)
            }),
            "{controls:?}"
        );
        let apply = controls
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.label() == Some("Stage reviewed selection")).then_some(node)
            })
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
            .find_map(|(_, node)| {
                (node.label() == Some("Stage reviewed selection")).then_some(node)
            })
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
            .find_map(|(_, node)| {
                (node.label() == Some("Stage reviewed selection")).then_some(node)
            })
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
            .find_map(|(id, node)| {
                (node.label() == Some("Stage reviewed selection")).then_some(*id)
            })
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
    fn file_review_has_text_counts_and_a_separate_diff_at_both_widths() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        app.changes.observe(
            "Changes & commits",
            &json!({
                "success": true,
                "observed_change_set_id": "a".repeat(64),
                "clusters": [{"changes": [{
                    "path": "src/lib.rs", "status": " M", "unstaged_lines": [2, 1]
                }]}],
            }),
        );
        app.changes.inspected_file = Some("src/lib.rs".into());
        app.changes.observe(
            "File diff",
            &json!({
                "success": true, "file_diff": true, "path": "different.txt", "layer": "unstaged",
                "diff": "Stale file should be ignored",
            }),
        );
        assert!(app.changes.inspected_diff.is_none());
        app.changes.observe(
            "File diff",
            &json!({
                "success": true, "file_diff": true, "path": "src/lib.rs", "layer": "unstaged",
                "diff": "- old text\n+ new text",
            }),
        );
        for width in [390.0, 1_000.0] {
            app.changes.narrow_diff = width == 390.0;
            let ctx = egui::Context::default();
            ctx.enable_accesskit();
            let tree = crate::run_ui_frame(
                &ctx,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 700.0),
                    )),
                    ..Default::default()
                },
                |ui| app.changes(ui, &ctx),
            )
            .platform_output
            .accesskit_update
            .unwrap();
            let find = |label| {
                tree.nodes.iter().find_map(|(_, node)| {
                    (node.label().or_else(|| node.value()) == Some(label)).then_some(node)
                })
            };
            let detail = find("File diff").expect("diff has a separate heading");
            assert!(find("- old text\n+ new text").is_some());
            let detail = detail.bounds().unwrap();
            if width == 390.0 {
                assert!(find("Back to changed files").is_some());
                assert!(find("Select for staging src/lib.rs").is_none());
                assert!(detail.x1 < f64::from(width));
            } else {
                let file = find("Select for staging src/lib.rs")
                    .expect("staging checkbox has a path-specific accessible name").bounds().unwrap();
                assert!(find("Unstaged").is_some());
                assert!(find("+2 / −1").is_some());
                assert!(detail.x0 > file.x0);
            }
        }
    }

    #[test]
    fn changed_file_inventory_uses_the_main_page_scroll() {
        let mut app = Desktop::ready_for_test();
        app.auto_probe = false;
        app.repo = "/repo".into();
        let changes = (0..50)
            .map(|index| {
                json!({
                    "path": format!("src/file-{index:02}.rs"),
                    "status": " M",
                    "unstaged_lines": [index + 1, index]
                })
            })
            .collect::<Vec<_>>();
        app.changes.observe(
            "Changes & commits",
            &json!({
                "success":true,
                "observed_change_set_id":"a".repeat(64),
                "clusters":[{"changes":changes}]
            }),
        );

        for (width, font_scale) in [(800.0, 1.0), (1200.0, 1.0), (800.0, 1.25), (1200.0, 1.25)] {
            let context = egui::Context::default();
            context.enable_accesskit();
            if font_scale != 1.0 {
                for theme in [egui::Theme::Light, egui::Theme::Dark] {
                    let mut style = context.style_of(theme).as_ref().clone();
                    for font in style.text_styles.values_mut() {
                        font.size *= font_scale;
                    }
                    context.set_style_of(theme, style);
                }
            }
            let tree = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(width, 1800.0),
                    )),
                    ..Default::default()
                },
                |ui| app.changes(ui, &context),
            )
            .platform_output
            .accesskit_update
            .unwrap();
            let bounds = |path: &str| {
                tree.nodes
                    .iter()
                    .find_map(|(_, node)| {
                        (node.label() == Some(path))
                            .then(|| node.bounds())
                            .flatten()
                    })
                    .unwrap_or_else(|| panic!("Missing accessible changed-file row {path}"))
            };
            let first = bounds("Select for staging src/file-00.rs");
            let last = bounds("Select for staging src/file-49.rs");
            assert!(
                last.y0 > first.y0,
                "later files stay in page flow at {width}px"
            );
            assert!(
                last.y1 < 1800.0,
                "main page can reach final row at {width}px"
            );
        }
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
