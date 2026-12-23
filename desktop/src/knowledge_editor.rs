//! Typed declaration editing through the existing reviewed knowledge batch protocol.
use super::{digest, explanation, identifier, nonempty, report, Outcome};
use serde_json::{json, Value};
use std::{fs, io::Write, path::PathBuf};

#[path = "i18n/knowledge_editor.rs"]
mod translations;

pub const PREVIEW: &str = "Knowledge draft preview";
pub const SAVE: &str = "Save reviewed knowledge record";
pub const RECOVER: &str = "Recover reviewed knowledge record";
pub const KINDS: &[(&str, &str)] = &[
    ("requirement", "Requirement"),
    ("process", "Process"),
    ("entity", "Entity"),
    ("feature", "Feature"),
    ("business_rule", "Business rule"),
    ("observation", "Observation"),
    ("integration", "Integration"),
    ("glossary", "Glossary term"),
    ("runbook", "Runbook"),
];

#[derive(Clone, Debug)]
pub struct Draft {
    pub record: Value,
    pub revision: String,
    pub title: String,
    pub statement: String,
    pub layer: String,
    pub new_record: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct SearchReturnTarget {
    record_id: String,
    record_kind: String,
    revision: String,
    query: String,
    limit: i64,
}

impl Draft {
    pub fn materialize(&self, locale: crate::settings::Locale) -> Result<Value, &'static str> {
        if self.title.trim().is_empty() || self.title.chars().count() > 160 {
            return Err(translations::text(
                locale,
                "Use a title of 1–160 characters.",
            ));
        }
        if self.statement.trim().is_empty() || self.statement.chars().count() > 2000 {
            return Err(translations::text(
                locale,
                "Use a statement of 1–2,000 characters.",
            ));
        }
        if !["intended", "observed", "interpretation"].contains(&self.layer.as_str()) {
            return Err(translations::text(
                locale,
                "Choose the declaration's evidence layer.",
            ));
        }
        if (self.record["payload"].get("source_assertion").is_some()
            || self.record["payload"].get("verification_targets").is_some())
            && self.layer != "intended"
        {
            return Err(translations::text(locale, "Declarations with source assertions or verification targets must retain the intended layer."));
        }
        let mut record = self.record.clone();
        if record["kind"] != "observation" {
            if let Some(payload) = record["payload"].as_object_mut() {
                payload.remove("domain");
            }
        }
        record["payload"]["title"] = json!(self.title);
        record["payload"]["statement"] = json!(self.statement);
        record["payload"]["layer"] = json!(self.layer);
        if serde_json::to_vec_pretty(&record).map_or(true, |data| data.len() + 1 > 10_000) {
            return Err(translations::text(
                locale,
                "This record exceeds the knowledge record size limit.",
            ));
        }
        if let Some(targets) = self.record["payload"].get("verification_targets") {
            let valid = matches!(self.record["kind"].as_str(), Some("business_rule" | "requirement"))
                && targets.as_array().is_some_and(|targets| {
                    (1..=4).contains(&targets.len()) && targets.iter().all(valid_test_target)
                });
            if !valid {
                return Err(translations::text(locale, "Complete the test paths, symbols and optional assertion digests."));
            }
        }
        Ok(record)
    }
}

fn valid_test_target(target: &Value) -> bool {
    let Some(path) = target["path"].as_str() else { return false };
    let Some(symbol) = target["symbol"].as_str() else { return false };
    let parts: Vec<_> = symbol.split('.').collect();
    let identifier = |value: &str| !value.is_empty() && value.bytes().enumerate().all(|(i, b)|
        b.is_ascii_alphabetic() || b == b'_' || (i > 0 && b.is_ascii_digit()));
    path.ends_with(".py") && !path.contains(['\\', ':'])
        && path.split('/').all(|part| !part.is_empty() && !part.starts_with('.'))
        && (1..=2).contains(&parts.len()) && parts.iter().all(|part| identifier(part))
        && parts.last().is_some_and(|part| part.starts_with("test_") && part.len() > 5)
        && target.get("assertion_digest").is_none_or(|value| value.as_str().is_some_and(|digest|
            digest.len() == 64 && digest.bytes().all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())))
}

struct Staged {
    directory: PathBuf,
    path: PathBuf,
    batch: Value,
    operation_id: String,
    retain: bool,
}

