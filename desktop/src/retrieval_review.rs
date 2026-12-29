//! Personal candidate review has its own transient pipe and view state.
use super::*;

const VIEW: &str = "Laya capture";
const QUERY_ID: &str = "private_retrieval_review_query";
type Key = (u64, u64);

fn tr(locale: settings::Locale, en: &'static str, cs: &'static str) -> &'static str {
    if locale == settings::Locale::Czech {
        cs
    } else {
        en
    }
}
fn hex_id(value: &Value) -> Option<String> {
    let id = value.as_str()?;
    (id.len() == 64
        && id
            .bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)))
    .then(|| id.to_owned())
}
fn bounded_text(value: &Value, max: usize) -> Option<String> {
    let text = value.as_str()?;
    (!text.trim().is_empty() && text.len() <= max && !text.contains('\0')).then(|| text.to_owned())
}
#[derive(Clone, Copy, PartialEq, Eq, Default)]
enum Status {
    #[default]
    Pending,
    Reviewed,
    Rejected,
}
impl Status {
    fn parse(value: &Value) -> Option<Self> {
        Some(match value.as_str()? {
            "pending" => Self::Pending,
            "reviewed" => Self::Reviewed,
            "rejected" => Self::Rejected,
            _ => return None,
        })
    }
    fn as_str(self) -> &'static str {
        match self {
            Self::Pending => "pending",
            Self::Reviewed => "reviewed",
            Self::Rejected => "rejected",
        }
    }
    fn label(self, locale: settings::Locale) -> &'static str {
        match self {
            Self::Pending => tr(locale, "To review", "Ke kontrole"),
            Self::Reviewed => tr(locale, "Reviewed", "Zkontrolováno"),
            Self::Rejected => tr(locale, "Rejected", "Vyřazeno"),
        }
    }
}
#[derive(Clone)]
struct Row {
    id: String,
    revision: String,
    status: Status,
    created_at: f64,
}
impl Row {
    fn parse(value: &Value) -> Option<Self> {
        if value.as_object()?.len() != 5 {
            return None;
        }
        let time = value["created_at"].as_f64()?;
        let updated = value["updated_at"].as_f64()?;
        if !(time.is_finite() && time > 0.0 && updated.is_finite() && updated > 0.0) {
            return None;
        }
        Some(Self {
            id: hex_id(&value["candidate_id"])?,
            revision: hex_id(&value["revision"])?,
            status: Status::parse(&value["status"])?,
            created_at: time,
        })
    }
    fn args(&self, root: &str, action: &str) -> Value {
        json!({"action":action,"root":root,"candidate_id":self.id,"revision":self.revision})
    }
}
#[derive(Clone)]
struct Cursor {
    created_at: f64,
    id: String,
}
impl Cursor {
    fn json(&self) -> Value {
        json!({"created_at":self.created_at,"candidate_id":self.id})
    }
}
struct Page {
    rows: Vec<Row>,
    counts: [u64; 4],
    next: Option<Cursor>,
}
impl Page {
    fn parse(value: &Value, root: &str, status: Status) -> Option<Self> {
        if value["root"].as_str()? != root {
            return None;
        }
        let rows = value["items"]
            .as_array()?
            .iter()
            .map(Row::parse)
            .collect::<Option<Vec<_>>>()?;
        let mut ids = std::collections::BTreeSet::new();
        if rows.len() > 25
            || rows
                .iter()
                .any(|r| r.status != status || !ids.insert(&r.id))
        {
            return None;
        }
        let counts = [
            value["counts"]["pending"].as_u64()?,
            value["counts"]["reviewed"].as_u64()?,
            value["counts"]["rejected"].as_u64()?,
            value["counts"]["exports"].as_u64()?,
        ];
        let next = if value.get("next_cursor")?.is_null() {
            None
        } else {
            let last = rows.last()?;
            if value["next_cursor"]["created_at"].as_f64()? != last.created_at
                || value["next_cursor"]["candidate_id"].as_str()? != last.id
            {
                return None;
            }
            Some(Cursor {
                created_at: last.created_at,
                id: last.id.clone(),
            })
        };
        Some(Self { rows, counts, next })
    }
}
struct Scopes {
    roots: Vec<String>,
    capture_enabled: bool,
    state: String,
    pending_by_root: Option<BTreeMap<String, u64>>,
}
impl Scopes {
    fn parse(value: &Value) -> Option<Self> {
        let state = value["state"].as_str()?;
        if !matches!(state, "ready" | "metadata" | "no_scope" | "state_disabled") {
            return None;
        }
        let roots = value["roots"]
            .as_array()?
            .iter()
            .map(|v| bounded_text(v, 16_384))
            .collect::<Option<Vec<_>>>()?;
        if (state == "ready") != !roots.is_empty()
            || roots
                .iter()
                .collect::<std::collections::BTreeSet<_>>()
                .len()
                != roots.len()
        {
            return None;
        }
        let pending_by_root = Self::parse_pending_counts(value, &roots);
        Some(Self {
            roots,
            capture_enabled: value["capture_enabled"].as_bool()?,
            state: state.into(),
            pending_by_root,
        })
    }

    fn parse_pending_counts(value: &Value, roots: &[String]) -> Option<BTreeMap<String, u64>> {
        let counts = value.get("pending_counts")?.as_object()?;
        let by_root = counts.get("by_root")?.as_object()?;
        if counts.len() != 2 || by_root.len() != roots.len() {
            return None;
        }
        let pending = roots
            .iter()
            .map(|root| Some((root.clone(), by_root.get(root)?.as_u64()?)))
            .collect::<Option<BTreeMap<_, _>>>()?;
        let total = pending.values().try_fold(0_u64, |sum, n| sum.checked_add(*n))?;
        (total == counts.get("total")?.as_u64()?).then_some(pending)
    }

