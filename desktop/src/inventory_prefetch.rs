//! Warm the first page of read-only inventories through the normal Hub bridge.

use super::*;

pub(super) const FRESH_FOR: Duration = Duration::from_secs(30);
const CHECK_CHANGES_EVERY: Duration = Duration::from_secs(2);
const MAX_PREFETCH_BYTES: usize = 2 * 1024 * 1024;
pub(super) const FIRST_TASK_PAGE: i64 = 25;
const PREFETCH_VIEWS: &[&str] = &["Run history", "Projects", "Tasks", "Search workspaces"];
const INVENTORY_FILES: [&str; 3] = ["preprocess.sqlite3", "rag.sqlite3", "agent_state.sqlite"];

type FileStamp = Option<(std::time::SystemTime, u64, Option<(u64, u64)>)>;

pub(super) fn changes_registered_projects(key: &str) -> bool {
    matches!(
        key,
        "mutation:project:\"register\""
            | "mutation:project:\"unregister\""
            | "mutation:global_preprocess:\"cleanup_deleted\""
    )
}

fn mark_projects_stale(view: &str, snapshot: &mut Value) {
    let Some(fields) = snapshot.as_object_mut() else {
        return;
    };
    if view == "Projects" {
        fields.insert("snapshot_stale".into(), Value::Bool(true));
        fields.insert("registry_invalidated".into(), Value::Bool(true));
    } else if view == "Overview" {
        let dependencies = fields
            .entry("dependency_status")
            .or_insert_with(|| json!({}));
        if let Some(dependencies) = dependencies.as_object_mut() {
            let preprocessing = dependencies
                .entry("preprocessing.status")
                .or_insert_with(|| json!({}));
            if let Some(preprocessing) = preprocessing.as_object_mut() {
                preprocessing.insert("stale".into(), Value::Bool(true));
            }
        }
    }
}
type CanonicalStamps = Option<
    Vec<(
        std::ffi::OsString,
        std::time::SystemTime,
        u64,
        Option<(u64, u64)>,
    )>,
>;

#[cfg(unix)]
fn file_identity(_path: &std::path::Path, metadata: &std::fs::Metadata) -> Option<(u64, u64)> {
    use std::os::unix::fs::MetadataExt;
    Some((metadata.dev(), metadata.ino()))
}

#[cfg(windows)]
fn file_identity(path: &std::path::Path, _metadata: &std::fs::Metadata) -> Option<(u64, u64)> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
    };

    let file = std::fs::File::open(path).ok()?;
    let mut information = std::mem::MaybeUninit::<BY_HANDLE_FILE_INFORMATION>::uninit();
    let success =
        unsafe { GetFileInformationByHandle(file.as_raw_handle(), information.as_mut_ptr()) };
    if success == 0 {
        return None;
    }
    let information = unsafe { information.assume_init() };
    let file_index =
        (u64::from(information.nFileIndexHigh) << 32) | u64::from(information.nFileIndexLow);
    (information.dwVolumeSerialNumber != 0 && file_index != 0)
        .then_some((u64::from(information.dwVolumeSerialNumber), file_index))
}

#[cfg(not(any(unix, windows)))]
fn file_identity(_path: &std::path::Path, metadata: &std::fs::Metadata) -> Option<(u64, u64)> {
    metadata
        .created()
        .ok()
        .and_then(|time| time.duration_since(std::time::SystemTime::UNIX_EPOCH).ok())
        .map(|time| (0, time.as_nanos() as u64))
}

fn has_unknown_file_identity(files: &[FileStamp]) -> bool {
    files
        .iter()
        .flatten()
        .any(|(_, _, identity)| identity.is_none())
}

fn has_unknown_task_identity(files: &CanonicalStamps) -> bool {
    files
        .as_ref()
        .is_some_and(|files| files.iter().any(|(_, _, _, identity)| identity.is_none()))
}

struct InventoryStamps {
    databases: [[FileStamp; 2]; 3],
    canonical_tasks: CanonicalStamps,
}

fn inventory_stamps(root: &std::path::Path, repo: Option<&std::path::Path>) -> InventoryStamps {
    let databases = INVENTORY_FILES.map(|name| {
        [root.join(name), root.join(format!("{name}-wal"))].map(|path| {
            let metadata = path.metadata().ok()?;
            Some((
                metadata.modified().ok()?,
                metadata.len(),
                file_identity(&path, &metadata),
            ))
        })
    });
    let canonical_tasks = repo.map_or(Some(Vec::new()), |repo| {
        let directory = repo.join(".local-ai-hub/agent-os/tasks");
        let entries = match std::fs::read_dir(directory) {
            Ok(entries) => entries,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Some(Vec::new()),
            Err(_) => return None,
        };
        let mut stamps = Vec::new();
        for entry in entries {
            let entry = entry.ok()?;
            if entry.path().extension().is_some_and(|ext| ext == "json") {
                let metadata = std::fs::symlink_metadata(entry.path()).ok()?;
                stamps.push((
                    entry.file_name(),
                    metadata.modified().ok()?,
                    metadata.len(),
                    file_identity(&entry.path(), &metadata),
                ));
            }
        }
        stamps.sort();
        Some(stamps)
    });
    InventoryStamps {
        databases,
        canonical_tasks,
    }
}

fn inventory_changed(view: &str, changed: &[bool; 3]) -> bool {
    match view {
        "Projects" | "Search workspaces" => changed[0] || changed[1],
        "Tasks" | "Run history" => changed[2],
        _ => false,
    }
}

#[derive(Default)]
pub(super) struct State {
    enabled: bool,
    generation: u64,
    attempted: Vec<&'static str>,
    pending_projects_refresh: Option<(u64, u64)>,
    ready: Vec<(InventoryRequest, Value, Instant, usize)>,
    running: Option<Running>,
    watch_initialized: bool,
    watch_root: Option<PathBuf>,
    watch_last_check: Option<Instant>,
    watch_observed: Option<InventoryStamps>,
    watch_read: Option<mpsc::Receiver<InventoryStamps>>,
    watch_refresh_pending: Option<&'static str>,
    registry_write_fence: Option<u64>,
    clear_registry_cache: bool,
    registry_read_at: Option<Instant>,
    registry_failure: Option<feedback::Failure>,
}

#[derive(PartialEq)]
pub(super) struct InventoryRequest {
    view: &'static str,
    pub(super) payload: Value,
}

struct Running {
    generation: u64,
    request: InventoryRequest,
    #[cfg(test)]
    started_at: Instant,
    receiver: mpsc::Receiver<Result<Value, String>>,
    adopted_view: Option<u64>,
}

impl State {
    pub(super) fn enable(&mut self) {
        self.enabled = true;
    }

    fn invalidate(&mut self) {
        self.generation = self.generation.wrapping_add(1);
        self.ready.clear();
    }

    pub(super) fn reset_scope(&mut self) {
        self.invalidate();
        self.registry_read_at = None;
        self.registry_failure = None;
        self.clear_registry_cache = true;
        self.attempted.clear();
        self.pending_projects_refresh = None;
        self.watch_initialized = false;
        self.watch_root = None;
        self.watch_last_check = None;
        self.watch_observed = None;
        self.watch_read = None;
        self.watch_refresh_pending = None;
    }

    fn take(&mut self, request: &InventoryRequest) -> Option<(Value, Instant)> {
        self.ready
            .retain(|(_, _, read_at, _)| read_at.elapsed() < FRESH_FOR);
        let index = self.ready.iter().position(|(key, ..)| key == request)?;
        let (_, value, read_at, _) = self.ready.remove(index);
        Some((value, read_at))
    }

    fn cache(&mut self, request: InventoryRequest, value: Value, read_at: Instant) {
        let Ok(bytes) = serde_json::to_vec(&value) else {
            return;
        };
        let size = bytes.len();
        if size > MAX_PREFETCH_BYTES {
            return;
        }
        self.ready
            .retain(|(key, _, time, _)| key != &request && time.elapsed() < FRESH_FOR);
        while self.ready.iter().map(|(_, _, _, size)| size).sum::<usize>() + size
            > MAX_PREFETCH_BYTES
        {
            self.ready.remove(0);
        }
        self.ready.push((request, value, read_at, size));
    }

}