impl Staged {
    fn create(record: Value, revision: &str) -> Result<Self, String> {
        let directory = std::env::temp_dir().join(identifier("local-ai-knowledge"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            fs::DirBuilder::new()
                .mode(0o700)
                .create(&directory)
                .map_err(|error| error.to_string())?;
        }
        #[cfg(not(unix))]
        fs::create_dir(&directory).map_err(|error| error.to_string())?;
        let mut staged = Self {
            path: directory.join("reviewed-record.json"),
            directory,
            batch: json!({"records":[{"record":record,"expected_revision":revision}]}),
            operation_id: identifier("desktop-knowledge"),
            retain: false,
        };
        let mut options = fs::OpenOptions::new();
        options.create_new(true).write(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let mut file = options
            .open(&staged.path)
            .map_err(|error| error.to_string())?;
        let bytes = serde_json::to_vec_pretty(&staged.batch).map_err(|error| error.to_string())?;
        file.write_all(&bytes)
            .and_then(|_| file.sync_all())
            .map_err(|error| error.to_string())?;
        // This flag is set before an apply confirmation, conservatively retaining
        // exact recovery inputs if the app exits or the outcome is unconfirmed.
        staged.retain = false;
        Ok(staged)
    }
}

impl Drop for Staged {
    fn drop(&mut self) {
        if !self.retain {
            let _ = fs::remove_file(&self.path);
            let _ = fs::remove_dir(&self.directory);
        }
    }
}

#[derive(Clone)]
pub struct Preview {
    pub digest: String,
    pub record: Value,
    pub revision: String,
    pub writable: bool,
}

enum Selection {
    New,
    Record(Value),
}

#[derive(Default)]
pub struct Editor {
    pub locale: crate::settings::Locale,
    pub project_id: String,
    pub mode: String,
    pub records: Vec<Value>,
    search_records: Vec<Value>,
    pub loaded: bool,
    pub incomplete: bool,
    pub draft: Option<Draft>,
    pub preview: Option<Preview>,
    pub notice: Option<String>,
    pub outcome: Option<Outcome>,
    pub conflicting_record: Option<Value>,
    conflicting_revision: Option<String>,
    conflict_take_fields: [bool; 3],
    staged: Option<Staged>,
    preview_pending: bool,
    pending_selection: Option<Selection>,
    conflict_write_rejected: bool,
    conflict_readback_ready: bool,
    conflict_writable: bool,
    search_return_target: Option<SearchReturnTarget>,
    search_return_focus_pending: bool,
}

impl Editor {
    pub fn remember_search_result(&mut self, item: &Value, query: &str, limit: i64) {
        let (Some(record_id), Some(record_kind)) = (
            item["record"]["id"].as_str(),
            item["record"]["kind"].as_str(),
        ) else {
            self.clear_search_return();
            return;
        };
        self.search_return_target = Some(SearchReturnTarget {
            record_id: record_id.to_owned(),
            record_kind: record_kind.to_owned(),
            revision: item["revision"].as_str().unwrap_or_default().to_owned(),
            query: query.to_owned(),
            limit,
        });
        self.search_return_focus_pending = false;
    }

    pub fn can_return_to_search(&self, query: &str, limit: i64) -> bool {
        self.search_return_target
            .as_ref()
            .is_some_and(|target| target.query == query && target.limit == limit)
    }

    pub fn arm_search_return_focus(&mut self) {
        if self.search_return_target.is_some() {
            self.search_return_focus_pending = true;
        }
    }

    pub fn pending_search_return_target(
        &self,
        query: &str,
        limit: i64,
    ) -> Option<(String, String, String)> {
        let target = self.search_return_target.as_ref()?;
        (self.search_return_focus_pending && target.query == query && target.limit == limit)
            .then(|| {
                (
                    target.record_id.clone(),
                    target.record_kind.clone(),
                    target.revision.clone(),
                )
            })
    }

    pub fn pending_search_return_index(
        &self,
        rows: &[Value],
        query: &str,
        limit: i64,
    ) -> Option<usize> {
        let target = self.search_return_target.as_ref()?;
        if !self.search_return_focus_pending || target.query != query || target.limit != limit {
            return None;
        }
        let mut matches = rows.iter().enumerate().filter(|(_, item)| {
            item["record"]["id"] == target.record_id
                && item["record"]["kind"] == target.record_kind
                && item["revision"].as_str() == Some(target.revision.as_str())
        });
        let (index, item) = matches.next()?;
        if matches.next().is_some() || index >= 128 || !self.can_select_record(item) {
            return None;
        }
        Some(index)
    }

    pub fn clear_search_return_focus(&mut self) {
        self.search_return_focus_pending = false;
    }

    pub fn take_search_return_focus(
        &mut self,
        record_id: &str,
        record_kind: &str,
        revision: &str,
        query: &str,
        limit: i64,
    ) -> bool {
        let Some(target) = self.search_return_target.as_ref() else {
            return false;
        };
        if target.query != query || target.limit != limit {
            self.search_return_focus_pending = false;
            return false;
        }
        if !self.search_return_focus_pending
            || target.record_id != record_id
            || target.record_kind != record_kind
            || target.revision != revision
        {
            return false;
        }
        self.search_return_focus_pending = false;
        true
    }

    pub fn keep_search_return_for(&mut self, query: &str, limit: i64) {
        if !self.can_return_to_search(query, limit) {
            self.clear_search_return();
        }
    }

    pub fn clear_search_return(&mut self) {
        self.search_return_target = None;
        self.search_return_focus_pending = false;
    }

    pub fn has_unsaved_changes(&self) -> bool {
        if self
            .outcome
            .as_ref()
            .is_some_and(|outcome| outcome.confirmed)
        {
            return false;
        }
        if self.recovery_ready() {
            return true;
        }
        self.draft.as_ref().is_some_and(|draft| {
            if draft.new_record {
                !draft.title.is_empty()
                    || !draft.statement.is_empty()
                    || draft.layer != "intended"
                    || draft.record["kind"] != "requirement"
            } else {
                draft.record["payload"]["title"].as_str() != Some(draft.title.as_str())
                    || draft.record["payload"]["statement"].as_str()
                        != Some(draft.statement.as_str())
                    || draft.record["payload"]["layer"]
                        .as_str()
                        .unwrap_or_default()
                        != draft.layer
            }
        })
    }

    pub fn can_edit(item: &Value) -> bool {
        KINDS
            .iter()
            .any(|(kind, _)| item["record"]["kind"] == *kind)
            && ["manual", "human_review"]
                .iter()
                .any(|origin| item["record"]["provenance"]["origin_kind"] == *origin)
            && digest(&item["revision"], false).is_some()
            && nonempty(&item["record"]["payload"]["title"]).is_some()
            && nonempty(&item["record"]["payload"]["statement"]).is_some()
    }

    pub fn can_start_business_review(&self) -> bool {
        self.loaded && !self.project_id.is_empty() && self.mode != "read_only"
            && !self.preview_pending && self.pending_selection.is_none()
            && !self.has_unsaved_changes() && !self.recovery_ready()
    }

    pub fn new_record(&mut self) {
        if self.project_id.is_empty() {
            return;
        }
        self.request_selection(Selection::New);
    }

    pub fn select(&mut self, index: usize) {
        if let Some(item) = self.records.get(index).cloned() {
            self.select_record(&item);
        }
    }

    pub fn can_select_record(&self, item: &Value) -> bool {
        let record = &item["record"];
        !self.project_id.is_empty()
            && record["project_id"] == self.project_id
            && Self::can_edit(item)
            && self
                .search_records
                .iter()
                .chain(&self.records)
                .find(|current| {
                    current["record"]["id"] == record["id"]
                        && current["record"]["kind"] == record["kind"]
                })
                .is_some_and(|current| {
                    current["record"] == *record && current["revision"] == item["revision"]
                })
    }

    pub fn select_record(&mut self, item: &Value) {
        if !self.can_select_record(item) {
            return;
        }
        if self.draft.as_ref().is_some_and(|draft| {
            !draft.new_record
                && draft.record == item["record"]
                && item["revision"] == draft.revision
        }) {
            return;
        }
        self.request_selection(Selection::Record(item.clone()));
    }

    pub fn pending_selection_title(&self) -> Option<&str> {
        match self.pending_selection.as_ref()? {
            Selection::New => Some("New declaration"),
            Selection::Record(item) => item["record"]["payload"]["title"].as_str(),
        }
    }

    pub fn keep_editing(&mut self) {
        self.pending_selection = None;
    }

    pub fn discard_and_continue(&mut self) -> bool {
        if self.pending_selection.is_none() || self.selection_blocked() {
            return false;
        }
        let selection = self.pending_selection.take().expect("checked above");
        self.activate_selection(selection)
    }

    fn selection_blocked(&mut self) -> bool {
        if self.recovery_ready() {
            self.pending_selection = None;
            self.notice = Some(translations::text(self.locale, "Resolve the reviewed save before switching declarations. The exact draft and recovery input are still here.").into());
            return true;
        }
        if self.preview_pending {
            self.notice = Some(
                translations::text(
                    self.locale,
                    "Wait for the current preview before switching declarations.",
                )
                .into(),
            );
            return true;
        }
        false
    }

    fn request_selection(&mut self, selection: Selection) {
        if self.selection_blocked() || self.pending_selection.is_some() {
            return;
        }
        if self.has_unsaved_changes() {
            self.notice = None;
            self.pending_selection = Some(selection);
        } else {
            self.activate_selection(selection);
        }
    }

    fn activate_selection(&mut self, selection: Selection) -> bool {
        let draft = match selection {
            Selection::New if !self.project_id.is_empty() => Draft {
                record: json!({"schema_version":1,"project_id":self.project_id,
                    "kind":"requirement","id":identifier("note"),"payload":{},
                    "provenance":{"origin_kind":"manual"},"evidence":[],"relations":[]}),
                title: String::new(),
                statement: String::new(),
                layer: "intended".into(),
                revision: String::new(),
                new_record: true,
            },
            Selection::Record(item) if self.can_select_record(&item) => Draft {
                title: item["record"]["payload"]["title"]
                    .as_str()
                    .unwrap_or_default()
                    .to_owned(),
                statement: item["record"]["payload"]["statement"]
                    .as_str()
                    .unwrap_or_default()
                    .to_owned(),
                layer: item["record"]["payload"]["layer"]
                    .as_str()
                    .unwrap_or_default()
                    .to_owned(),
                revision: item["revision"].as_str().unwrap_or_default().to_owned(),
                record: item["record"].clone(),
                new_record: false,
            },
            _ => {
                self.notice = Some(translations::text(self.locale, "The requested declaration changed or is no longer in this catalog. Your current edits are still here; choose the declaration again.").into());
                return false;
            }
        };
        self.discard_review();
        self.draft = Some(draft);
        true
    }

    pub fn discard_review(&mut self) {
        self.conflicting_record = None;
        self.conflicting_revision = None;
        self.conflict_take_fields = [false; 3];
        self.preview = None;
        self.staged = None;
        self.preview_pending = false;
        self.outcome = None;
        self.notice = None;
        self.pending_selection = None;
        self.conflict_write_rejected = false;
        self.conflict_readback_ready = false;
        self.conflict_writable = false;
    }

    pub fn begin_preview(&mut self) -> Result<Value, String> {
        if self.pending_selection.is_some() {
            return Err(translations::text(
                self.locale,
                "Choose Keep editing or Discard and continue before reviewing another change.",
            )
            .into());
        }
        if self.recovery_ready() {
            return Err(translations::text(
                self.locale,
                "Resolve the reviewed save before starting a new preview.",
            )
            .into());
        }
        let draft = self.draft.as_ref().ok_or(translations::text(
            self.locale,
            "Choose a record or create a declaration first.",
        ))?;
        let record = draft.materialize(self.locale)?;
        let expected_batch =
            json!({"records":[{"record":record,"expected_revision":draft.revision}]});
        // Keep a stable operation ID and exact file across repeat previews/recovery.
        if self
            .staged
            .as_ref()
            .is_none_or(|staged| staged.batch != expected_batch)
        {
            self.staged = Some(Staged::create(record, &draft.revision)?);
        }
        self.preview = None;
        self.notice = None;
        self.preview_pending = true;
        let path = self
            .staged
            .as_ref()
            .expect("staged above")
            .path
            .to_string_lossy();
        Ok(json!({"record-file":path}))
    }

    pub fn apply_ready(&self) -> bool {
        self.pending_selection.is_none()
            && self
                .preview
                .as_ref()
                .is_some_and(|preview| preview.writable)
            && self.outcome.is_none()
    }

    pub fn recovery_ready(&self) -> bool {
        self.staged.is_some()
            && (self.preview.is_some() || self.conflict_write_rejected)
            && self
                .outcome
                .as_ref()
                .is_some_and(|outcome| !outcome.confirmed)
    }

    pub fn conflict_write_was_rejected(&self) -> bool {
        self.conflict_outcome_is_definite()
    }

    pub fn has_verified_conflict_readback(&self) -> bool {
        self.conflict_readback_ready && self.conflict_outcome_is_definite()
    }

    pub fn conflict_field_selected(&self, index: usize) -> bool {
        self.conflict_take_fields.get(index).copied().unwrap_or(false)
    }

    pub fn set_conflict_field_selected(&mut self, index: usize, selected: bool) {
        if self.has_verified_conflict_readback() {
            if let Some(choice) = self.conflict_take_fields.get_mut(index) {
                *choice = selected;
                self.notice = None;
            }
        }
    }

    pub fn reviewed_conflict_record(&self) -> Option<&Value> {
        self.staged.as_ref().map(|staged| &staged.batch["records"][0]["record"])
    }

    fn conflict_outcome_is_definite(&self) -> bool {
        !self.preview_pending
            && self.pending_selection.is_none()
            && self.staged.is_some()
            && self.conflict_write_rejected
            && self.outcome.as_ref().is_some_and(|outcome| {
                !outcome.confirmed && explanation(&outcome.detail, "") == "RepoPlanConflictError"
            })
    }

    fn is_explicit_conflict_rejection(envelope: &Value, body: &Value) -> bool {
        let flags_are_terminal = [envelope, body].into_iter().all(|value| {
            value["outcome_unknown"] != true
                && value["in_progress"] != true
                && value["terminal"] != false
                && value["retryable"] != true
        });
        let explicit_body_error = body["success"] == false
            && explanation(body, "") == "RepoPlanConflictError";
        let envelope_is_consistent = if envelope.get("report").is_some() {
            envelope["success"] == false
                && envelope["exit_code"].as_i64().is_some_and(|code| code != 0)
        } else {
            envelope["success"] == false
        };
        flags_are_terminal && explicit_body_error && envelope_is_consistent
    }

    fn conflict_draft_candidate(&self) -> Result<Draft, &'static str> {
        let current = self
            .conflicting_record
            .as_ref()
            .ok_or(translations::text(self.locale, "Refresh the catalog before starting a new draft."))?;
        let revision = self.conflicting_revision.as_ref().ok_or(translations::text(
            self.locale,
            "Refresh the catalog before starting a new draft.",
        ))?;
        let reviewed = self.reviewed_conflict_record().ok_or(translations::text(
            self.locale,
            "The reviewed draft is unavailable. Keep it unchanged and refresh the catalog.",
        ))?;
        let original_revision = self
            .staged
            .as_ref()
            .and_then(|staged| staged.batch["records"][0]["expected_revision"].as_str())
            .unwrap_or_default();
        if revision == original_revision
            || current["project_id"] != self.project_id
            || current["id"] != reviewed["id"]
            || current["kind"] != reviewed["kind"]
        {
            return Err(translations::text(
                self.locale,
                "The current revision does not match this reviewed draft. Keep it unchanged and refresh the catalog.",
            ));
        }
        let source = &reviewed["payload"];
        let mut candidate = Draft {
            title: current["payload"]["title"]
                .as_str()
                .ok_or(translations::text(self.locale, "The current catalog record is incomplete."))?
                .to_owned(),
            statement: current["payload"]["statement"]
                .as_str()
                .ok_or(translations::text(self.locale, "The current catalog record is incomplete."))?
                .to_owned(),
            layer: current["payload"]["layer"]
                .as_str()
                .ok_or(translations::text(self.locale, "The current catalog record is incomplete."))?
                .to_owned(),
            record: current.clone(),
            revision: revision.clone(),
            new_record: false,
        };
        let fields = ["title", "statement", "layer"];
        for (index, field) in fields.into_iter().enumerate() {
            let current_value = current["payload"][field].as_str().ok_or(
                translations::text(self.locale, "The current catalog record is incomplete."),
            )?;
            let reviewed_value = source[field].as_str().ok_or(translations::text(
                self.locale,
                "The reviewed draft is incomplete. Keep it unchanged and refresh the catalog.",
            ))?;
            if self.conflict_take_fields[index] && current_value != reviewed_value {
                match field {
                    "title" => candidate.title = reviewed_value.to_owned(),
                    "statement" => candidate.statement = reviewed_value.to_owned(),
                    "layer" => candidate.layer = reviewed_value.to_owned(),
                    _ => unreachable!(),
                }
            }
        }
        candidate.record = current.clone();
        candidate.materialize(self.locale)?;
        Ok(candidate)
    }

    pub fn can_start_conflict_draft(&self) -> bool {
        self.conflict_readback_ready
            && self.conflict_outcome_is_definite()
            && !self.project_id.is_empty()
            && matches!(self.mode.as_str(), "shared" | "review_only")
            && self.conflict_writable
            && self.conflict_take_fields.iter().any(|take| *take)
            && self.conflict_draft_candidate().is_ok()
    }

    pub fn start_conflict_draft(&mut self) -> Result<(), &'static str> {
        if !self.can_start_conflict_draft() {
            return Err(translations::text(
                self.locale,
                "A new draft needs a definite conflict, a complete current readback, and at least one changed field selection.",
            ));
        }
        let draft = self.conflict_draft_candidate()?;
        if let Some(staged) = &mut self.staged {
            staged.retain = false;
        }
        let id = draft.record["id"].clone();
        let kind = draft.record["kind"].clone();
        self.staged = None;
        self.preview = None;
        self.outcome = None;
        self.conflicting_record = None;
        self.conflicting_revision = None;
        self.conflict_take_fields = [false; 3];
        self.conflict_write_rejected = false;
        self.conflict_readback_ready = false;
        self.conflict_writable = false;
        self.pending_selection = None;
        self.draft = Some(draft);
        self.search_records.retain(|row| {
            row["record"]["id"] != id || row["record"]["kind"] != kind
        });
        self.notice = None;
        Ok(())
    }