    fn pending_total(&self) -> Option<u64> {
        self.pending_by_root.as_ref()?.values().try_fold(0_u64, |sum, n| sum.checked_add(*n))
    }

    fn update_project_pending(&mut self, root: &str, count: u64) {
        if let Some(value) = self.pending_by_root.as_mut().and_then(|pending| pending.get_mut(root)) {
            *value = count;
        }
    }

    fn project_label(&self, root: &str, locale: settings::Locale) -> String {
        match self.pending_by_root.as_ref().and_then(|counts| counts.get(root)) {
            Some(count) => format!("{root} ({count} {})", tr(locale, "to review", "ke kontrole")),
            None => root.to_owned(),
        }
    }
}
#[derive(Clone, Copy, PartialEq, Eq)]
enum Judgment {
    Relevant,
    Nonrelevant,
    Unknown,
}
impl Judgment {
    fn parse(value: &Value) -> Option<Self> {
        Some(match value.as_str()? {
            "relevant" => Self::Relevant,
            "nonrelevant" => Self::Nonrelevant,
            "unknown" => Self::Unknown,
            _ => return None,
        })
    }
    fn as_str(self) -> &'static str {
        match self {
            Self::Relevant => "relevant",
            Self::Nonrelevant => "nonrelevant",
            Self::Unknown => "unknown",
        }
    }
    fn label(self, locale: settings::Locale) -> &'static str {
        match self {
            Self::Relevant => tr(locale, "Relevant", "Relevantní"),
            Self::Nonrelevant => tr(locale, "Not relevant", "Nerelevantní"),
            Self::Unknown => tr(locale, "Unsure", "Nevím"),
        }
    }
}
struct Document {
    id: String,
    path: String,
    text: String,
}
struct Candidate {
    query: String,
    original_query: String,
    judgment_query: String,
    labels_reset_for_query: bool,
    documents: Vec<Document>,
    partial_scope: Option<(usize, usize)>,
    judgments: BTreeMap<String, Judgment>,
    original: BTreeMap<String, Judgment>,
}
impl Candidate {
    fn parse(value: &Value, row: &Row) -> Option<Self> {
        if value.as_object()?.len() != 6
            || value["candidate_id"].as_str()? != row.id
            || value["revision"].as_str()? != row.revision
            || Status::parse(&value["status"])? != row.status
        {
            return None;
        }
        let mut query = bounded_text(&value["query"], 2048)?;
        let docs = value["documents"].as_array()?;
        if !(2..=128).contains(&docs.len()) {
            return None;
        }
        let mut documents = Vec::new();
        let mut ids = std::collections::BTreeSet::new();
        for doc in docs {
            if doc.as_object()?.len() != 3 {
                return None;
            }
            let id = hex_id(&doc["document_id"])?;
            if !ids.insert(id.clone()) {
                return None;
            }
            documents.push(Document {
                id,
                path: bounded_text(&doc["path"], 16384)?,
                text: bounded_text(&doc["text"], 8192)?,
            });
        }
        let mut judgments = BTreeMap::new();
        if row.status == Status::Reviewed {
            query = bounded_text(&value["review"]["query"], 2048)?;
            for (id, label) in value["review"]["judgments"].as_object()? {
                if !ids.contains(id) {
                    return None;
                }
                judgments.insert(id.clone(), Judgment::parse(label)?);
            }
            if judgments.len() != documents.len() {
                return None;
            }
        } else if !value.get("review")?.is_null() {
            return None;
        }
        Some(Self {
            original_query: query.clone(),
            judgment_query: query.trim().to_owned(),
            labels_reset_for_query: false,
            query,
            documents,
            partial_scope: None,
            original: judgments.clone(),
            judgments,
        })
    }
    fn read_collection_scope(&mut self, value: &Value) {
        self.partial_scope = None;
        if value["kind"].as_str() != Some("partial")
            || value["full_rank_verified"].as_bool() != Some(true)
        {
            return;
        }
        let counts = [
            "teacher_documents",
            "source_verified_documents",
            "reviewable_documents",
            "retained_documents",
        ]
        .map(|key| value[key].as_u64().unwrap_or(0));
        let [total, verified, reviewable, retained] = counts;
        if (2..=128).contains(&total)
            && retained >= 2
            && retained < total
            && retained <= reviewable
            && reviewable <= verified
            && verified <= total
            && retained == self.documents.len() as u64
        {
            self.partial_scope = Some((retained as usize, total as usize));
        }
    }
    fn dirty(&self) -> bool {
        self.query != self.original_query || self.judgments != self.original
    }
    fn sync_query_judgments(&mut self) {
        let current = self.query.trim();
        if current != self.judgment_query {
            self.judgment_query = current.to_owned();
            self.labels_reset_for_query |= !self.judgments.is_empty();
            self.judgments.clear();
        }
    }
    fn complete(&self) -> bool {
        self.query.trim() == self.judgment_query
            && self.judgments.len() == self.documents.len()
            && !self.query.trim().is_empty()
            && self.query.chars().count() <= 512
    }
    fn label_args(&self, row: &Row, root: &str) -> Option<Value> {
        if !self.complete() {
            return None;
        }
        let judgments = self
            .judgments
            .iter()
            .map(|(id, label)| (id.clone(), label.as_str()))
            .collect::<BTreeMap<_, _>>();
        let mut args = row.args(root, "label");
        args["judgments"] = json!(judgments);
        args["query_override"] = json!(self.query);
        Some(args)
    }
}

