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
        record["payload"]["title"] = json!(self.title);
        record["payload"]["statement"] = json!(self.statement);
        record["payload"]["layer"] = json!(self.layer);
        if serde_json::to_vec_pretty(&record).map_or(true, |data| data.len() + 1 > 10_000) {
            return Err(translations::text(
                locale,
                "This record exceeds the knowledge record size limit.",
            ));
        }
        Ok(record)
    }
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
    staged: Option<Staged>,
    preview_pending: bool,
    pending_selection: Option<Selection>,
}

impl Editor {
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
        self.preview = None;
        self.staged = None;
        self.preview_pending = false;
        self.outcome = None;
        self.notice = None;
        self.pending_selection = None;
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
        self.preview.is_some()
            && self.staged.is_some()
            && self
                .outcome
                .as_ref()
                .is_some_and(|outcome| !outcome.confirmed)
    }

    pub fn apply_fields(&mut self, recover: bool) -> Option<Value> {
        if self.pending_selection.is_some() {
            return None;
        }
        if if recover {
            !self.recovery_ready()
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
            let Some(rows) = body["records"].as_array() else {
                self.notice = Some(explanation(body, translations::text(self.locale, "The knowledge catalog is unavailable. Initialize knowledge under Advanced operations if this is a new repository.")));
                return;
            };
            let Some(project) = nonempty(&body["project_id"]) else {
                return;
            };
            if !self.project_id.is_empty() && self.project_id != project {
                self.discard_review();
                self.draft = None;
            }
            self.project_id = project.to_owned();
            self.mode = body["mode"].as_str().unwrap_or("read_only").to_owned();
            self.records = rows.iter().take(128).cloned().collect();
            self.loaded = true;
            self.incomplete = !successful || body["complete"] != true || rows.len() > 128;
            self.notice = None;
            // A fresh canonical read can resolve an interrupted save without replaying it.
            // Require an exact matching record and a valid returned revision.
            if successful
                && self
                    .outcome
                    .as_ref()
                    .is_some_and(|outcome| !outcome.confirmed)
                && self.staged.as_ref().is_some_and(|staged| {
                    self.records.iter().any(|item| {
                        item["record"] == staged.batch["records"][0]["record"]
                            && digest(&item["revision"], false).is_some()
                    })
                })
            {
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
                    explanation(body, translations::text(self.locale, "The save was not confirmed. Keep this reviewed draft and recover the same operation before starting another edit."))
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