    pub fn apply_fields(&mut self, recover: bool) -> Option<Value> {
        if self.pending_selection.is_some() {
            return None;
        }
        if if recover {
            !self.recovery_ready() || self.conflict_write_was_rejected()
        } else {
            !self.apply_ready()
        } {
            return None;
        }
        let preview = self.preview.as_ref()?;
        let staged = self.staged.as_mut()?;
        staged.retain = true;
        Some(
            json!({"record-file":staged.path.to_string_lossy(), "preview-digest":preview.digest,
            "operation-id":staged.operation_id}),
        )
    }

    pub fn retained_path(&self) -> Option<String> {
        self.staged
            .as_ref()
            .filter(|staged| staged.retain)
            .map(|staged| staged.path.to_string_lossy().into_owned())
    }

    pub fn observe_search(&mut self, body: &Value) {
        self.search_records.clear();
        let (Some(project), Some(mode), Some(rows)) = (
            nonempty(&body["project_id"]),
            body["mode"].as_str(),
            body["records"].as_array(),
        ) else {
            return;
        };
        if (!self.project_id.is_empty() && self.project_id != project)
            || !matches!(mode, "shared" | "review_only" | "read_only")
        {
            return;
        }
        self.project_id = project.to_owned();
        self.mode = mode.to_owned();
        self.search_records = rows
            .iter()
            .take(32)
            .filter(|item| item["record"]["project_id"] == project)
            .cloned()
            .collect();
    }