enum Job {
    Scopes,
    Page,
    Open(Row),
    Mutation,
    Export,
}
struct Running {
    key: Key,
    job: Job,
    receiver: mpsc::Receiver<Result<Value, String>>,
}
enum Notice {
    Failure(&'static str),
    Saved,
    Export(u64, u64),
}
#[derive(Default)]
pub(super) struct State {
    key: Option<Key>,
    scopes: Option<Scopes>,
    root: String,
    status: Status,
    page: Option<Page>,
    cursor: Option<Cursor>,
    back: Vec<Option<Cursor>>,
    selected: Option<Row>,
    candidate: Option<Candidate>,
    running: Option<Running>,
    notice: Option<Notice>,
    attempted: bool,
    confirm_delete: bool,
    confirm_discard: bool,
    focus_back: bool,
    focus_row: Option<String>,
}
impl State {
    pub(super) fn dirty(&self) -> bool {
        self.candidate.as_ref().is_some_and(Candidate::dirty)
    }
    fn can_confirm_delete(&self) -> bool {
        self.confirm_delete && self.running.is_none() && !self.dirty()
    }
    fn clear_detail(&mut self, ctx: &egui::Context) {
        self.focus_row = self.selected.as_ref().map(|row| row.id.clone());
        self.selected = None;
        self.candidate = None;
        self.confirm_delete = false;
        self.confirm_discard = false;
        ctx.data_mut(|d| d.remove::<egui::text_edit::TextEditState>(egui::Id::new(QUERY_ID)));
    }
    fn sync(&mut self, key: Option<Key>, ctx: &egui::Context) {
        if self.key != key {
            self.clear_detail(ctx);
            *self = Self {
                key,
                ..Default::default()
            };
        }
    }
    fn start(&mut self, install: Install, ctx: &egui::Context, job: Job, args: Value) {
        let Some(key) = self.key else {
            return;
        };
        if self.running.is_some() {
            return;
        }
        let (sender, receiver) = mpsc::channel();
        self.running = Some(Running { key, job, receiver });
        let ctx = ctx.clone();
        let payload = request("retrieval_review", args);
        thread::spawn(move || {
            let _ = sender.send(install.call(&payload, |_| {}));
            ctx.request_repaint();
        });
    }
    fn load_scopes(&mut self, install: Install, ctx: &egui::Context) {
        self.attempted = true;
        self.start(install, ctx, Job::Scopes, json!({"action":"scopes"}));
    }
    fn load_page(&mut self, install: Install, ctx: &egui::Context) {
        self.page = None;
        self.start(install,ctx,Job::Page,json!({"action":"page","root":self.root,"status":self.status.as_str(),"limit":25,"cursor":self.cursor.as_ref().map(Cursor::json)}));
    }
    fn receive(&mut self, install: Install, ctx: &egui::Context) {
        let Some(running) = self.running.as_ref() else {
            return;
        };
        let result = match running.receiver.try_recv() {
            Ok(r) => r,
            Err(mpsc::TryRecvError::Empty) => return,
            Err(_) => Err(String::new()),
        };
        let running = self.running.take().expect("review operation");
        if self.key != Some(running.key) {
            return;
        }
        let value = result.unwrap_or(Value::Null);
        let state = value["state"].as_str().unwrap_or("unavailable");
        let failure = match state {
            "stale" => "stale",
            "source_changed" => "source_changed",
            "scope_unavailable" => "scope_unavailable",
            "invalid_request" | "review_invalid" => "invalid_request",
            "conflicting_labels" => "conflicting_labels",
            "metadata" => "metadata",
            "no_scope" => "no_scope",
            "state_disabled" => "state_disabled",
            _ => "unavailable",
        };
        match running.job {
            Job::Scopes => {
                self.scopes = Scopes::parse(&value);
                if self.scopes.is_none() {
                    self.notice = Some(Notice::Failure(failure));
                }
            }
            Job::Page => {
                self.page = Page::parse(&value, &self.root, self.status).filter(|_| state == "ok");
                if let Some(page) = &self.page {
                    if let Some(scopes) = &mut self.scopes {
                        scopes.update_project_pending(&self.root, page.counts[0]);
                    }
                } else {
                    self.notice = Some(Notice::Failure(failure));
                }
            }
            Job::Open(row) => {
                self.candidate =
                    Candidate::parse(&value["candidate"], &row).filter(|_| state == "ok");
                if let Some(candidate) = &mut self.candidate {
                    candidate.read_collection_scope(&value["collection_scope"]);
                    self.focus_back = true;
                } else {
                    self.notice = Some(Notice::Failure(failure));
                    if state == "stale" || state == "scope_unavailable" {
                        self.clear_detail(ctx);
                        self.page = None;
                    }
                }
            }
            Job::Mutation | Job::Export => {
                let export = matches!(running.job, Job::Export);
                if state == "ok" {
                    self.notice = if export {
                        match (value["rows"].as_u64(), value["stale_candidates"].as_u64()) {
                            (Some(rows), Some(stale)) => Some(Notice::Export(rows, stale)),
                            _ => Some(Notice::Failure("unavailable")),
                        }
                    } else {
                        Some(Notice::Saved)
                    };
                    self.clear_detail(ctx);
                    self.cursor = None;
                    self.back.clear();
                    self.load_page(install, ctx);
                } else {
                    self.notice = Some(Notice::Failure(failure));
                    if export || failure != "invalid_request" {
                        self.clear_detail(ctx);
                        self.page = None;
                        self.cursor = None;
                        self.back.clear();
                    }
                }
            }
        }
    }
}

fn failure_text(locale: settings::Locale, code: &str) -> &'static str {
    match code {
        "stale"=>tr(locale,"This example changed. Refresh the list before continuing.","Příklad se změnil. Před pokračováním obnovte seznam."),
        "source_changed"=>tr(locale,"The original source changed or is no longer available. You can reject or delete this example.","Původní zdroj se změnil nebo již není dostupný. Příklad můžete vyřadit nebo smazat."),
        "scope_unavailable"|"metadata"|"no_scope"|"state_disabled"=>tr(locale,"This scope is no longer available. Reload the projects.","Tento rozsah již není dostupný. Obnovte seznam projektů."),
        "conflicting_labels"=>tr(locale,"Some examples contain conflicting relevance labels. Review them before exporting.","Některé příklady mají protichůdné označení relevance. Před exportem je zkontrolujte."),
        "invalid_request"=>tr(locale,"The review is incomplete or invalid. Check the query and labels.","Kontrola není úplná nebo platná. Zkontrolujte dotaz a označení."),
        _=>tr(locale,"Result unavailable. Refresh before retrying.","Výsledek není k dispozici. Před opakováním obnovte seznam."),
    }
}