pub(super) fn valid_inventory(view: &str, value: &Value) -> bool {
    if value["success"] == false || value["outcome_unknown"] == true {
        return false;
    }
    match view {
        "Projects" => {
            value["projects"].is_array()
                && value["registry_invalidated"] != true
                && ((value["desktop_read_source"] == "local_registry_hub_unavailable"
                    && value["snapshot_stale"] == true)
                    || (value["snapshot_stale"] != true
                        && !records::preprocessing_status_stale(value)))
        }
        "Search workspaces" => value["workspaces"].is_array(),
        "Tasks" | "Run history" => value["tasks"].is_array(),
        "Updates" => value["check"]["status"]
            .as_str()
            .is_some_and(|status| status != "checking"),
        _ => false,
    }
}

impl Desktop {
    pub(super) fn inventory_request(&self, view: &'static str, initial: bool) -> InventoryRequest {
        let payload = match view {
            "Updates" => request("update_status", json!({})),
            "Tasks" | "Run history" if !initial => self.task_inventory_request(),
            "Tasks" | "Run history" => {
                let mut args = json!({
                    "root":self.repo, "offset":0, "limit":FIRST_TASK_PAGE,
                    "status":"", "query":"", "include_counts":false
                });
                if view == "Run history" {
                    args["history"] = Value::Bool(true);
                }
                request("task_page", args)
            }
            _ => {
                let mut data =
                    view_request(view, &self.repo, if initial { "" } else { &self.entity });
                data["args"]["period"] = json!(self.metrics_period);
                if view == "Search workspaces" {
                    data = workspace_page_request(
                        data,
                        if initial {
                            0
                        } else {
                            self.workspace_page_offset
                        },
                        &self.filter,
                    );
                }
                data
            }
        };
        InventoryRequest { view, payload }
    }

    pub(super) fn read_after_navigation(&mut self, ctx: &egui::Context) {
        let view = self.current();
        if self.repo.trim().is_empty()
            && (global_scope::plan_view(view)
                || global_operations::kind(view).is_some()
                || global_tasks::catalog_view(view))
        {
            if !self.current_read_is_pending() {
                self.refresh(ctx);
            }
            return;
        }
        if needs_repository(view) && self.repo.is_empty() {
            return;
        }
        if view == "Overview"
            && self.snapshot_view == "Overview"
            && self
                .snapshot
                .as_ref()
                .is_some_and(|snapshot| snapshot["snapshot_warming"] == true)
            && self.can_edit_context()
            && !self.current_read_is_pending()
        {
            self.refresh(ctx);
            return;
        }
        if (PREFETCH_VIEWS.contains(&view) || view == "Updates")
            && (self.snapshot.is_none() || self.snapshot_view == view)
        {
            if self
                .inventory_loaded_at
                .is_some_and(|time| time.elapsed() < FRESH_FOR)
            {
                return;
            }
            let request = self.inventory_request(view, false);
            if let Some((value, read_at)) = self.inventory_prefetch.take(&request) {
                if self.snapshot.is_none()
                    || self.inventory_loaded_at.is_none_or(|last| read_at > last)
                {
                    self.show_prefetched_inventory(view, value, read_at);
                    return;
                }
            }
            if self.snapshot.is_some() {
                self.status = "Refreshing previously loaded data…".into();
            }
            self.refresh(ctx);
        } else if self.snapshot.is_none() {
            self.refresh(ctx);
        }
    }

    pub(super) fn dispatch_reconnect_inventory_refresh(&mut self, ctx: &egui::Context) {
        if !self.reconnect_refresh_due || self.busy.is_some() || self.pending.is_some() {
            return;
        }
        self.reconnect_refresh_due = false;
        let view = self.current();
        if PREFETCH_VIEWS.contains(&view)
            || (self.repo.trim().is_empty()
                && (global_scope::plan_view(view) || global_operations::kind(view).is_some()))
        {
            if !self.current_read_is_pending() {
                self.refresh(ctx);
            }
        }
    }

    pub(super) fn invalidate_inventory_reads(&mut self) {
        self.inventory_prefetch.invalidate();
        self.inventory_loaded_at = None;
        for (_, _, cached) in &mut self.view_cache {
            cached.inventory_loaded_at = None;
        }
    }

    pub(super) fn invalidate_project_registry(&mut self) {
        self.invalidate_inventory_reads();
        let state = &mut self.inventory_prefetch;
        // A read already dispatched when this write retires may contain the old registry.
        state.registry_write_fence = Some(self.next_request_id);
        state.clear_registry_cache = true;
        state.registry_failure = None;
        state.attempted.retain(|view| *view != "Projects");
        if let Some(snapshot) = &mut self.snapshot {
            mark_projects_stale(&self.snapshot_view, snapshot);
        }
        for (_, _, cached) in &mut self.view_cache {
            if let Some(snapshot) = &mut cached.snapshot {
                mark_projects_stale(&cached.snapshot_view, snapshot);
            }
        }
    }

    pub(super) fn can_seed_registry_from_overview(&self) -> bool {
        // After a local membership change, only the Projects inventory may
        // repopulate the chooser. A later Overview read may return a cached list.
        self.inventory_prefetch.registry_write_fence.is_none()
    }

    pub(super) fn fence_project_registry_read(
        &self,
        view: &str,
        request_id: u64,
        value: &mut Value,
    ) {
        let overtaken = self
            .inventory_prefetch
            .registry_write_fence
            .is_some_and(|fence| request_id <= fence);
        if overtaken
            || self
                .operations
                .iter()
                .any(|op| changes_registered_projects(&op.key))
        {
            mark_projects_stale(view, value);
        }
    }

    pub(super) fn configure_inventory_watch(&mut self, probe: &Value) {
        let Some(root) = probe["inventory_state_dir"]
            .as_str()
            .map(PathBuf::from)
            .filter(|path| path.is_absolute())
        else {
            return;
        };
        let state = &mut self.inventory_prefetch;
        state.watch_initialized = true;
        if state.watch_root.as_ref() != Some(&root) {
            state.watch_root = Some(root);
            state.watch_read = None;
            state.watch_observed = None;
            state.watch_last_check = None;
        }
    }

    fn observe_inventory_changes(&mut self, stamps: InventoryStamps) {
        let view = self.current();
        let view_id = self.view_id;
        let state = &mut self.inventory_prefetch;
        let previous = state.watch_observed.replace(stamps);
        let current = state.watch_observed.as_ref().unwrap();
        let mut changed = previous.as_ref().map_or([true; 3], |previous| {
            std::array::from_fn(|index| {
                previous.databases.get(index) != current.databases.get(index)
                    || previous
                        .databases
                        .get(index)
                        .is_some_and(|files| has_unknown_file_identity(files))
                    || current
                        .databases
                        .get(index)
                        .is_some_and(|files| has_unknown_file_identity(files))
            })
        });
        changed[2] |= current.canonical_tasks.is_none()
            || previous.as_ref().is_some_and(|previous| {
                previous.canonical_tasks != current.canonical_tasks
                    || has_unknown_task_identity(&previous.canonical_tasks)
            })
            || has_unknown_task_identity(&current.canonical_tasks);
        if !changed.iter().any(|changed| *changed) {
            return;
        }
        state
            .ready
            .retain(|(request, ..)| !inventory_changed(request.view, &changed));
        state
            .attempted
            .retain(|view| !inventory_changed(view, &changed));
        if let Some(read) = state.running.as_ref() {
            if inventory_changed(read.request.view, &changed) {
                state.generation = state.generation.wrapping_add(1);
                if read.adopted_view == Some(view_id) && read.request.view == view {
                    state.watch_refresh_pending = Some(view);
                }
            }
        }
        for (_, name, cached) in &mut self.view_cache {
            if inventory_changed(name, &changed) {
                cached.inventory_loaded_at = None;
            }
        }
        if self.snapshot_view == view && inventory_changed(view, &changed) {
            self.inventory_loaded_at = None;
            self.inventory_prefetch.watch_refresh_pending = Some(view);
        }
        if previous.is_none()
            && inventory_changed(view, &changed)
            && self
                .operations
                .iter()
                .any(|operation| !operation.mutating && operation.label == view)
        {
            self.inventory_prefetch.watch_refresh_pending = Some(view);
        }
    }