    pub fn clear_search(&mut self) {
        self.search_records.clear();
    }

    pub fn observe(&mut self, label: &str, value: &Value) {
        let (body, successful) = report(value);
        if label == "Knowledge catalog" {
            let previous_conflict_revision = self.conflicting_revision.clone();
            self.conflict_readback_ready = false;
            self.conflicting_record = None;
            self.conflicting_revision = None;
            let Some(rows) = body["records"].as_array() else {
                self.notice = Some(explanation(body, translations::text(self.locale, "The knowledge catalog is unavailable. Initialize knowledge under Advanced operations if this is a new repository.")));
                return;
            };
            let Some(project) = nonempty(&body["project_id"]) else {
                return;
            };
            if self.recovery_ready() && project != self.project_id {
                self.conflict_readback_ready = false;
                self.notice = Some(translations::text(self.locale, "The refreshed catalog belongs to a different project. Your reviewed draft, original revision, and recovery input are unchanged.").into());
                return;
            }
            if self.recovery_ready()
                && (!successful || body["complete"] != true || rows.len() > 128)
            {
                self.conflict_readback_ready = false;
                self.notice = Some(translations::text(self.locale, "The catalog readback is incomplete or unsuccessful. Your reviewed draft and recovery input are unchanged.").into());
                return;
            }
            if !self.project_id.is_empty() && self.project_id != project {
                self.discard_review();
                self.draft = None;
            }
            let mode = body["mode"].as_str().unwrap_or("read_only");
            if self.conflict_write_rejected {
                self.preview = None;
            }
            if self.conflict_write_rejected
                && (!successful
                    || body["complete"] != true
                    || rows.len() > 128
                    || !matches!(mode, "shared" | "review_only"))
            {
                self.notice = Some(translations::text(self.locale, "A new draft needs a complete successful catalog readback in an editable mode. Your reviewed draft and original revision are unchanged.").into());
                return;
            }
            self.project_id = project.to_owned();
            self.mode = mode.to_owned();
            self.records = rows.iter().take(128).cloned().collect();
            self.loaded = true;
            self.incomplete = !successful || body["complete"] != true || rows.len() > 128;
            self.notice = None;
            // A fresh canonical read can resolve an interrupted save without replaying it.
            // Require an exact matching record and a valid returned revision.
            if !successful || self.outcome.is_none() {
                return;
            }
            let Some(staged) = &self.staged else { return };
            let expected = &staged.batch["records"][0]["record"];
            let Some(item) = self.records.iter().find(|item| {
                item["record"] == *expected && digest(&item["revision"], false).is_some()
            }) else {
                if self.outcome.as_ref().is_some_and(|outcome| !outcome.confirmed) {
                    let matching: Vec<_> = self.records.iter().filter(|item| {
                        let record = &item["record"];
                        record["id"] == expected["id"]
                            && record["kind"] == expected["kind"]
                            && record["project_id"] == self.project_id
                    }).collect();
                    if self.conflict_write_rejected
                        && matching.len() == 1
                        && Editor::can_edit(matching[0])
                        && matching[0]["revision"] != staged.batch["records"][0]["expected_revision"]
                    {
                        let current = matching[0];
                        let revision = current["revision"].as_str().unwrap().to_owned();
                        if previous_conflict_revision.as_deref() != Some(&revision) {
                            self.conflict_take_fields = [false; 3];
                        }
                        self.conflicting_record = Some(current["record"].clone());
                        self.conflicting_revision = Some(revision);
                        self.conflict_readback_ready = true;
                    } else if !self.conflict_write_rejected {
                        let changed = matching.iter().find(|item| {
                            digest(&item["revision"], false).is_some()
                                && item["revision"] != staged.batch["records"][0]["expected_revision"]
                        });
                        self.conflicting_record = changed.map(|item| item["record"].clone());
                        self.conflicting_revision = changed
                            .and_then(|item| item["revision"].as_str())
                            .map(str::to_owned);
                    }
                }
                return;
            };
            if let Some(draft) = &mut self.draft {
                if draft.materialize(self.locale).as_ref() != Ok(expected) {
                    return;
                }
                draft.record = expected.clone();
                draft.revision = item["revision"].as_str().unwrap().to_owned();
                draft.new_record = false;
            }
            self.search_records.retain(|row| {
                row["record"]["id"] != expected["id"] || row["record"]["kind"] != expected["kind"]
            });
            if self.outcome.as_ref().is_some_and(|outcome| outcome.confirmed) {
                self.discard_review();
                self.notice = Some(translations::text(
                    self.locale,
                    "The refreshed catalog confirms the exact reviewed record is present.",
                ).into());
            } else {
                if let Some(staged) = &mut self.staged {
                    staged.retain = false;
                }
                self.outcome = Some(Outcome {
                    confirmed: true,
                    message: translations::text(
                        self.locale,
                        "The refreshed catalog confirms the exact reviewed record is present.",
                    )
                    .into(),
                    detail: json!({"confirmed_by":"canonical_catalog"}),
                });
            }
        } else if label == PREVIEW && self.preview_pending {
            self.preview_pending = false;
            let Some(staged) = self.staged.as_ref() else {
                return;
            };
            let expected = &staged.batch["records"][0];
            let valid = successful
                && body["preview"] == true
                && body["success"] == true
                && body["project_id"] == self.project_id
                && body["records"]
                    .as_array()
                    .is_some_and(|rows| rows.len() == 1)
                && body["records"][0]["record"] == expected["record"]
                && body["records"][0]["expected_revision"] == expected["expected_revision"];
            let Some(digest) = digest(&body["preview_digest"], false).filter(|_| valid) else {
                self.notice = Some(explanation(body, translations::text(self.locale, "The preview did not match this draft and revision. Refresh the catalog and review again.")));
                return;
            };
            self.preview = Some(Preview {
                digest: digest.to_owned(),
                record: expected["record"].clone(),
                revision: expected["expected_revision"]
                    .as_str()
                    .unwrap_or_default()
                    .to_owned(),
                writable: body["writable_mode"] == true,
            });
        } else if [SAVE, RECOVER].contains(&label)
            && self.staged.as_ref().is_some_and(|staged| staged.retain)
        {
            self.pending_selection = None;
            let confirmed = successful && body["success"] == true;
            self.conflict_write_rejected = !confirmed
                && !self.preview_pending
                && self.pending_selection.is_none()
                && Self::is_explicit_conflict_rejection(value, body);
            self.conflict_readback_ready = false;
            self.conflict_writable = self.conflict_write_rejected
                && self.preview.as_ref().is_some_and(|preview| preview.writable);
            if confirmed {
                if let Some(staged) = &mut self.staged {
                    staged.retain = false;
                }
            }
            self.outcome = Some(Outcome {
                confirmed,
                detail: body.clone(),
                message: if confirmed {
                    translations::text(
                        self.locale,
                        "Record saved. Refresh the catalog before editing its next revision.",
                    )
                    .into()
                } else {
                    let reason = explanation(body, "");
                    if reason == "RepoPlanConflictError" {
                        translations::text(self.locale, "Save conflict. Refresh the catalog to compare the current record with your draft.").into()
                    } else {
                        translations::text(self.locale, "The save was not confirmed. Keep this reviewed draft and recover the same operation before starting another edit.").into()
                    }
                },
            });
        }
    }