impl Desktop {
    pub(super) fn poll_retrieval_review(&mut self, ctx: &egui::Context) {
        let key =
            (self.current() == VIEW && !self.raw_view).then_some((self.scope_id, self.view_id));
        self.retrieval_review.sync(key, ctx);
        self.retrieval_review.receive(self.install.clone(), ctx);
        #[cfg(test)]
        if self.test_transport.is_some() {
            return;
        }
        if key.is_some() && !self.retrieval_review.attempted {
            self.retrieval_review.load_scopes(self.install.clone(), ctx);
        }
    }
    pub(super) fn render_retrieval_review(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        if self.current() != VIEW || self.raw_view {
            return;
        }
        let locale = self.locale;
        let install = self.install.clone();
        let state = &mut self.retrieval_review;
        ui.separator();
        ui.heading(tr(
            locale,
            "Review retrieval examples",
            "Kontrola příkladů vyhledávání",
        ));
        ui.label(tr(locale,"Reviewed examples can be exported for training embeddings and the reranker. Laya and verification observations are counts only.","Zkontrolované příklady lze exportovat pro trénování embeddingů a rerankeru. U Laya a ověření jsou dostupné pouze počty."));
        let idle = state.running.is_none();
        if let Some(notice) = &state.notice {
            match notice {
                Notice::Failure(code) => {
                    ui.colored_label(ui.visuals().warn_fg_color, failure_text(locale, code));
                }
                Notice::Saved => {
                    ui.label(tr(locale, "Changes saved.", "Změny uloženy."));
                }
                Notice::Export(rows, stale) => {
                    ui.label(format!(
                        "{}: {rows} · {}: {stale}",
                        tr(
                            locale,
                            "Local training rows exported",
                            "Lokálně exportované trénovací řádky"
                        ),
                        tr(
                            locale,
                            "Stale examples excluded",
                            "Vynechané neaktuální příklady"
                        )
                    ));
                    ui.small(tr(
                        locale,
                        "Independent evaluation is still required.",
                        "Stále je nutné nezávislé vyhodnocení.",
                    ));
                }
            }
        }
        if !idle {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(tr(locale, "Working…", "Zpracovávám…"));
            });
        }
        if ui
            .add_enabled(
                idle && state.selected.is_none(),
                egui::Button::new(tr(locale, "Reload projects", "Obnovit projekty")),
            )
            .clicked()
        {
            state.root.clear();
            state.scopes = None;
            state.page = None;
            state.cursor = None;
            state.back.clear();
            state.notice = None;
            state.load_scopes(install.clone(), ctx);
            return;
        }
        let Some(scopes) = state.scopes.as_ref() else {
            return;
        };
        if scopes.state != "ready" {
            ui.label(match scopes.state.as_str() {
                "metadata" => tr(
                    locale,
                    "Metadata-only mode: no authorized reviewable code.",
                    "Režim metadat: žádný povolený kód ke kontrole.",
                ),
                "no_scope" => tr(
                    locale,
                    "No authorized personal project is configured.",
                    "Není nastaven žádný povolený osobní projekt.",
                ),
                _ => tr(
                    locale,
                    "Local Agent State is disabled.",
                    "Lokální úložiště Agent State je vypnuté.",
                ),
            });
            return;
        }
        if !scopes.capture_enabled {
            ui.small(tr(locale,"New capture is off. Previously captured authorized examples can still be reviewed.","Sběr nových příkladů je vypnutý. Dříve uložené povolené příklady lze zkontrolovat."));
        }
        match scopes.pending_total() {
            Some(total) => ui.strong(format!("{}: {total}", tr(locale, "All pending", "Celkem ke kontrole"))),
            None => ui.small(tr(locale, "Pending counts unavailable", "Počty ke kontrole nedostupné")),
        };
        let mut selected_scope = state.root.clone();
        ui.add_enabled_ui(idle && state.selected.is_none(), |ui| {
            ui.label(tr(locale, "Personal project", "Osobní projekt"));
            egui::ComboBox::from_id_salt("retrieval_review_scope")
                .width(ui.available_width().min(560.0))
                .selected_text(if selected_scope.is_empty() {
                    tr(locale, "Choose a project…", "Vyberte projekt…").to_owned()
                } else {
                    scopes.project_label(&selected_scope, locale)
                })
                .show_ui(ui, |ui| {
                    for root in &scopes.roots {
                        ui.selectable_value(&mut selected_scope, root.clone(), scopes.project_label(root, locale));
                    }
                });
        });
        if selected_scope != state.root {
            state.root = selected_scope;
            state.cursor = None;
            state.back.clear();
            state.notice = None;
            state.load_page(install.clone(), ctx);
            return;
        }
        if state.root.is_empty() {
            return;
        }
        if let Some(page) = &state.page {
            ui.horizontal_wrapped(|ui| {
                for (label, count) in [
                    (Status::Pending.label(locale), page.counts[0]),
                    (Status::Reviewed.label(locale), page.counts[1]),
                    (Status::Rejected.label(locale), page.counts[2]),
                    (
                        tr(locale, "Recorded exports", "Evidované exporty"),
                        page.counts[3],
                    ),
                ] {
                    ui.strong(format!("{label}: {count}"));
                }
            });
        }
        if state.selected.is_none() {
            ui.horizontal_wrapped(|ui| {
                let mut status = state.status;
                ui.add_enabled_ui(idle, |ui| {
                    for option in [Status::Pending, Status::Reviewed, Status::Rejected] {
                        ui.selectable_value(&mut status, option, option.label(locale));
                    }
                });
                if status != state.status {
                    state.status = status;
                    state.cursor = None;
                    state.back.clear();
                    state.notice = None;
                    state.load_page(install.clone(), ctx);
                }
                if ui
                    .add_enabled(
                        idle,
                        egui::Button::new(tr(locale, "Refresh list", "Obnovit seznam")),
                    )
                    .clicked()
                {
                    state.cursor = None;
                    state.back.clear();
                    state.notice = None;
                    state.load_page(install.clone(), ctx);
                }
                if ui
                    .add_enabled(
                        idle && state.page.as_ref().is_some_and(|p| p.counts[1] > 0),
                        egui::Button::new(tr(
                            locale,
                            "Export reviewed training data",
                            "Exportovat zkontrolovaná trénovací data",
                        )),
                    )
                    .clicked()
                {
                    state.notice = None;
                    state.start(
                        install.clone(),
                        ctx,
                        Job::Export,
                        json!({"action":"export","root":state.root}),
                    );
                }
            });
        }
        if state.selected.is_some() && ui.available_width() >= 850.0 {
            ui.columns(2, |columns| {
                state.list_ui(&mut columns[0], ctx, locale, install.clone());
                state.detail_ui(&mut columns[1], ctx, locale, install.clone());
            });
        } else if state.selected.is_some() {
            state.detail_ui(ui, ctx, locale, install.clone());
        } else {
            state.list_ui(ui, ctx, locale, install);
        }
    }
}
impl State {
    fn list_ui(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        locale: settings::Locale,
        install: Install,
    ) {
        let Some(page) = &self.page else {
            return;
        };
        if page.rows.is_empty() {
            ui.label(tr(
                locale,
                "No examples in this category.",
                "V této kategorii nejsou žádné příklady.",
            ));
            return;
        }
        let idle = self.running.is_none() && self.selected.is_none();
        let mut chosen = None;
        for (index, row) in page.rows.iter().enumerate() {
            ui.horizontal_wrapped(|ui| {
                let number = self.back.len() * 25 + index + 1;
                let now = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .ok()
                    .map(|d| d.as_secs_f64());
                let age = records::localized_relative_time(
                    locale,
                    "created_at",
                    &json!(row.created_at),
                    now,
                )
                .unwrap_or_default();
                ui.label(format!("{} · {age}", row.status.label(locale)));
                let response = ui
                    .push_id(&row.id, |ui| {
                        ui.add_enabled(
                            idle,
                            egui::Button::new(format!(
                                "{} {number}",
                                tr(locale, "Open example", "Otevřít příklad")
                            )),
                        )
                    })
                    .inner;
                if self.focus_row.as_ref() == Some(&row.id) {
                    response.request_focus();
                    self.focus_row = None;
                }
                if response.clicked() {
                    chosen = Some(row.clone());
                }
            });
        }
        let next = page.next.clone();
        let mut move_page = false;
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(
                    idle && !self.back.is_empty(),
                    egui::Button::new(tr(locale, "Previous", "Předchozí")),
                )
                .clicked()
            {
                self.cursor = self.back.pop().flatten();
                move_page = true;
            }
            if ui
                .add_enabled(
                    idle && next.is_some(),
                    egui::Button::new(tr(locale, "Next", "Další")),
                )
                .clicked()
            {
                self.back.push(self.cursor.take());
                self.cursor = next;
                move_page = true;
            }
        });
        if move_page {
            self.load_page(install.clone(), ctx);
        }
        if let Some(row) = chosen {
            self.notice = None;
            self.selected = Some(row.clone());
            self.start(
                install,
                ctx,
                Job::Open(row.clone()),
                row.args(&self.root, "open"),
            );
        }
    }
    fn detail_ui(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &egui::Context,
        locale: settings::Locale,
        install: Install,
    ) {
        let Some(row) = self.selected.clone() else {
            return;
        };
        let idle = self.running.is_none();
        let editable = idle && !self.confirm_delete;
        let back = ui.add_enabled(
            editable,
            egui::Button::new(tr(locale, "Back to examples", "Zpět na příklady")),
        );
        if self.focus_back {
            back.request_focus();
            self.focus_back = false;
        }
        if back.clicked() {
            if self.dirty() {
                self.confirm_discard = true;
            } else {
                self.clear_detail(ctx);
                return;
            }
        }
        if self.confirm_discard {
            ui.label(tr(
                locale,
                "Discard unsaved labels and query?",
                "Zahodit neuložené označení a dotaz?",
            ));
            ui.horizontal_wrapped(|ui| {
                if ui.button(tr(locale, "Discard", "Zahodit")).clicked() {
                    self.clear_detail(ctx);
                }
                if ui
                    .button(tr(locale, "Keep editing", "Pokračovat v úpravách"))
                    .clicked()
                {
                    self.confirm_discard = false;
                }
            });
            return;
        }
        let mut save = None;
        if let Some(candidate) = &mut self.candidate {
            let label = ui.label(tr(locale, "Search query", "Vyhledávací dotaz"));
            ui.add_enabled(
                editable,
                egui::TextEdit::singleline(&mut candidate.query)
                    .id(egui::Id::new(QUERY_ID))
                    .char_limit(512)
                    .desired_width(f32::INFINITY),
            ).labelled_by(label.id);
            candidate.sync_query_judgments();
            if candidate.labels_reset_for_query && !candidate.complete() {
                ui.small(tr(
                    locale,
                    "Query changed. Label the excerpts again.",
                    "Dotaz se změnil. Označte úryvky znovu.",
                ));
            }
            if let Some((retained, total)) = candidate.partial_scope {
                ui.small(format!(
                    "{}: {retained}/{total}",
                    tr(locale, "Verified code sample", "Ověřený vzorek kódu")
                ));
            }
            ui.small(tr(locale,"Label each excerpt. Unsure means insufficient evidence, not a negative example.","Označte každý úryvek. Nevím znamená nedostatek podkladů, nikoli negativní příklad."));
            for (index, doc) in candidate.documents.iter().enumerate() {
                ui.push_id(&doc.id, |ui| {
                    ui.separator();
                    ui.strong(format!("{} {}", tr(locale, "Excerpt", "Úryvek"), index + 1));
                    ui.label(&doc.path);
                    ui.add(egui::Label::new(egui::RichText::new(&doc.text).monospace()).wrap());
                    ui.horizontal_wrapped(|ui| {
                        for judgment in
                            [Judgment::Relevant, Judgment::Nonrelevant, Judgment::Unknown]
                        {
                            if ui
                                .add_enabled(
                                    editable,
                                    egui::Button::new(judgment.label(locale)).selected(
                                        candidate.judgments.get(&doc.id) == Some(&judgment),
                                    ),
                                )
                                .clicked()
                            {
                                candidate.judgments.insert(doc.id.clone(), judgment);
                            }
                        }
                    });
                });
            }
            if ui
                .add_enabled(
                    editable && candidate.complete(),
                    egui::Button::new(tr(locale, "Save review", "Uložit kontrolu")),
                )
                .clicked()
            {
                save = candidate.label_args(&row, &self.root);
            }
        }
        if let Some(args) = save {
            self.notice = None;
            self.start(install.clone(), ctx, Job::Mutation, args);
        }
        if ui
            .add_enabled(
                editable && !self.dirty() && row.status != Status::Rejected,
                egui::Button::new(tr(locale, "Reject example", "Vyřadit příklad")),
            )
            .clicked()
        {
            self.notice = None;
            self.start(
                install.clone(),
                ctx,
                Job::Mutation,
                row.args(&self.root, "reject"),
            );
        }
        if ui
            .add_enabled(
                editable && !self.dirty(),
                egui::Button::new(tr(locale, "Delete example", "Smazat příklad")),
            )
            .clicked()
        {
            self.confirm_delete = true;
        }
        if self.confirm_delete {
            ui.label(tr(
                locale,
                "Delete this example and invalidate its local exports?",
                "Smazat příklad a zneplatnit jeho lokální exporty?",
            ));
            ui.horizontal_wrapped(|ui| {
                if ui
                    .add_enabled(
                        self.can_confirm_delete(),
                        egui::Button::new(tr(locale, "Delete permanently", "Smazat trvale")),
                    )
                    .clicked()
                {
                    self.confirm_delete = false;
                    self.notice = None;
                    self.start(
                        install.clone(),
                        ctx,
                        Job::Mutation,
                        row.args(&self.root, "delete"),
                    );
                }
                if ui.button(tr(locale, "Cancel", "Zrušit")).clicked() {
                    self.confirm_delete = false;
                }
            });
        }
        if self.dirty() {
            ui.small(tr(
                locale,
                "Unsaved review. Save or discard before leaving.",
                "Neuložená kontrola. Před odchodem ji uložte nebo zahoďte.",
            ));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn row_json() -> Value {
        json!({"candidate_id":"a".repeat(64),"status":"pending","created_at":100.0,"updated_at":100.0,"revision":"b".repeat(64)})
    }
    fn candidate_json() -> Value {
        json!({"candidate_id":"a".repeat(64),"revision":"b".repeat(64),"status":"pending","query":"synthetic personal query","review":null,"documents":[
        {"document_id":"c".repeat(64),"path":"synthetic/a.py","text":"synthetic private excerpt A"},
        {"document_id":"d".repeat(64),"path":"synthetic/b.py","text":"synthetic private excerpt B"}]})
    }
    fn page_json() -> Value {
        json!({"state":"ok","root":"personal-synthetic","counts":{"pending":1,"reviewed":0,"rejected":0,"exports":0},"items":[row_json()],"next_cursor":null})
    }
    #[test]
    fn pending_scope_counts_are_optional_scoped_and_update_from_project_page() {
        let mut value = json!({"state":"ready","roots":["personal-a","personal-b"],"capture_enabled":true});
        let old = Scopes::parse(&value).unwrap();
        assert_eq!(old.pending_total(), None);
        assert_eq!(old.project_label("personal-a", settings::Locale::English), "personal-a");
        value["pending_counts"] = json!({"total":3,"by_root":{"personal-a":3,"personal-b":0}});
        let mut scopes = Scopes::parse(&value).unwrap();
        assert_eq!(scopes.pending_total(), Some(3));
        assert_eq!(scopes.project_label("personal-a", settings::Locale::English), "personal-a (3 to review)");
        assert_eq!(scopes.project_label("personal-b", settings::Locale::Czech), "personal-b (0 ke kontrole)");
        scopes.update_project_pending("personal-a", 1);
        scopes.update_project_pending("foreign", 100);
        assert_eq!(scopes.pending_total(), Some(1));
        scopes.update_project_pending("personal-a", 0);
        assert_eq!(scopes.pending_total(), Some(0));
        value["pending_counts"] = json!({"total":3,"by_root":{"personal-a":3,"foreign":0}});
        assert_eq!(Scopes::parse(&value).unwrap().pending_total(), None);
        value["pending_counts"] = json!({"total":0,"by_root":{"personal-a":3,"personal-b":0}});
        assert_eq!(Scopes::parse(&value).unwrap().pending_total(), None);
        value["pending_counts"] = Value::Null;
        assert_eq!(Scopes::parse(&value).unwrap().pending_total(), None);
    }
    #[test]
    fn neutral_scope_sibling_does_not_change_candidate_shape_or_labels() {
        let row = Row::parse(&row_json()).unwrap();
        let envelope = json!({"state":"ok","candidate":candidate_json(),"collection_scope":{
            "kind":"partial","teacher_documents":7,"source_verified_documents":3,
            "reviewable_documents":2,"retained_documents":2,"full_rank_verified":true}});
        let mut candidate = Candidate::parse(&envelope["candidate"], &row).unwrap();
        assert_eq!(candidate.partial_scope, None);
        candidate.read_collection_scope(&envelope["collection_scope"]);
        assert_eq!(candidate.partial_scope, Some((2, 7)));
        assert!(candidate.judgments.is_empty());
        let mut malformed = envelope["collection_scope"].clone();
        malformed["retained_documents"] = json!(3);
        candidate.read_collection_scope(&malformed);
        assert_eq!(candidate.partial_scope, None);
        candidate.read_collection_scope(&json!({"kind":"unknown","retained_documents":2,"full_rank_verified":false}));
        assert_eq!(candidate.partial_scope, None);
    }
    #[test]
    fn review_payload_fenced_and_no_default_human_labels() {
        let row = Row::parse(&row_json()).unwrap();
        let valid = candidate_json();
        let mut candidate = Candidate::parse(&valid, &row).unwrap();
        assert!(!candidate.dirty());
        assert!(!candidate.complete());
        candidate
            .judgments
            .insert("c".repeat(64), Judgment::Unknown);
        assert!(candidate.dirty());
        assert!(!candidate.complete());
        candidate
            .judgments
            .insert("d".repeat(64), Judgment::Relevant);
        assert!(candidate.complete());
        for field in ["candidate_id", "revision"] {
            let mut bad = valid.clone();
            bad[field] = json!("e".repeat(64));
            assert!(Candidate::parse(&bad, &row).is_none());
        }
        let mut bad = valid;
        bad["documents"][0]["score"] = json!(0.9);
        assert!(Candidate::parse(&bad, &row).is_none());
        let page = page_json();
        assert!(Page::parse(&page, "personal-synthetic", Status::Pending).is_some());
        assert!(Page::parse(&page, "work", Status::Pending).is_none());
        let mut bad = page;
        bad["items"][0]["query"] = json!("leaked marker");
        assert!(Page::parse(&bad, "personal-synthetic", Status::Pending).is_none());
    }
    #[test]
    fn delete_confirmation_requires_clean_idle_review() {
        let (row, candidate) = reviewed_reservation_example();
        let mut state = State {
            selected: Some(row),
            candidate: Some(candidate),
            confirm_delete: true,
            ..Default::default()
        };
        assert!(state.can_confirm_delete());
        state.candidate.as_mut().unwrap().query.push_str(" changed");
        assert!(!state.can_confirm_delete());
        state.candidate.as_mut().unwrap().query.pop();
        assert!(state.can_confirm_delete());
        state.confirm_delete = false;
        assert!(!state.can_confirm_delete());
    }
    fn reviewed_reservation_example() -> (Row, Candidate) {
        let mut row = row_json();
        row["status"] = json!("reviewed");
        let row = Row::parse(&row).unwrap();
        let mut value = candidate_json();
        value["status"] = json!("reviewed");
        value["query"] = json!("Kde se vytváří rezervace?");
        value["documents"] = json!([
            {"document_id":"c".repeat(64),"path":"synthetic/reserve.py","text":"create reservation"},
            {"document_id":"d".repeat(64),"path":"synthetic/cancel.py","text":"cancel reservation"},
            {"document_id":"e".repeat(64),"path":"synthetic/invoice.py","text":"create invoice"}
        ]);
        value["review"] = json!({"query":"Kde se vytváří rezervace?", "judgments":{
            ("c".repeat(64)):"relevant", ("d".repeat(64)):"nonrelevant", ("e".repeat(64)):"unknown"
        }});
        let candidate = Candidate::parse(&value, &row).unwrap();
        (row, candidate)
    }

    #[test]
    fn dirty_retrieval_tray_exit_restores_window_and_keeps_review() {
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.locale = settings::Locale::English;
        let (row, mut candidate) = reviewed_reservation_example();
        candidate.query = "Where is the reservation cancelled?".into();
        app.retrieval_review.selected = Some(row);
        app.retrieval_review.candidate = Some(candidate);
        assert!(app.retrieval_review.dirty());
        let ctx = egui::Context::default();
        let out = crate::run_ui_frame(&ctx, egui::RawInput::default(), |_| {
            app.handle_tray_command(&ctx, crate::tray::TrayCommand::ExitDesktop);
        });
        let commands = &out.viewport_output[&egui::ViewportId::ROOT].commands;
        assert!(commands.contains(&egui::ViewportCommand::Visible(true)));
        assert!(commands.contains(&egui::ViewportCommand::Minimized(false)));
        assert!(commands.contains(&egui::ViewportCommand::Focus));
        assert!(!commands.contains(&egui::ViewportCommand::Close));
        assert!(app.retrieval_review.dirty() && !app.drafts.allow_close);
        assert_eq!(app.status, "Save or discard the review before leaving.");
    }

    #[test]
    fn reviewed_labels_cannot_complete_a_different_query() {
        let (_row, mut candidate) = reviewed_reservation_example();
        assert!(candidate.complete() && !candidate.dirty());
        candidate.query = "Kde se ruší rezervace?".into();
        assert!(candidate.dirty());
        assert!(
            !candidate.complete(),
            "old create-reservation labels must not save a changed cancel query"
        );
    }

    #[test]
    fn only_query_changes_clear_labels_and_new_payload_requires_every_judgment() {
        let (row, mut candidate) = reviewed_reservation_example();
        let old = candidate.label_args(&row, "personal-synthetic").unwrap();
        candidate.query = "  Kde se vytváří rezervace?  ".into();
        candidate.sync_query_judgments();
        assert!(candidate.complete() && !candidate.labels_reset_for_query);
        assert_eq!(
            candidate.label_args(&row, "personal-synthetic").unwrap()["judgments"],
            old["judgments"]
        );

        candidate.query = "Kde se ruší rezervace?".into();
        assert!(candidate.label_args(&row, "personal-synthetic").is_none());
        candidate.sync_query_judgments();
        assert!(candidate.judgments.is_empty() && candidate.labels_reset_for_query);
        candidate
            .judgments
            .insert("d".repeat(64), Judgment::Relevant);
        candidate
            .judgments
            .insert("c".repeat(64), Judgment::Nonrelevant);
        assert!(candidate.label_args(&row, "personal-synthetic").is_none());
        candidate
            .judgments
            .insert("e".repeat(64), Judgment::Unknown);
        let args = candidate.label_args(&row, "personal-synthetic").unwrap();
        assert_eq!(args["query_override"], "Kde se ruší rezervace?");
        assert_eq!(args["judgments"]["d".repeat(64)], "relevant");
        assert_eq!(args["judgments"]["c".repeat(64)], "nonrelevant");
        assert_eq!(args["judgments"]["e".repeat(64)], "unknown");
    }

    #[test]
    fn scope_or_view_switch_drops_detail_channel_and_edit_state() {
        let ctx = egui::Context::default();
        let row = Row::parse(&row_json()).unwrap();
        let mut state = State {
            key: Some((1, 2)),
            selected: Some(row.clone()),
            candidate: Candidate::parse(&candidate_json(), &row),
            ..Default::default()
        };
        state.candidate.as_mut().unwrap().query = "edited synthetic query".into();
        let (sender, receiver) = mpsc::channel();
        state.running = Some(Running {
            key: (1, 2),
            job: Job::Open(row),
            receiver,
        });
        egui::text_edit::TextEditState::default().store(&ctx, egui::Id::new(QUERY_ID));
        assert!(state.dirty());
        state.sync(Some((1, 3)), &ctx);
        assert!(state.candidate.is_none() && state.selected.is_none() && state.running.is_none());
        assert!(sender.send(Ok(candidate_json())).is_err());
        assert!(egui::TextEdit::load_state(&ctx, egui::Id::new(QUERY_ID)).is_none());
    }
    #[test]
    fn native_review_visibility_localized_without_generic_snapshot() {
        for (locale, width, heading, open, all_pending, project_label) in [
            (
                settings::Locale::English,
                950.0,
                "Review retrieval examples",
                "Open example 1",
                "All pending: 1",
                "personal-synthetic (1 to review)",
            ),
            (
                settings::Locale::Czech,
                420.0,
                "Kontrola příkladů vyhledávání",
                "Otevřít příklad 1",
                "Celkem ke kontrole: 1",
                "personal-synthetic (1 ke kontrole)",
            ),
        ] {
            let mut app = Desktop::new();
            app.auto_probe = false;
            app.locale = locale;
            (app.page, app.view) = view_destination(VIEW).unwrap();
            app.retrieval_review = State {
                key: Some((app.scope_id, app.view_id)),
                scopes: Scopes::parse(
                    &json!({"state":"ready","roots":["personal-synthetic"],"capture_enabled":false,
                        "pending_counts":{"total":1,"by_root":{"personal-synthetic":1}}}),
                ),
                root: "personal-synthetic".into(),
                page: Page::parse(&page_json(), "personal-synthetic", Status::Pending),
                ..Default::default()
            };
            let ctx = egui::Context::default();
            theme::install(&ctx);
            ctx.enable_accesskit();
            let mut render = |app: &mut Desktop| {
                let output = crate::run_ui_frame(
                    &ctx,
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(width, 1800.0),
                        )),
                        ..Default::default()
                    },
                    |ui| app.render_retrieval_review(ui, &ctx),
                );
                output
                    .shapes
                    .iter()
                    .filter_map(|s| match &s.shape {
                        egui::Shape::Text(t) => Some(t.galley.text()),
                        _ => None,
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            };
            let list = render(&mut app);
            assert!(list.contains(heading) && list.contains(open));
            assert!(list.contains(all_pending) && list.contains(project_label));
            assert!(!list.contains("synthetic private excerpt"));
            let row = Row::parse(&row_json()).unwrap();
            app.retrieval_review.candidate = Candidate::parse(&candidate_json(), &row);
            app.retrieval_review.selected = Some(row);
            let detail = render(&mut app);
            assert!(detail.contains("synthetic private excerpt A"));
            assert!(app.operations.is_empty() && app.pending.is_none() && app.snapshot.is_none());
        }
    }
}