    pub(super) fn watch_inventory_changes(&mut self, ctx: &egui::Context) {
        let state = &mut self.inventory_prefetch;
        if !state.enabled || self.service != Some(true) {
            return;
        }
        if !state.watch_initialized && self.operations.is_empty() {
            state.watch_initialized = true;
            self.submit(
                ctx,
                "Check service".into(),
                request("probe", json!({"inventory_watch":true})),
            );
            return;
        }
        if let Some(read) = &state.watch_read {
            match read.try_recv() {
                Ok(stamps) => {
                    state.watch_read = None;
                    self.observe_inventory_changes(stamps);
                }
                Err(mpsc::TryRecvError::Disconnected) => state.watch_read = None,
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        let state = &mut self.inventory_prefetch;
        if state.watch_refresh_pending.is_some()
            && self.operations.is_empty()
            && self.can_edit_context()
        {
            let changed_view = self.inventory_prefetch.watch_refresh_pending.take();
            if (self.snapshot.is_none() || self.snapshot_view == self.current())
                && changed_view == Some(self.current())
            {
                self.status = "Refreshing changed data…".into();
                self.refresh(ctx);
            }
        }
        let state = &mut self.inventory_prefetch;
        let Some(root) = state.watch_root.as_ref() else {
            return;
        };
        if state.watch_read.is_some() {
            return;
        }
        if let Some(remaining) = state
            .watch_last_check
            .and_then(|last| CHECK_CHANGES_EVERY.checked_sub(last.elapsed()))
        {
            ctx.request_repaint_after(remaining);
            return;
        }
        let root = root.clone();
        let repo = (!self.repo.is_empty()).then(|| PathBuf::from(&self.repo));
        let (sender, receiver) = mpsc::channel();
        state.watch_read = Some(receiver);
        state.watch_last_check = Some(Instant::now());
        let ctx = ctx.clone();
        thread::spawn(move || {
            let _ = sender.send(inventory_stamps(&root, repo.as_deref()));
            ctx.request_repaint();
        });
    }

    pub(super) fn adopt_inventory_prefetch(&mut self, payload: &Value) -> bool {
        let view = self.current();
        let state = &mut self.inventory_prefetch;
        if let Some(running) = state.running.as_mut().filter(|running| {
            running.generation == state.generation
                && running.request.view == view
                && running.request.payload == *payload
        }) {
            running.adopted_view = Some(self.view_id);
            self.status = "Loading prepared inventory…".into();
            return true;
        }
        false
    }

    pub(super) fn inventory_prefetch_pending(&self) -> bool {
        let state = &self.inventory_prefetch;
        state.running.as_ref().is_some_and(|running| {
            running.generation == state.generation && running.adopted_view == Some(self.view_id)
        })
    }

    pub(super) fn home_projects_inventory<'a>(
        &'a self,
    ) -> Option<(&'a Value, Duration)> {
        self.home_projects_snapshot().map(|(value, read_at)| (value, read_at.elapsed()))
    }

    fn home_projects_snapshot<'a>(&'a self) -> Option<(&'a Value, Instant)> {
        let mut best: Option<(&Value, Instant, (bool, Duration))> = None;
        let mut consider = |value: &'a Value, read_at: Instant| {
            let age = read_at.elapsed();
            let score = (
                age >= FRESH_FOR
                    || value["stale"] == true
                    || value["snapshot_stale"] == true
                    || records::preprocessing_status_stale(value),
                age,
            );
            if best
                .as_ref()
                .is_none_or(|(_, _, best_score)| score < *best_score)
            {
                best = Some((value, read_at, score));
            }
        };
        if self.snapshot_view == "Projects" {
            if let (Some(value), Some(read_at)) = (&self.snapshot, self.inventory_loaded_at) {
                if valid_inventory("Projects", value) {
                    consider(value, read_at);
                }
            }
        }
        for (_, _, cached) in self.view_cache.iter().filter(|(scope, view, cached)| {
            *scope == self.scope_id
                && view == "Projects"
                && cached.snapshot_view == "Projects"
                && cached
                    .snapshot
                    .as_ref()
                    .is_some_and(|value| valid_inventory("Projects", value))
                && cached.inventory_loaded_at.is_some()
        }) {
            if let (Some(value), Some(read_at)) =
                (cached.snapshot.as_ref(), cached.inventory_loaded_at)
            {
                consider(value, read_at);
            }
        }
        let request = self.inventory_request("Projects", true);
        for (_, value, read_at, _) in self.inventory_prefetch.ready.iter().filter(
            |(key, value, _, _)| key == &request && valid_inventory("Projects", value),
        ) {
            consider(value, *read_at);
        }
        best.map(|(value, read_at, _)| (value, read_at))
    }

    pub(super) fn home_projects_pending(&self) -> bool {
        let state = &self.inventory_prefetch;
        state.running.as_ref().is_some_and(|running| {
            running.generation == state.generation
                && running.request == self.inventory_request("Projects", true)
        })
    }

    pub(super) fn projects_inventory_pending(&self) -> bool {
        self.home_projects_pending()
            || self.inventory_prefetch.pending_projects_refresh
                == Some((self.scope_id, self.view_id))
            || self
                .operations
                .iter()
                .any(|operation| operation.label == "Projects")
    }

    pub(super) fn request_projects_inventory(&mut self, ctx: &egui::Context) {
        if self.projects_inventory_pending()
            || !self.inventory_prefetch.enabled
            || !self.can_edit_context()
        {
            return;
        }
        self.inventory_prefetch.attempted.retain(|view| *view != "Projects");
        self.inventory_prefetch.pending_projects_refresh = Some((self.scope_id, self.view_id));
        self.start_requested_projects_inventory(ctx);
    }

    pub(super) fn project_registry_failure(&self) -> Option<&feedback::Failure> {
        self.inventory_prefetch.registry_failure.as_ref()
    }

    pub(super) fn cancel_requested_projects_inventory(&mut self) {
        if self.inventory_prefetch.pending_projects_refresh == Some((self.scope_id, self.view_id)) {
            self.inventory_prefetch.pending_projects_refresh = None;
        }
    }

    pub(super) fn start_requested_projects_inventory(&mut self, ctx: &egui::Context) {
        let Some((scope_id, view_id)) = self.inventory_prefetch.pending_projects_refresh else {
            return;
        };
        if scope_id != self.scope_id || view_id != self.view_id {
            self.inventory_prefetch.pending_projects_refresh = None;
            return;
        }
        if !self.inventory_prefetch.enabled
            || self.inventory_prefetch.running.is_some()
            || !self.operations.is_empty()
            || !self.can_edit_context()
        {
            return;
        }
        let request = self.inventory_request("Projects", true);
        let install = self.install.clone();
        let payload = request.payload.clone();
        let (sender, receiver) = mpsc::channel();
        self.inventory_prefetch.pending_projects_refresh = None;
        if !self.inventory_prefetch.attempted.contains(&"Projects") {
            self.inventory_prefetch.attempted.push("Projects");
        }
        self.inventory_prefetch.running = Some(Running {
            generation: self.inventory_prefetch.generation,
            request,
            #[cfg(test)]
            started_at: Instant::now(),
            receiver,
            adopted_view: None,
        });
        let ctx = ctx.clone();
        thread::spawn(move || {
            let _ = sender.send(install.call(&payload, |_| {}));
            ctx.request_repaint();
        });
    }

    fn show_prefetched_inventory(&mut self, view: &str, value: Value, read_at: Instant) {
        self.rows.clear();
        self.detail = None;
        self.record_detail = None;
        flatten(&value, "", 0, &mut self.rows);
        self.snapshot = Some(value);
        self.snapshot_view = view.into();
        self.inventory_loaded_at = Some(read_at);
        self.response_error = None;
        self.refilter();
        self.status = "Inventory loaded.".into();
    }

    pub(super) fn adopt_ready_project_registry(&mut self, ctx: &egui::Context) {
        let registry_id = egui::Id::unique("registered_project_inventory");
        if std::mem::take(&mut self.inventory_prefetch.clear_registry_cache) {
            self.inventory_prefetch.registry_read_at = None;
            ctx.data_mut(|data| {
                data.remove::<Vec<Value>>(registry_id);
            });
        }
        if !self.shell.project_open
            || self.shell.project_folder_mode
        {
            return;
        }

        if let Some((value, read_at)) = self.home_projects_snapshot().filter(|(value, read_at)| {
            read_at.elapsed() < FRESH_FOR
                && (!records::preprocessing_status_stale(value)
                    || value["desktop_read_source"] == "local_registry_hub_unavailable")
        }) {
            if self.inventory_prefetch.registry_read_at.is_some_and(|previous|
                read_at <= previous)
            {
                return;
            }
            if let Some(projects) = value["projects"].as_array() {
                ctx.data_mut(|data| data.insert_temp(registry_id, projects.clone()));
                self.inventory_prefetch.registry_read_at = Some(read_at);
            }
        }
    }

    pub(super) fn prefetch_inventory_when_idle(&mut self, ctx: &egui::Context) {
        self.adopt_ready_project_registry(ctx);
        let registry_id = egui::Id::unique("registered_project_inventory");
        let chooser_needs_projects = self.shell.project_open
            && !self.shell.project_folder_mode
            && ctx.data(|data| data.get_temp::<Vec<Value>>(registry_id).is_none());
        let state = &self.inventory_prefetch;
        if !state.enabled
            || state.running.is_some()
            || (state.watch_root.is_some() && state.watch_observed.is_none())
            || self.service != Some(true)
            || !self.operations.is_empty()
            || !self.can_edit_context()
        {
            return;
        }
        let eligible = |view: &&str| {
            (*view != self.current() || (*view == "Projects" && chooser_needs_projects))
                && !state.attempted.contains(view)
                && (!needs_repository(view) || !self.repo.is_empty())
                && !self.view_cache.iter().any(|(scope, name, cached)| {
                    *scope == self.scope_id
                        && name == view
                        && cached
                            .inventory_loaded_at
                            .is_some_and(|time| time.elapsed() < FRESH_FOR)
                })
        };
        let prioritize_projects = (chooser_needs_projects
            || (self.current() == "Overview" && self.repo.is_empty())
            // Transfers needs one fresh aggregate inventory to offer the
            // same project choice as the old bundle table. This is one
            // existing Projects read, never one request per project root.
            || self.current() == "Project and diagnostics archives")
            && eligible(&"Projects");
        let candidate = if prioritize_projects {
            Some("Projects")
        } else {
            PREFETCH_VIEWS.iter().copied().find(eligible)
        };
        let Some(view) = candidate else {
            return;
        };
        let request = self.inventory_request(view, true);
        let install = self.install.clone();
        let payload = request.payload.clone();
        let (sender, receiver) = mpsc::channel();
        let ctx = ctx.clone();
        if !self.inventory_prefetch.attempted.contains(&view) {
            self.inventory_prefetch.attempted.push(view);
        }
        self.inventory_prefetch.running = Some(Running {
            generation: self.inventory_prefetch.generation,
            request,
            #[cfg(test)]
            started_at: Instant::now(),
            receiver,
            adopted_view: None,
        });
        thread::spawn(move || {
            let _ = sender.send(install.call(&payload, |_| {}));
            ctx.request_repaint();
        });
    }

    pub(super) fn receive_inventory_prefetch(&mut self) {
        let state = &mut self.inventory_prefetch;
        let Some(running) = state.running.as_ref() else {
            return;
        };
        let result = match running.receiver.try_recv() {
            Ok(result) => result,
            Err(mpsc::TryRecvError::Empty) => return,
            Err(mpsc::TryRecvError::Disconnected) => {
                Err("Hub adapter stopped during the inventory read.".into())
            }
        };
        let running = state.running.take().expect("inventory read was in flight");
        if running.generation != state.generation {
            return;
        }
        let view = running.request.view;
        let selected = running.adopted_view == Some(self.view_id)
            && self.current() == view
            && self.inventory_request(view, false) == running.request;
        let result = result.and_then(|value| {
            valid_inventory(view, &value)
                .then_some(value)
                .ok_or_else(|| "Hub returned an incomplete inventory.".to_owned())
        });
        if view == "Projects" {
            self.inventory_prefetch.registry_failure = result.as_ref().err().map(|error| feedback::Failure::new(view, error));
        }
        match result {
            Ok(value) if selected => self.show_prefetched_inventory(view, value, Instant::now()),
            Ok(value) => self
                .inventory_prefetch
                .cache(running.request, value, Instant::now()),
            Err(error) if selected => {
                let failure = feedback::Failure::new(view, &error);
                self.status = failure.status();
                self.response_error = Some(failure);
            }
            Err(_) => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::SystemTime;

    #[test]
    fn rootless_operation_navigation_dispatches_inventory() {
        for view in ["Async jobs", "Work orders", "Agent swarms"] {
            let mut app = Desktop::ready_for_test();
            app.repo.clear();
            app.service = Some(true);
            (app.page, app.view) = view_destination(view).unwrap();
            app.read_after_navigation(&egui::Context::default());
            assert_eq!(app.global_operation_kind, global_operations::kind(view).unwrap());
            assert_eq!(app.operations.len(), 1, "{view} must load without a project");
            assert_eq!(app.operations[0].label, view);
        }
    }

    #[test]
    fn run_history_is_the_first_background_inventory() {
        assert_eq!(PREFETCH_VIEWS[0], "Run history");
        assert_eq!(PREFETCH_VIEWS[1], "Projects");
    }

    #[test]
    #[ignore = "requires a running Hub and LOCAL_AI_DESKTOP_MEASURE_ROOT"]
    fn measure_live_first_tasks_page() {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let mut app = Desktop::new();
        app.repo = std::env::var("LOCAL_AI_DESKTOP_MEASURE_ROOT").expect("explicit test project");
        app.service = Some(true);
        app.auto_probe = false;
        app.inventory_prefetch.enable();
        app.inventory_prefetch.watch_initialized = true;
        (app.page, app.view) = view_destination("Projects").unwrap();
        let request = app.inventory_request("Tasks", true);
        let started = Instant::now();
        loop {
            app.receive_inventory_prefetch();
            if app.inventory_prefetch.ready.iter().any(|(key, ..)| key == &request) {
                break;
            }
            assert!(started.elapsed() < Duration::from_secs(30), "Tasks not prepared");
            app.prefetch_inventory_when_idle(&ctx);
            thread::sleep(Duration::from_millis(8));
        }
        let prepared = started.elapsed();
        let before = app.next_request_id;
        let shown = Instant::now();
        let (page, view) = view_destination("Tasks").unwrap();
        assert!(app.navigate(page, view));
        app.read_after_navigation(&ctx);
        let _ = crate::run_ui_frame(&ctx, egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1200., 760.))),
            ..Default::default()
        }, |ui| app.render_ui(ui));
        let display = shown.elapsed();
        assert_eq!(app.snapshot_view, "Tasks");
        let rows = app.snapshot.as_ref().unwrap()["tasks"].as_array().unwrap().len();
        assert!(rows <= FIRST_TASK_PAGE as usize);
        assert_eq!(before, app.next_request_id, "Opening Tasks dispatched a second request");
        eprintln!("Tasks prepared in {prepared:?}, first frame {display:?}, {rows} rows, no new request");
    }

    #[test]
    fn first_task_navigation_consumes_the_exact_prefetched_page() {
        let mut app = Desktop::ready_for_test();
        app.repo = "/repo".into();
        let request = app.inventory_request("Tasks", true);
        assert_eq!(request.payload["args"]["limit"], 25);
        let page = json!({"success":true,"tasks":[{"task_id":"task-a"}],"has_more":true});
        app.inventory_prefetch.cache(request, page.clone(), Instant::now());
        (app.page, app.view) = view_destination("Tasks").unwrap();
        app.read_after_navigation(&egui::Context::default());
        assert_eq!(app.snapshot.as_ref(), Some(&page));
        assert!(app.operations.is_empty());
        assert!(app.inventory_prefetch.ready.is_empty());
        app.task_query = "different".into();
        assert_ne!(app.inventory_request("Tasks", true).payload, app.task_inventory_request());
    }

    struct LiveFailureDiagnostics<'a> {
        reason: &'a str,
        status: &'a str,
        elapsed: Duration,
        prefetch_wait: Duration,
        prefetch_in_flight: Option<Duration>,
        prefetch_completed: bool,
        first_display: Option<Duration>,
        cpu_time: Duration,
        max_render_frame: Duration,
        current_rss: u64,
        peak_rss: u64,
        background_requests: usize,
        first_navigation_requests: Option<u64>,
    }

    fn format_live_failure_diagnostics(d: LiveFailureDiagnostics<'_>) -> String {
        format!(
            "desktop run history measurement failed: {}; Hub status: {}; elapsed {:?}; prefetch-start wait {:?}; prefetch in-flight {}; first display {}; test-process CPU {:?}; maximum render-frame duration {:?}; current sampled test-process RSS {} bytes; peak sampled test-process RSS {} bytes; {} background inventory requests; {}",
            d.reason,
            d.status,
            d.elapsed,
            d.prefetch_wait,
            d.prefetch_in_flight.map_or_else(
                || {
                    if d.prefetch_completed {
                        "completed before observation; launch-to-prefetch unavailable".to_owned()
                    } else {
                        "not started".to_owned()
                    }
                },
                |duration| format!("{duration:?}"),
            ),
            d.first_display
                .map_or_else(|| "not reached".to_owned(), |duration| format!("{duration:?}")),
            d.cpu_time,
            d.max_render_frame,
            d.current_rss,
            d.peak_rss,
            d.background_requests,
            d.first_navigation_requests.map_or_else(
                || "first navigation not reached".to_owned(),
                |count| format!("{count} first-navigation requests"),
            ),
        )
    }

    #[derive(Clone, Copy, Debug, PartialEq)]
    enum ObservedPrefetch {
        Running(Instant),
        Completed,
    }

    fn observed_prefetch(state: &State, request: &InventoryRequest) -> Option<ObservedPrefetch> {
        state
            .running
            .as_ref()
            .filter(|running| running.request == *request)
            .map(|running| ObservedPrefetch::Running(running.started_at))
            .or_else(|| {
                state
                    .ready
                    .iter()
                    .any(|(ready_request, _, read_at, _)| {
                        ready_request == request && read_at.elapsed() < FRESH_FOR
                    })
                    .then_some(ObservedPrefetch::Completed)
            })
    }

    #[test]
    fn live_benchmark_accepts_prefetch_that_completed_before_observation() {
        let mut state = State::default();
        let request = InventoryRequest {
            view: "Run history",
            payload: json!({"history": true}),
        };
        state.cache(
            InventoryRequest {
                view: "Run history",
                payload: json!({"history": true}),
            },
            json!({"tasks": [{"id": "run-1"}]}),
            Instant::now(),
        );

        assert_eq!(
            observed_prefetch(&state, &request),
            Some(ObservedPrefetch::Completed)
        );
    }

    #[test]
    fn process_resource_metrics_return_samples() {
        let cpu_before = process_cpu_time();
        assert!(resident_memory_bytes() > 0);
        assert!(process_cpu_time() >= cpu_before);
    }

    fn process_cpu_time() -> Duration {
        #[cfg(unix)]
        {
            let mut time = std::mem::MaybeUninit::<libc::timespec>::uninit();
            assert_eq!(
                unsafe { libc::clock_gettime(libc::CLOCK_PROCESS_CPUTIME_ID, time.as_mut_ptr()) },
                0
            );
            let time = unsafe { time.assume_init() };
            Duration::new(time.tv_sec as u64, time.tv_nsec as u32)
        }
        #[cfg(windows)]
        {
            use windows_sys::Win32::{
                Foundation::FILETIME,
                System::Threading::{GetCurrentProcess, GetProcessTimes},
            };
            let mut user = FILETIME::default();
            let mut kernel = FILETIME::default();
            let mut created = FILETIME::default();
            let mut exited = FILETIME::default();
            assert_ne!(
                unsafe {
                    GetProcessTimes(
                        GetCurrentProcess(),
                        &mut created,
                        &mut exited,
                        &mut kernel,
                        &mut user,
                    )
                },
                0
            );
            let ticks = |time: FILETIME| {
                (u64::from(time.dwHighDateTime) << 32) | u64::from(time.dwLowDateTime)
            };
            Duration::from_nanos((ticks(user) + ticks(kernel)) * 100)
        }
    }

    #[cfg(target_os = "linux")]
    fn resident_memory_bytes() -> u64 {
        let statm = std::fs::read_to_string("/proc/self/statm").expect("read process RSS");
        let resident_pages: u64 = statm.split_whitespace().nth(1).unwrap().parse().unwrap();
        resident_pages * unsafe { libc::sysconf(libc::_SC_PAGESIZE) } as u64
    }

    #[cfg(target_os = "macos")]
    fn resident_memory_bytes() -> u64 {
        let mut info = std::mem::MaybeUninit::<libc::mach_task_basic_info>::uninit();
        let mut count = (std::mem::size_of::<libc::mach_task_basic_info>()
            / std::mem::size_of::<libc::natural_t>())
            as libc::mach_msg_type_number_t;
        let result = unsafe {
            libc::task_info(
                mach2::traps::mach_task_self(),
                libc::MACH_TASK_BASIC_INFO,
                info.as_mut_ptr().cast(),
                &mut count,
            )
        };
        assert_eq!(result, 0, "read process RSS via task_info");
        unsafe { info.assume_init() }.resident_size
    }

    #[cfg(windows)]
    fn resident_memory_bytes() -> u64 {
        use windows_sys::Win32::System::{
            ProcessStatus::{GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS},
            Threading::GetCurrentProcess,
        };
        let mut counters = PROCESS_MEMORY_COUNTERS {
            cb: std::mem::size_of::<PROCESS_MEMORY_COUNTERS>() as u32,
            ..Default::default()
        };
        let size = counters.cb;
        assert_ne!(
            unsafe { GetProcessMemoryInfo(GetCurrentProcess(), &mut counters, size) },
            0
        );
        counters.WorkingSetSize as u64
    }

    struct TestDir(std::path::PathBuf);

    impl TestDir {
        fn new(prefix: &str) -> Self {
            let unique = SystemTime::now()
                .duration_since(SystemTime::UNIX_EPOCH)
                .unwrap()
                .as_nanos();
            let path =
                std::env::temp_dir().join(format!("{prefix}-{}-{unique}", std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }

        fn path(&self) -> &std::path::Path {
            &self.0
        }
    }

    impl Drop for TestDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn stale_project_registry_is_not_cached() {
        assert!(valid_inventory(
            "Projects",
            &json!({"projects": [], "snapshot_stale": false}),
        ));
        assert!(!valid_inventory(
            "Projects",
            &json!({"projects": [], "snapshot_stale": true}),
        ));
        assert!(valid_inventory("Projects", &json!({
            "projects": [], "snapshot_stale": true,
            "desktop_read_source": "local_registry_hub_unavailable"
        })));
        let mut offline = json!({"projects": [], "snapshot_stale": true,
            "desktop_read_source": "local_registry_hub_unavailable"});
        mark_projects_stale("Projects", &mut offline);
        assert!(!valid_inventory("Projects", &offline));
    }

    fn projects(app: &mut Desktop, ctx: &egui::Context) {
        let (page, view) = view_destination("Projects").unwrap();
        app.open_destination(ctx, page, view);
    }

    fn pending_projects(app: &mut Desktop) -> mpsc::Sender<Result<Value, String>> {
        let (sender, receiver) = mpsc::channel();
        app.inventory_prefetch.running = Some(Running {
            generation: app.inventory_prefetch.generation,
            request: app.inventory_request("Projects", true),
            #[cfg(test)]
            started_at: Instant::now(),
            receiver,
            adopted_view: None,
        });
        sender
    }

    #[test]
    fn warm_navigation_displays_the_inventory_without_a_new_adapter() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.installation_open = false;
        let key = app.inventory_request("Projects", true);
        let data = json!({"projects": [{"root": "/one"}]});
        app.inventory_prefetch
            .cache(key, data.clone(), Instant::now());

        projects(&mut app, &ctx);
        assert_eq!(app.snapshot.as_ref(), Some(&data));
        assert!(app.operations.is_empty());

        app.navigate(0, 0);
        projects(&mut app, &ctx);
        assert_eq!(app.snapshot.as_ref(), Some(&data));
        assert!(app.operations.is_empty());
    }

    #[test]
    fn returning_to_warming_overview_reads_once_without_replacing_the_snapshot() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.installation_open = false;
        app.auto_probe = false;
        app.repo = "/selected/project".into();
        let (page, view) = view_destination("Overview").unwrap();
        assert!(app.navigate(page, view));
        let warming = json!({
            "success": true,
            "hub_online": true,
            "snapshot_warming": true,
        });
        app.snapshot = Some(warming.clone());
        app.snapshot_view = "Overview".into();

        app.read_after_navigation(&ctx);

        assert_eq!(app.snapshot.as_ref(), Some(&warming));
        assert_eq!(app.operations.len(), 1);
        assert_eq!(app.operations[0].label, "Overview");
        assert_eq!(
            app.operations[0].key,
            request_operation_key(&app.current_read_request()).0
        );

        app.read_after_navigation(&ctx);
        assert_eq!(app.operations.len(), 1, "a pending Overview read is not duplicated");
    }

    #[test]
    fn navigation_joins_the_running_prefetch_and_ignores_a_previous_scope() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.installation_open = false;
        let sender = pending_projects(&mut app);
        projects(&mut app, &ctx);
        assert!(app.current_read_is_pending());
        assert!(app.operations.is_empty());
        let data = json!({"projects": [{"root": "/one"}]});
        sender.send(Ok(data.clone())).unwrap();
        app.receive_inventory_prefetch();
        assert_eq!(app.snapshot.as_ref(), Some(&data));

        let sender = pending_projects(&mut app);
        app.reset_scope();
        sender.send(Ok(data)).unwrap();
        app.receive_inventory_prefetch();
        assert!(app.snapshot.is_none() && app.inventory_prefetch.ready.is_empty());
    }

    #[test]
    fn project_inventory_completion_is_adopted_into_picker_cache_without_focus() {
        let ctx = egui::Context::default();
        let _ = crate::run_ui_frame(
            &ctx,
            egui::RawInput {
                focused: false,
                ..Default::default()
            },
            |_| {},
        );
        assert!(!ctx.input(|input| input.focused));
        let mut app = Desktop::new();
        (app.page, app.view) = view_destination("Requests").unwrap();
        app.shell.project_open = true;
        let sender = pending_projects(&mut app);
        let data = json!({"projects": [{"root": "/repo/shared", "project": "Shared"}]});

        sender.send(Ok(data.clone())).unwrap();
        app.receive_inventory_prefetch();
        app.adopt_ready_project_registry(&ctx);

        let cached = ctx.data(|data| {
            data.get_temp::<Vec<Value>>(egui::Id::unique("registered_project_inventory"))
        });
        assert_eq!(cached, Some(data["projects"].as_array().unwrap().clone()));
        assert_eq!(app.current(), "Requests");

        let sender = pending_projects(&mut app);
        let updated = json!({"projects": [{"root": "/repo/new", "project": "New"}]});
        sender.send(Ok(updated.clone())).unwrap();
        app.receive_inventory_prefetch();
        app.adopt_ready_project_registry(&ctx);
        let cached = ctx.data(|data| {
            data.get_temp::<Vec<Value>>(egui::Id::unique("registered_project_inventory"))
        });
        assert_eq!(cached, Some(updated["projects"].as_array().unwrap().clone()));
    }

    #[test]
    fn project_picker_reports_failed_refresh_without_discarding_last_list() {
        let ctx = egui::Context::default();
        let mut app = Desktop::new();
        app.shell.project_open = true;
        let sender = pending_projects(&mut app);
        let data = json!({"projects": [{"root": "/repo/one"}]});
        sender.send(Ok(data.clone())).unwrap();
        app.receive_inventory_prefetch();
        app.adopt_ready_project_registry(&ctx);

        let sender = pending_projects(&mut app);
        sender.send(Err("Hub unavailable".into())).unwrap();
        app.receive_inventory_prefetch();
        assert!(app.project_registry_failure().unwrap().detail().contains("Hub unavailable"));
        let cached = ctx.data(|data| data.get_temp::<Vec<Value>>(
            egui::Id::unique("registered_project_inventory")));
        assert_eq!(cached, Some(data["projects"].as_array().unwrap().clone()));

        let sender = pending_projects(&mut app);
        sender.send(Ok(data)).unwrap();
        app.receive_inventory_prefetch();
        assert!(app.project_registry_failure().is_none());
    }

    #[test]
    fn prefetch_respects_page_identity_and_expires() {
        let mut app = Desktop::new();
        let key = app.inventory_request("Search workspaces", true);
        let value = json!({"workspaces": [{"root": "/one"}]});
        app.inventory_prefetch
            .cache(key, value.clone(), Instant::now());
        app.workspace_page_offset = 100;
        let other_page = app.inventory_request("Search workspaces", false);
        assert!(app.inventory_prefetch.take(&other_page).is_none());

        let key = app.inventory_request("Search workspaces", true);
        assert!(app.inventory_prefetch.take(&key).is_some());
        let key = app.inventory_request("Search workspaces", true);
        app.inventory_prefetch
            .cache(key, value, Instant::now() - FRESH_FOR);
        let key = app.inventory_request("Search workspaces", true);
        assert!(app.inventory_prefetch.take(&key).is_none());
    }

    #[test]
    fn replacing_a_database_with_same_size_and_mtime_invalidates_it() {
        let root = TestDir::new("hub-inventory-stamps");
        let root = root.path();
        let path = root.join("preprocess.sqlite3");
        let replacement = root.join("replacement.sqlite3");
        let modified = SystemTime::UNIX_EPOCH + Duration::from_secs(1_700_000_000);

        std::fs::write(&path, b"first").unwrap();
        std::fs::OpenOptions::new()
            .write(true)
            .open(&path)
            .unwrap()
            .set_times(std::fs::FileTimes::new().set_modified(modified))
            .unwrap();
        let before = inventory_stamps(root, None);

        thread::sleep(Duration::from_millis(2));
        std::fs::write(&replacement, b"other").unwrap();
        std::fs::OpenOptions::new()
            .write(true)
            .open(&replacement)
            .unwrap()
            .set_times(std::fs::FileTimes::new().set_modified(modified))
            .unwrap();
        std::fs::remove_file(&path).unwrap();
        std::fs::rename(&replacement, &path).unwrap();

        let after = inventory_stamps(root, None);
        assert_ne!(before.databases[0][0], after.databases[0][0]);
    }

    #[test]
    fn first_watch_observation_fences_inventory_read_before_the_baseline() {
        let mut app = Desktop::new();
        app.installation_open = false;
        let (page, view) = view_destination("Run history").unwrap();
        assert!(app.navigate(page, view));
        app.snapshot_view = "Run history".into();
        app.snapshot = Some(json!({"tasks": []}));
        app.inventory_loaded_at = Some(Instant::now());
        let request = app.inventory_request("Run history", true);
        app.inventory_prefetch
            .cache(request, json!({"tasks":[]}), Instant::now());
        app.observe_inventory_changes(InventoryStamps {
            databases: [[None, None]; 3],
            canonical_tasks: Some(vec![]),
        });
        assert!(app.inventory_prefetch.ready.is_empty());
        assert!(app.inventory_loaded_at.is_none());
        assert_eq!(
            app.inventory_prefetch.watch_refresh_pending,
            Some("Run history")
        );
    }

    #[test]
    fn canonical_task_file_change_invalidates_task_inventories() {
        let root = TestDir::new("hub-watch");
        let tasks = root.path().join(".local-ai-hub/agent-os/tasks");
        std::fs::create_dir_all(&tasks).unwrap();
        let path = tasks.join("task.json");
        std::fs::write(&path, "old").unwrap();
        let replacement = tasks.join("replacement.json");
        let modified = SystemTime::UNIX_EPOCH + Duration::from_secs(1_700_000_000);
        std::fs::OpenOptions::new()
            .write(true)
            .open(&path)
            .unwrap()
            .set_times(std::fs::FileTimes::new().set_modified(modified))
            .unwrap();
        let mut app = Desktop::new();
        app.observe_inventory_changes(inventory_stamps(root.path(), Some(root.path())));
        let project = app.inventory_request("Projects", true);
        let history = app.inventory_request("Run history", true);
        app.inventory_prefetch
            .cache(project, json!({"projects":[]}), Instant::now());
        app.inventory_prefetch
            .cache(history, json!({"tasks":[]}), Instant::now());
        thread::sleep(Duration::from_millis(2));
        std::fs::write(&replacement, "new").unwrap();
        std::fs::OpenOptions::new()
            .write(true)
            .open(&replacement)
            .unwrap()
            .set_times(std::fs::FileTimes::new().set_modified(modified))
            .unwrap();
        std::fs::remove_file(&path).unwrap();
        std::fs::rename(&replacement, &path).unwrap();
        app.observe_inventory_changes(inventory_stamps(root.path(), Some(root.path())));
        let history = app.inventory_request("Run history", true);
        let project = app.inventory_request("Projects", true);
        assert!(app.inventory_prefetch.take(&history).is_none());
        assert!(app.inventory_prefetch.take(&project).is_some());
    }

    #[test]
    fn live_failure_diagnostics_include_partial_measurements_and_hub_status() {
        let report = format_live_failure_diagnostics(LiveFailureDiagnostics {
            reason: "history rows missing",
            status: "HTTP 500 from inventory read",
            elapsed: Duration::from_millis(1250),
            prefetch_wait: Duration::from_millis(400),
            prefetch_in_flight: Some(Duration::from_millis(850)),
            prefetch_completed: false,
            first_display: Some(Duration::from_millis(850)),
            cpu_time: Duration::from_millis(72),
            max_render_frame: Duration::from_millis(18),
            current_rss: 10_000,
            peak_rss: 12_000,
            background_requests: 4,
            first_navigation_requests: Some(0),
        });

        assert!(report.contains("history rows missing"));
        assert!(report.contains("Hub status: HTTP 500 from inventory read"));
        assert!(report.contains("elapsed 1.25s"));
        assert!(report.contains("prefetch in-flight 850ms"));
        assert!(report.contains("test-process CPU 72ms"));
        assert!(report.contains("maximum render-frame duration 18ms"));
        assert!(report.contains("current sampled test-process RSS 10000 bytes"));
        assert!(report.contains("peak sampled test-process RSS 12000 bytes"));
        assert!(report.contains("4 background inventory requests"));
        assert!(report.contains("0 first-navigation requests"));
    }

    #[test]
    fn a_changed_database_invalidates_only_its_inventories() {
        let mut app = Desktop::new();
        app.observe_inventory_changes(InventoryStamps {
            databases: [[None, None]; 3],
            canonical_tasks: Some(vec![]),
        });
        let value = json!({"projects": [{"root": "/one"}]});
        let project_request = app.inventory_request("Projects", true);
        let task_request = app.inventory_request("Run history", true);
        app.inventory_prefetch
            .cache(project_request, value.clone(), Instant::now());
        app.inventory_prefetch
            .cache(task_request, json!({"tasks": []}), Instant::now());
        let mut changed = InventoryStamps {
            databases: [[None, None]; 3],
            canonical_tasks: Some(vec![]),
        };
        changed.databases[2][1] = Some((std::time::SystemTime::UNIX_EPOCH, 42, Some((0, 0))));
        app.observe_inventory_changes(changed);
        let task_request = app.inventory_request("Run history", true);
        let project_request = app.inventory_request("Projects", true);
        assert!(app.inventory_prefetch.take(&task_request).is_none());
        assert_eq!(
            app.inventory_prefetch.take(&project_request).unwrap().0,
            value
        );
    }

    #[test]
    fn unavailable_file_identity_invalidates_cached_inventories() {
        let unknown = || {
            let mut stamps = InventoryStamps {
                databases: [[None, None]; 3],
                canonical_tasks: Some(vec![(
                    std::ffi::OsString::from("task.json"),
                    std::time::SystemTime::UNIX_EPOCH,
                    1,
                    None,
                )]),
            };
            stamps.databases[0][0] = Some((std::time::SystemTime::UNIX_EPOCH, 1, None));
            stamps
        };
        let mut app = Desktop::new();
        app.observe_inventory_changes(unknown());
        let project_request = app.inventory_request("Projects", true);
        let task_request = app.inventory_request("Run history", true);
        app.inventory_prefetch
            .cache(project_request, json!({"projects": []}), Instant::now());
        app.inventory_prefetch
            .cache(task_request, json!({"tasks": []}), Instant::now());

        app.observe_inventory_changes(unknown());

        let project_request = app.inventory_request("Projects", true);
        let task_request = app.inventory_request("Run history", true);
        assert!(app.inventory_prefetch.take(&project_request).is_none());
        assert!(app.inventory_prefetch.take(&task_request).is_none());
    }

    #[test]
    #[ignore = "manual synthetic desktop frame benchmark"]
    fn measure_synthetic_run_history_in_desktop_frames() {
        let context = egui::Context::default();
        context.enable_accesskit();
        theme::install(&context);
        let mut app = Desktop::new();
        app.auto_probe = false;
        app.repo = "synthetic://run-history".into();
        let rows: Vec<_> = (0..100)
            .map(|index| {
                json!({
                    "task_id": format!("synthetic-task-{index:03}"),
                    "goal": format!("Synthetic run history row {index:03}"),
                    "status": if index % 4 == 0 { "completed" } else { "active" },
                    "owner": "Synthetic benchmark",
                    "checkpoint": {"next_action": "Render a local fabricated row"}
                })
            })
            .collect();
        let inventory = json!({"success":true,"tasks":rows,"total":100,"has_more":false});
        let count = inventory["tasks"].as_array().unwrap().len();
        let (page, view) = view_destination("Run history").unwrap();
        let request = app.inventory_request("Run history", true);
        app.inventory_prefetch
            .cache(request, inventory.clone(), Instant::now());
        let frame = |app: &mut Desktop| {
            crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 760.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            )
        };
        app.open_destination(&context, page, view);
        let first = Instant::now();
        let first_output = frame(&mut app);
        let first_us = first.elapsed().as_micros();
        let displayed = app.snapshot.as_ref().unwrap()["tasks"].as_array().unwrap();
        assert_eq!(displayed.len(), count);
        assert_eq!(displayed[0]["task_id"], "synthetic-task-000");
        assert_eq!(displayed[99]["task_id"], "synthetic-task-099");
        assert!(first_output.platform_output.accesskit_update.is_some());
        let labels: Vec<_> = first_output
            .platform_output
            .accesskit_update
            .as_ref()
            .unwrap()
            .nodes
            .iter()
            .filter_map(|(_, node)| node.label().or_else(|| node.value()))
            .collect();
        assert!(labels.contains(&"Synthetic run history row 000"));

        assert!(app.navigate(0, 0));
        app.open_destination(&context, page, view);
        let warm = Instant::now();
        let warm_output = frame(&mut app);
        let warm_us = warm.elapsed().as_micros();
        println!(
            "synthetic desktop run history (1200x760): {count} rows, first frame {first_us} us, warm frame {warm_us} us"
        );
        assert!(
            app.operations.is_empty(),
            "a warm visit must not start a second request"
        );
        assert!(!app.current_read_is_pending());
        assert!(warm_output.platform_output.accesskit_update.is_some());
        assert_eq!(app.snapshot.as_ref(), Some(&inventory));
    }

    #[test]
    #[ignore = "requires a configured live Hub and a repository with run history"]
    fn measure_live_run_history_in_desktop_frames() {
        let context = egui::Context::default();
        context.enable_accesskit();
        theme::install(&context);
        let mut app = Desktop::new();
        app.inventory_prefetch.enable();
        app.inventory_prefetch.watch_initialized = true;
        app.service = Some(true);
        app.auto_probe = false;
        app.repo = std::env::var("LOCAL_AI_DESKTOP_MEASURE_ROOT").expect("set the repository root");
        (app.page, app.view) = view_destination("Projects").unwrap();
        let measurement_started = Instant::now();
        let max_render_frame = std::cell::Cell::new(Duration::ZERO);
        let cpu_started = process_cpu_time();
        let peak_sampled_rss = std::cell::Cell::new(0);
        let current_rss = std::cell::Cell::new(0);
        let measure_render_frames = std::cell::Cell::new(true);
        let frame = |app: &mut Desktop| {
            let rss = resident_memory_bytes();
            current_rss.set(rss);
            peak_sampled_rss.set(peak_sampled_rss.get().max(rss));
            let started = Instant::now();
            let output = crate::run_ui_frame(
                &context,
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1200.0, 760.0),
                    )),
                    ..Default::default()
                },
                |ui| app.render_ui(ui),
            );
            if measure_render_frames.get() {
                max_render_frame.set(max_render_frame.get().max(started.elapsed()));
            }
            output
        };
        let (page, view) = view_destination("Run history").unwrap();
        let history_request = app.inventory_request("Run history", true);
        let prefetch_wait_started = Instant::now();
        let prefetch_deadline = Instant::now() + Duration::from_secs(30);
        while !app.inventory_prefetch.attempted.contains(&"Run history")
            && Instant::now() < prefetch_deadline
        {
            frame(&mut app);
            thread::sleep(Duration::from_millis(8));
        }
        let prefetch_started = observed_prefetch(&app.inventory_prefetch, &history_request);
        if prefetch_started.is_none() {
            measure_render_frames.set(false);
            let rss = resident_memory_bytes();
            current_rss.set(rss);
            peak_sampled_rss.set(peak_sampled_rss.get().max(rss));
            eprintln!(
                "{}",
                format_live_failure_diagnostics(LiveFailureDiagnostics {
                    reason: "Run history prefetch did not start",
                    status: &app.status,
                    elapsed: measurement_started.elapsed(),
                    prefetch_wait: prefetch_wait_started.elapsed(),
                    prefetch_in_flight: None,
                    prefetch_completed: false,
                    first_display: None,
                    cpu_time: process_cpu_time().saturating_sub(cpu_started),
                    max_render_frame: max_render_frame.get(),
                    current_rss: current_rss.get(),
                    peak_rss: peak_sampled_rss.get(),
                    background_requests: app.inventory_prefetch.attempted.len(),
                    first_navigation_requests: None,
                })
            );
            assert!(
                prefetch_started.is_some(),
                "Run history prefetch did not start"
            );
        }
        let prefetch_completed = prefetch_started == Some(ObservedPrefetch::Completed);
        let history_prefetch_started = match prefetch_started.expect("Run history prefetch started")
        {
            ObservedPrefetch::Running(started_at) => Some(started_at),
            ObservedPrefetch::Completed => None,
        };
        let prefetch_requests = app.inventory_prefetch.attempted.len();
        let cold = Instant::now();
        let requests_before_navigation = app.next_request_id;
        app.open_destination(&context, page, view);
        while app.current_read_is_pending() && cold.elapsed() < Duration::from_secs(30) {
            frame(&mut app);
            thread::sleep(Duration::from_millis(8));
        }
        let first = frame(&mut app);
        measure_render_frames.set(false);
        let cpu_time = process_cpu_time().saturating_sub(cpu_started);
        let rss = resident_memory_bytes();
        current_rss.set(rss);
        peak_sampled_rss.set(peak_sampled_rss.get().max(rss));
        let prefetch_ms =
            history_prefetch_started.map(|started_at| started_at.elapsed().as_millis());
        let prefetch_timing = prefetch_ms.map_or_else(
            || "unavailable (completed before observation)".to_owned(),
            |duration| format!("{duration} ms"),
        );
        let first_ms = cold.elapsed().as_millis();
        let first_navigation_requests = app.next_request_id - requests_before_navigation;
        assert_eq!(
            first_navigation_requests, 0,
            "first display must join prefetch"
        );
        let rows = app
            .snapshot
            .as_ref()
            .and_then(|value| value["tasks"].as_array());
        if rows.is_none_or(|rows| rows.is_empty()) {
            eprintln!(
                "{}",
                format_live_failure_diagnostics(LiveFailureDiagnostics {
                    reason: "Run history rows are missing",
                    status: &app.status,
                    elapsed: measurement_started.elapsed(),
                    prefetch_wait: prefetch_wait_started.elapsed(),
                    prefetch_in_flight: history_prefetch_started
                        .map(|started_at| started_at.elapsed()),
                    prefetch_completed,
                    first_display: Some(cold.elapsed()),
                    cpu_time,
                    max_render_frame: max_render_frame.get(),
                    current_rss: current_rss.get(),
                    peak_rss: peak_sampled_rss.get(),
                    background_requests: prefetch_requests,
                    first_navigation_requests: Some(first_navigation_requests),
                })
            );
        }
        let rows = rows.expect(&app.status);
        assert!(!rows.is_empty(), "Run history rows are missing");
        let count = rows.len();
        assert!(first.platform_output.accesskit_update.is_some());
        assert!(app.navigate(0, 0));
        let warm = Instant::now();
        let requests_before_warm_navigation = app.next_request_id;
        app.open_destination(&context, page, view);
        frame(&mut app);
        let warm_navigation_requests = app.next_request_id - requests_before_warm_navigation;
        assert_eq!(
            warm_navigation_requests, 0,
            "warm visit must reuse cached data"
        );
        println!(
            "desktop run history: launch-to-prefetch {prefetch_timing}, first display {first_ms} ms, test-process CPU time during prefetch/first display {cpu_time:?}, current sampled test-process RSS {} bytes, peak sampled test-process RSS {} bytes, maximum render-frame duration while waiting {:?}, cached display {} ms, {prefetch_requests} background inventory requests, {first_navigation_requests} first-navigation requests, {warm_navigation_requests} warm-navigation requests, {count} rows",
            current_rss.get(),
            peak_sampled_rss.get(),
            max_render_frame.get(),
            warm.elapsed().as_millis()
        );
        assert!(
            app.operations.is_empty(),
            "prefetched and warm visits must not start a navigation request"
        );
    }
}