    pub fn observe_error(&mut self, label: &str, error: &str) {
        if label == PREVIEW {
            self.preview_pending = false;
            self.preview = None;
            self.notice = Some(error.chars().take(1000).collect());
        } else if [SAVE, RECOVER].contains(&label) && self.staged.is_some() {
            self.pending_selection = None;
            self.conflict_write_rejected = false;
            self.conflict_readback_ready = false;
            self.conflict_writable = false;
            if let Some(staged) = &mut self.staged {
                staged.retain = true;
            }
            self.outcome = Some(Outcome { confirmed:false, message:
                translations::text(self.locale, "Save outcome is unknown. The exact reviewed input is retained for recovery; do not start a different save.").into(),
                detail:json!({"error":error}) });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const HASH: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

    #[test]
    fn search_return_focus_survives_same_filter_refresh_and_targets_exact_record() {
        let mut editor = Editor::default();
        let item = json!({"record":{"id":"decl-1","kind":"requirement"},"revision":"rev-1"});
        editor.remember_search_result(&item, "login timeout", 7);
        assert!(editor.can_return_to_search("login timeout", 7));
        assert!(!editor.can_return_to_search("login timeout", 8));
        editor.keep_search_return_for("login timeout", 7);
        editor.arm_search_return_focus();
        assert!(!editor.take_search_return_focus("decl-2", "requirement", "rev-1", "login timeout", 7));
        assert!(!editor.take_search_return_focus("decl-1", "requirement", "rev-2", "login timeout", 7));
        assert!(editor.take_search_return_focus("decl-1", "requirement", "rev-1", "login timeout", 7));
        assert!(!editor.take_search_return_focus("decl-1", "requirement", "rev-1", "login timeout", 7));
        assert!(editor.can_return_to_search("login timeout", 7));
        editor.keep_search_return_for("different query", 7);
        assert!(!editor.can_return_to_search("login timeout", 7));
    }

    #[test]
    fn search_return_row_requires_one_exact_selectable_current_revision() {
        let mut editor = catalog_editor();
        let target = editor.records[0].clone();
        editor.observe_search(&json!({
            "project_id":editor.project_id,
            "mode":"shared",
            "records":[target]
        }));
        let target = editor.search_records[0].clone();
        editor.remember_search_result(&target, "login timeout", 7);
        editor.arm_search_return_focus();
        assert_eq!(
            editor.pending_search_return_index(
                std::slice::from_ref(&target),
                "login timeout",
                7
            ),
            Some(0)
        );

        assert_eq!(
            editor.pending_search_return_index(
                &[target.clone(), target.clone()],
                "login timeout",
                7
            ),
            None
        );
        let mut changed_revision = target.clone();
        changed_revision["revision"] = json!("c".repeat(64));
        editor.observe_search(&json!({
            "project_id":editor.project_id,
            "mode":"shared",
            "records":[changed_revision.clone()]
        }));
        assert_eq!(
            editor.pending_search_return_index(
                &[changed_revision],
                "login timeout",
                7
            ),
            None
        );
        assert!(editor.pending_search_return_target("login timeout", 7).is_some());
    }

    fn editor() -> Editor {
        let mut editor = Editor {
            project_id: "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb".into(),
            ..Editor::default()
        };
        editor.new_record();
        let draft = editor.draft.as_mut().unwrap();
        draft.title = "Require a reviewed preview".into();
        draft.statement = "Every publication binds the exact reviewed revision.".into();
        editor
    }

    fn accept_preview(editor: &mut Editor) {
        let expected = &editor.staged.as_ref().unwrap().batch["records"][0];
        editor.observe(
            PREVIEW,
            &json!({"success":true,"exit_code":0,"report":{
            "success":true,"preview":true,"project_id":editor.project_id,"preview_digest":HASH,
            "writable_mode":true,"records":[expected]}}),
        );
    }

    fn catalog_editor() -> Editor {
        let mut editor = Editor {
            project_id: "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb".into(),
            mode: "shared".into(),
            loaded: true,
            ..Editor::default()
        };
        editor.records = ["first", "second"]
            .iter()
            .map(|id| {
                json!({
                    "revision":HASH,
                    "record":{"schema_version":1,"project_id":editor.project_id,
                        "id":id,"kind":"requirement","payload":{"title":format!("{id} declaration"),
                            "statement":"A saved declaration.","layer":"intended"},
                        "provenance":{"origin_kind":"manual"},"evidence":[],"relations":[]}
                })
            })
            .collect();
        editor.select(0);
        editor
    }

    #[test]
    fn search_selection_checks_project_and_the_latest_revision_before_switching() {
        let mut editor = catalog_editor();
        editor.draft.as_mut().unwrap().statement = "Unsaved first declaration.".into();
        let mut found = editor.records[1].clone();
        found["revision"] = json!("b".repeat(64));
        let second = |project: &str, item: &Value| json!({"project_id":project,"mode":"shared","records":[item]});
        let project = editor.project_id.clone();
        editor.observe_search(&second("other-project", &found));
        assert!(!editor.can_select_record(&found));
        editor.observe_search(&second(&project, &found));
        assert!(!editor.can_select_record(&editor.records[1]));
        editor.select_record(&found);
        assert!(editor.pending_selection_title().is_some());

        found["revision"] = json!("c".repeat(64));
        editor.observe_search(&second(&project, &found));
        assert!(!editor.discard_and_continue());
        assert_eq!(
            editor.draft.as_ref().unwrap().statement,
            "Unsaved first declaration."
        );
        editor.select_record(&found);
        assert!(editor.discard_and_continue());
        assert_eq!(editor.draft.as_ref().unwrap().revision, "c".repeat(64));
    }

    #[test]
    fn selecting_another_record_preserves_dirty_text_and_review_until_decided() {
        let mut editor = catalog_editor();
        editor.draft.as_mut().unwrap().statement = "Unsaved work that must survive.".into();
        let fields = editor.begin_preview().unwrap();
        editor.select(1);
        assert_eq!(editor.draft.as_ref().unwrap().record["id"], "first");
        assert!(editor.pending_selection_title().is_none());
        accept_preview(&mut editor);
        let path = PathBuf::from(fields["record-file"].as_str().unwrap());
        let operation = editor.staged.as_ref().unwrap().operation_id.clone();
        editor.select(0);
        assert!(editor.pending_selection_title().is_none());
        assert!(editor.apply_ready());
        editor.select(1);
        let draft = editor.draft.as_ref().unwrap();
        assert_eq!(draft.record["id"], "first");
        assert_eq!(draft.statement, "Unsaved work that must survive.");
        assert!(editor.preview.is_some() && path.exists());
        assert_eq!(editor.pending_selection_title(), Some("second declaration"));
        assert!(editor.begin_preview().is_err());
        assert!(editor.apply_fields(false).is_none());
        assert_eq!(editor.staged.as_ref().unwrap().operation_id, operation);
        editor.keep_editing();
        assert!(editor.pending_selection_title().is_none());
        assert!(editor.apply_ready());
        assert_eq!(editor.staged.as_ref().unwrap().operation_id, operation);
        assert_eq!(
            editor.draft.as_ref().unwrap().statement,
            "Unsaved work that must survive."
        );

        editor.select(1);
        editor.records.reverse();
        editor.records[0]["freshness"] = json!("refreshed source checks");
        assert!(editor.discard_and_continue());
        assert_eq!(editor.draft.as_ref().unwrap().record["id"], "second");
        assert_eq!(
            editor.draft.as_ref().unwrap().statement,
            "A saved declaration."
        );
        assert!(!editor.has_unsaved_changes());
        assert!(editor.preview.is_none() && !path.exists());
    }

    #[test]
    fn starting_a_new_record_requires_an_explicit_dirty_draft_decision() {
        let mut editor = editor();
        let original = editor
            .draft
            .as_ref()
            .unwrap()
            .materialize(crate::settings::Locale::English)
            .unwrap();
        editor.new_record();
        assert_eq!(editor.pending_selection_title(), Some("New declaration"));
        assert_eq!(
            editor
                .draft
                .as_ref()
                .unwrap()
                .materialize(crate::settings::Locale::English)
                .unwrap(),
            original
        );
        editor.keep_editing();
        assert_eq!(
            editor
                .draft
                .as_ref()
                .unwrap()
                .materialize(crate::settings::Locale::English)
                .unwrap(),
            original
        );
        editor.new_record();
        assert!(editor.discard_and_continue());
        let draft = editor.draft.as_ref().unwrap();
        assert!(draft.new_record && draft.title.is_empty() && draft.statement.is_empty());
        assert_ne!(draft.record["id"], original["id"]);
        assert_eq!(draft.record["project_id"], original["project_id"]);
        assert!(!editor.has_unsaved_changes());
    }

    #[test]
    fn a_changed_or_missing_pending_target_never_discards_current_edits() {
        for missing in [false, true] {
            let mut editor = catalog_editor();
            editor.draft.as_mut().unwrap().title = "Retain this local edit".into();
            editor.select(1);
            if missing {
                editor.records.pop();
            } else {
                editor.records[1]["revision"] = json!("b".repeat(64));
            }
            assert!(!editor.discard_and_continue());
            let draft = editor.draft.as_ref().unwrap();
            assert_eq!(draft.record["id"], "first");
            assert_eq!(draft.title, "Retain this local edit");
            assert!(editor.has_unsaved_changes());
            assert!(editor.pending_selection_title().is_none());
            assert!(editor
                .notice
                .as_ref()
                .unwrap()
                .contains("current edits are still here"));
        }
    }

    #[test]
    fn unknown_save_cannot_be_discarded_through_record_switching() {
        let mut editor = catalog_editor();
        editor.draft.as_mut().unwrap().statement = "The exact submitted change".into();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        let fields = editor.apply_fields(false).unwrap();
        editor.observe_error(SAVE, "Connection interrupted after dispatch");
        editor.select(1);
        editor.new_record();
        assert!(!editor.discard_and_continue());
        assert!(editor.pending_selection_title().is_none());
        assert!(editor.recovery_ready());
        assert_eq!(editor.draft.as_ref().unwrap().record["id"], "first");
        assert_eq!(
            editor.draft.as_ref().unwrap().statement,
            "The exact submitted change"
        );
        assert!(editor.begin_preview().is_err());
        assert_eq!(editor.apply_fields(true).unwrap(), fields);
        let path = PathBuf::from(fields["record-file"].as_str().unwrap());
        assert!(path.exists());
        editor.observe(
            RECOVER,
            &json!({"success":true,"exit_code":0,"report":{"success":true}}),
        );
        editor.select(1);
        assert_eq!(editor.draft.as_ref().unwrap().record["id"], "second");
        assert!(editor.pending_selection_title().is_none());
        assert!(!path.exists());
    }

    #[test]
    fn typed_edit_preserves_sources_relations_and_specialized_payload() {
        let mut editor = editor();
        let draft = editor.draft.as_mut().unwrap();
        draft.record["payload"]["source_assertion"] =
            json!({"path":"settings.py","format":"python_literal","key":["ENABLED"]});
        draft.record["evidence"] = json!([{"path":"settings.py","content_digest":HASH}]);
        draft.record["relations"] =
            json!([{"type":"supports","target_kind":"feature","target_id":"feature-a"}]);
        let materialized = draft.materialize(crate::settings::Locale::English).unwrap();
        assert_eq!(
            materialized["payload"]["source_assertion"],
            draft.record["payload"]["source_assertion"]
        );
        assert_eq!(materialized["evidence"], draft.record["evidence"]);
        assert_eq!(materialized["relations"], draft.record["relations"]);
        assert_eq!(materialized["payload"]["title"], draft.title);
    }

    #[test]
    fn stage_is_private_bounded_and_removed_without_apply() {
        let mut editor = editor();
        let fields = editor.begin_preview().unwrap();
        let path = PathBuf::from(fields["record-file"].as_str().unwrap());
        let staged = serde_json::from_slice::<Value>(&fs::read(&path).unwrap()).unwrap();
        assert_eq!(staged["records"][0]["expected_revision"], "");
        assert_eq!(
            staged["records"][0]["record"]["payload"]["title"],
            "Require a reviewed preview"
        );
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(
                fs::metadata(&path).unwrap().permissions().mode() & 0o777,
                0o600
            );
            assert_eq!(
                fs::metadata(path.parent().unwrap())
                    .unwrap()
                    .permissions()
                    .mode()
                    & 0o777,
                0o700
            );
        }
        editor.discard_review();
        assert!(!path.exists());
    }

    #[test]
    fn preview_must_match_exact_record_and_revision() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        editor.observe(PREVIEW, &json!({"success":true,"exit_code":0,"report":{"success":true,
            "preview":true,"project_id":editor.project_id,"preview_digest":HASH,"writable_mode":true,
            "records":[{"record":{},"expected_revision":""}]}}));
        assert!(!editor.apply_ready());
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        assert!(editor.apply_ready());
        editor.discard_review();
        assert!(!editor.apply_ready());
    }

    #[test]
    fn unknown_save_retains_exact_inputs_and_operation_for_recovery() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        let fields = editor.apply_fields(false).unwrap();
        editor.observe_error(SAVE, "Transport disconnected");
        assert!(!editor.apply_ready());
        assert!(editor.recovery_ready());
        assert_eq!(editor.apply_fields(true).unwrap(), fields);
        let path = PathBuf::from(fields["record-file"].as_str().unwrap());
        editor.observe(
            RECOVER,
            &json!({"success":true,"exit_code":0,"report":{"success":true}}),
        );
        assert!(editor.outcome.as_ref().unwrap().confirmed);
        editor.discard_review();
        assert!(!path.exists());
    }

    #[test]
    fn definite_conflict_requires_selected_fields_for_a_new_draft_without_stale_replay() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        let mut record = editor.preview.as_ref().unwrap().record.clone();
        editor.apply_fields(false).unwrap();
        editor.observe(SAVE, &json!({"success":false,"exit_code":1,
            "report":{"success":false,"error":"RepoPlanConflictError"}}));
        record["payload"]["statement"] = json!("Another author");
        let current_revision = "b".repeat(64);
        editor.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":editor.project_id,"mode":"shared","complete":true,
            "records":[{"record":record,"revision":current_revision}]}}));
        assert_eq!(editor.conflicting_record.as_ref(), Some(&record));
        assert_ne!(editor.draft.as_ref().unwrap().statement, "Another author");
        assert!(editor.recovery_ready());
        assert!(!editor.apply_ready());
        assert!(editor.conflict_write_was_rejected());
        assert!(editor.has_verified_conflict_readback());
        assert!(editor.preview.is_none());
        assert!(!editor.can_start_conflict_draft());
        assert!(editor.apply_fields(true).is_none());
        editor.conflict_take_fields[1] = true;
        assert!(editor.can_start_conflict_draft());
        editor.start_conflict_draft().unwrap();
        let draft = editor.draft.as_ref().unwrap();
        assert_eq!(draft.statement, "Every publication binds the exact reviewed revision.");
        assert_eq!(draft.revision, current_revision);
        assert!(editor.preview.is_none());
        assert!(editor.outcome.is_none());
    }

    #[test]
    fn conflict_draft_uses_only_selected_values_and_preserves_current_record_metadata() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        let reviewed = editor.preview.as_ref().unwrap().record.clone();
        editor.search_records.push(json!({"record":reviewed,"revision":HASH}));
        editor.apply_fields(false).unwrap();
        editor.observe(SAVE, &json!({"success":false,"exit_code":1,
            "report":{"success":false,"error":"RepoPlanConflictError"}}));

        let mut current = editor.staged.as_ref().unwrap().batch["records"][0]["record"].clone();
        current["payload"]["title"] = json!("Current catalog title");
        current["payload"]["statement"] = json!("Current catalog statement");
        current["payload"]["layer"] = json!("observed");
        current["payload"]["custom_metadata"] = json!({"owner":"catalog"});
        current["provenance"]["origin_kind"] = json!("human_review");
        current["evidence"] = json!([{"path":"src/main.rs","line":8}]);
        current["relations"] = json!([{"type":"depends_on","target":"other"}]);
        let current_revision = "c".repeat(64);
        editor.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":editor.project_id,"mode":"shared","complete":true,
            "records":[{"record":current,"revision":current_revision}]}}));

        editor.conflict_take_fields[0] = true;
        editor.start_conflict_draft().unwrap();
        let draft = editor.draft.as_ref().unwrap();
        assert_eq!(draft.title, "Require a reviewed preview");
        assert_eq!(draft.statement, "Current catalog statement");
        assert_eq!(draft.layer, "observed");
        assert_eq!(draft.record["payload"]["custom_metadata"]["owner"], "catalog");
        assert_eq!(draft.record["provenance"]["origin_kind"], "human_review");
        assert_eq!(draft.record["evidence"][0]["line"], 8);
        assert_eq!(draft.record["relations"][0]["target"], "other");
        assert!(editor.search_records.iter().all(|row| {
            row["record"]["id"] != draft.record["id"]
                || row["record"]["kind"] != draft.record["kind"]
        }));
    }

    #[test]
    fn a_new_catalog_revision_clears_previous_field_choices() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        editor.apply_fields(false).unwrap();
        editor.observe(SAVE, &json!({"success":false,"exit_code":1,
            "report":{"success":false,"error":"RepoPlanConflictError"}}));
        let mut current = editor.staged.as_ref().unwrap().batch["records"][0]["record"].clone();
        current["payload"]["statement"] = json!("Catalog revision one");
        editor.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":editor.project_id,"mode":"review_only","complete":true,
            "records":[{"record":current.clone(),"revision":"b".repeat(64)}]}}));
        assert!(editor.has_verified_conflict_readback());
        editor.conflict_take_fields[1] = true;

        current["payload"]["statement"] = json!("Catalog revision two");
        editor.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":editor.project_id,"mode":"review_only","complete":true,
            "records":[{"record":current,"revision":"c".repeat(64)}]}}));
        assert!(editor.has_verified_conflict_readback());
        assert_eq!(editor.conflict_take_fields, [false; 3]);
        assert!(!editor.can_start_conflict_draft());
        assert!(editor.preview.is_none());
    }

    #[test]
    fn invalid_selected_field_keeps_the_original_draft_and_revision() {
        let mut editor = editor();
        editor.draft.as_mut().unwrap().layer = "interpretation".into();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        editor.apply_fields(false).unwrap();
        editor.observe(SAVE, &json!({"success":false,"exit_code":1,
            "report":{"success":false,"error":"RepoPlanConflictError"}}));
        let mut current = editor.staged.as_ref().unwrap().batch["records"][0]["record"].clone();
        current["payload"]["layer"] = json!("intended");
        current["payload"]["source_assertion"] = json!({
            "path":"src/main.rs","format":"python_literal","key":["ENABLED"]
        });
        let current_revision = "j".repeat(64);
        editor.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":editor.project_id,"mode":"shared","complete":true,
            "records":[{"record":current,"revision":current_revision}]}}));
        let before = editor.draft.as_ref().unwrap().clone();
        editor.conflict_take_fields[2] = true;
        assert!(!editor.can_start_conflict_draft());
        assert!(editor.start_conflict_draft().is_err());
        assert_eq!(editor.draft.as_ref().unwrap().layer, before.layer);
        assert_eq!(editor.draft.as_ref().unwrap().revision, before.revision);
        assert!(editor.conflict_write_was_rejected());
        assert!(editor.recovery_ready());
    }

    #[test]
    fn unknown_or_incomplete_conflict_evidence_cannot_create_a_new_draft() {
        let mut unknown = editor();
        unknown.begin_preview().unwrap();
        accept_preview(&mut unknown);
        let before = unknown.draft.as_ref().unwrap().clone();
        let mut current = unknown.preview.as_ref().unwrap().record.clone();
        current["payload"]["statement"] = json!("Different catalog value");
        unknown.apply_fields(false).unwrap();
        unknown.observe_error(SAVE, "Transport disconnected");
        unknown.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":unknown.project_id,"mode":"shared","complete":true,
            "records":[{"record":current,"revision":"d".repeat(64)}]}}));
        assert!(!unknown.conflict_write_was_rejected());
        assert!(!unknown.has_verified_conflict_readback());
        assert!(unknown.start_conflict_draft().is_err());
        assert_eq!(unknown.draft.as_ref().unwrap().title, before.title);
        assert_eq!(unknown.draft.as_ref().unwrap().statement, before.statement);

        let mut incomplete = editor();
        incomplete.begin_preview().unwrap();
        accept_preview(&mut incomplete);
        let before = incomplete.draft.as_ref().unwrap().clone();
        let mut current = incomplete.preview.as_ref().unwrap().record.clone();
        current["payload"]["statement"] = json!("Different catalog value");
        incomplete.apply_fields(false).unwrap();
        incomplete.observe(SAVE, &json!({"success":false,"exit_code":1,
            "report":{"success":false,"error":"RepoPlanConflictError"}}));
        incomplete.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":incomplete.project_id,"mode":"shared","complete":false,
            "records":[{"record":current,"revision":"e".repeat(64)}]}}));
        assert!(incomplete.conflict_write_was_rejected());
        assert!(!incomplete.has_verified_conflict_readback());
        assert!(incomplete.start_conflict_draft().is_err());
        assert_eq!(incomplete.draft.as_ref().unwrap().title, before.title);
        assert_eq!(incomplete.draft.as_ref().unwrap().statement, before.statement);
    }

    #[test]
    fn conflicting_project_and_duplicate_current_records_preserve_reviewed_draft() {
        let mut app = editor();
        app.begin_preview().unwrap();
        accept_preview(&mut app);
        let before = app.draft.as_ref().unwrap().clone();
        let mut current = app.preview.as_ref().unwrap().record.clone();
        current["payload"]["statement"] = json!("Changed");
        app.apply_fields(false).unwrap();
        app.observe(SAVE, &json!({"success":false,"exit_code":1,
            "report":{"success":false,"error":"RepoPlanConflictError"}}));
        app.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":"another-project","mode":"shared","complete":true,
            "records":[{"record":current,"revision":"f".repeat(64)}]}}));
        assert_eq!(app.project_id, "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb");
        assert_eq!(app.draft.as_ref().unwrap().title, before.title);
        assert!(app.recovery_ready());
        assert!(!app.can_start_conflict_draft());

        let mut duplicate = editor();
        duplicate.begin_preview().unwrap();
        accept_preview(&mut duplicate);
        let before = duplicate.draft.as_ref().unwrap().clone();
        let mut current = duplicate.preview.as_ref().unwrap().record.clone();
        current["payload"]["statement"] = json!("Changed");
        duplicate.apply_fields(false).unwrap();
        duplicate.observe(SAVE, &json!({"success":false,"exit_code":1,
            "report":{"success":false,"error":"RepoPlanConflictError"}}));
        let current_item = json!({"record":current,"revision":"g".repeat(64)});
        duplicate.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":duplicate.project_id,"mode":"shared","complete":true,
            "records":[current_item.clone(),current_item]}}));
        assert!(!duplicate.has_verified_conflict_readback());
        assert!(!duplicate.can_start_conflict_draft());
        assert_eq!(duplicate.draft.as_ref().unwrap().title, before.title);
        assert_eq!(duplicate.draft.as_ref().unwrap().statement, before.statement);
    }

    #[test]
    fn unknown_project_readback_preserves_the_original_recovery_operation() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        let before = editor.draft.as_ref().unwrap().clone();
        let fields = editor.apply_fields(false).unwrap();
        editor.observe_error(SAVE, "Transport disconnected");
        editor.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
            "report":{"project_id":"another-project","mode":"shared","complete":true,
            "records":[]}}));
        assert!(editor.recovery_ready());
        assert_eq!(editor.draft.as_ref().unwrap().title, before.title);
        assert_eq!(editor.draft.as_ref().unwrap().statement, before.statement);
        assert_eq!(editor.apply_fields(true).unwrap(), fields);
    }

    #[test]
    fn conflict_signals_must_be_terminal_consistent_and_writable() {
        for (envelope, mode) in [
            (json!({"success":false,"exit_code":1,"terminal":false}), "shared"),
            (json!({"success":false,"exit_code":1,"in_progress":true}), "shared"),
            (json!({"success":true,"exit_code":0}), "shared"),
            (json!({"success":false,"exit_code":1}), "read_only"),
        ] {
            let mut editor = editor();
            editor.begin_preview().unwrap();
            accept_preview(&mut editor);
            let before = editor.draft.as_ref().unwrap().clone();
            let mut result = envelope;
            result["report"] = json!({"success":false,"error":"RepoPlanConflictError"});
            editor.apply_fields(false).unwrap();
            editor.observe(SAVE, &result);
            let mut current = editor.preview.as_ref().unwrap().record.clone();
            current["payload"]["statement"] = json!("Changed");
            editor.observe("Knowledge catalog", &json!({"success":true,"exit_code":0,
                "report":{"project_id":editor.project_id,"mode":mode,"complete":true,
                "records":[{"record":current,"revision":"h".repeat(64)}]}}));
            assert!(!editor.can_start_conflict_draft());
            assert_eq!(editor.draft.as_ref().unwrap().title, before.title);
            assert_eq!(editor.draft.as_ref().unwrap().statement, before.statement);
        }
    }

    #[test]
    fn saved_draft_requires_exact_readback_before_editing_next_revision() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        let record = editor.preview.as_ref().unwrap().record.clone();
        editor.apply_fields(false).unwrap();
        editor.observe(SAVE, &json!({"success":true,"exit_code":0,"report":{"success":true}}));
        let mut catalog = json!({"success":true,"exit_code":0,"report":{
            "project_id":editor.project_id,"mode":"shared","complete":true,
            "records":[{"record":record,"revision":HASH}]}});
        catalog["report"]["records"][0]["record"]["payload"]["statement"] = json!("Another edit");
        editor.observe("Knowledge catalog", &catalog);
        assert!(editor.outcome.as_ref().unwrap().confirmed);
        assert!(editor.draft.as_ref().unwrap().new_record);
        catalog["report"]["records"][0]["record"] = record;
        editor.observe("Knowledge catalog", &catalog);
        assert!(editor.outcome.is_none());
        assert!(!editor.has_unsaved_changes());
        let draft = editor.draft.as_mut().unwrap();
        assert!(!draft.new_record);
        draft.statement.push_str(" Next.");
        editor.begin_preview().unwrap();
        assert_eq!(editor.staged.as_ref().unwrap().batch["records"][0]["expected_revision"], HASH);
    }

    #[test]
    fn exact_catalog_read_resolves_unknown_save_without_replaying() {
        let mut editor = editor();
        editor.begin_preview().unwrap();
        accept_preview(&mut editor);
        let record = editor.preview.as_ref().unwrap().record.clone();
        editor.apply_fields(false).unwrap();
        editor.observe_error(SAVE, "Transport disconnected");
        let mut catalog = json!({"success":true,"exit_code":0,"report":{
            "project_id":editor.project_id,"mode":"shared","complete":true,
            "records":[{"record":record,"revision":"invalid"}]}});
        editor.observe("Knowledge catalog", &catalog);
        assert!(editor.recovery_ready());
        catalog["report"]["records"][0]["revision"] = json!(HASH);
        editor.observe("Knowledge catalog", &catalog);
        assert!(editor.outcome.as_ref().unwrap().confirmed);
        assert!(!editor.recovery_ready());
        assert!(!editor.apply_ready());
    }

    #[test]
    fn test_mapping_requires_intended_layer_and_valid_locators() {
        let mut editor = editor();
        let draft = editor.draft.as_mut().unwrap();
        draft.record["kind"] = json!("business_rule");
        draft.record["payload"]["verification_targets"] = json!([{"path":"tests/test_order.py","symbol":"test_paid"}]);
        draft.layer = "interpretation".into();
        assert!(draft.materialize(crate::settings::Locale::English).is_err());
        draft.layer = "intended".into();
        assert!(draft.materialize(crate::settings::Locale::English).is_ok());
        draft.record["payload"]["verification_targets"][0]["path"] = json!("../test_order.py");
        assert!(draft.materialize(crate::settings::Locale::English).is_err());
    }

    #[test]
    fn source_assertions_keep_their_required_evidence_layer() {
        let mut editor = editor();
        let draft = editor.draft.as_mut().unwrap();
        draft.record["payload"]["source_assertion"] =
            json!({"path":"config.py","format":"python_literal","key":["ENABLED"]});
        draft.layer = "observed".into();
        assert!(draft.materialize(crate::settings::Locale::English).is_err());
        draft.layer = "intended".into();
        assert!(draft.materialize(crate::settings::Locale::English).is_ok());
    }
}
