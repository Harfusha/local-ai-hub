from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from typing import Any, TypedDict

from .preprocess_state import PreprocessState, Registration, project_registration
from .sqlite_support import initialize_index_database


class _StatsSummary(TypedDict):
    time: float
    data: dict[str, int]


def _business_catalog_page(con: sqlite3.Connection, root: str, page: int, deadline: float,
                           positions: dict[str, int] | None = None) -> tuple[str, int, str | None]:
    """Hash the canonical catalog without materializing it."""
    digest = hashlib.sha256()
    digest.update(b"[" + json.dumps(root, separators=(",", ":")).encode("utf-8") + b",[")
    cursor = con.execute(
        "SELECT path,content_hash,card_key,generation FROM file_refs WHERE root=? ORDER BY path", (root,),
    )
    total = 0
    selected = None
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError("Business catalog scan exceeded its time budget")
        rows = cursor.fetchmany(256)
        if not rows:
            break
        for row in rows:
            if total:
                digest.update(b",")
            values = (str(row["path"]), str(row["content_hash"]), str(row["card_key"]), int(row["generation"]))
            digest.update(json.dumps(values, separators=(",", ":")).encode("utf-8"))
            if total == page:
                selected = values[0]
            if positions is not None and values[0] in positions:
                positions[values[0]] = total
            total += 1
    digest.update(b"]]")
    return digest.hexdigest(), total, selected


def _business_search_revision(con: sqlite3.Connection, root: str, terms: set[str]) -> str:
    """Read the transactional index revision in the same snapshot as the page."""
    epoch = con.execute("SELECT epoch FROM business_search_identity WHERE singleton=1").fetchone()[0]
    row = con.execute("SELECT revision FROM business_search_revisions WHERE root=?", (root,)).fetchone()
    identity = [epoch, root, int(row[0]) if row else 0, sorted(terms)]
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


class PreprocessStorageMixin(PreprocessState):
    def _connect(self, *, read_only: bool = False, wal: bool = True) -> sqlite3.Connection:
        from . import preprocess as services_module
        con = services_module.connect_sqlite(
            self.db_path,
            timeout_seconds=self._sqlite_busy_seconds,
            row_factory=services_module.sqlite3.Row,
            read_only=read_only,
            wal=wal and not read_only,
        )
        try:
            con.execute("PRAGMA cache_size=-65536")
            con.execute("PRAGMA mmap_size=536870912")
        except services_module.sqlite3.OperationalError:
            pass
        return con

    def _read_connection(self, *, deadline: float | None = None) -> sqlite3.Connection:
        """Open a bounded read-only WAL snapshot without waiting for Python writers."""
        from . import preprocess as services_module
        now = services_module.time.monotonic()
        deadline = deadline if deadline is not None else now + 1.0
        if now >= deadline:
            raise services_module.sqlite3.OperationalError("interrupted: preprocessing read deadline")
        con = self._connect(read_only=True)
        try:
            remaining = max(0.001, deadline - services_module.time.monotonic())
            timeout_ms = max(1, int(min(self._sqlite_busy_seconds, remaining) * 1000))
            con.execute(f"PRAGMA busy_timeout={timeout_ms}")
            con.set_progress_handler(
                lambda: int(services_module.time.monotonic() >= deadline), 1000,
            )
            con.execute("PRAGMA query_only=ON")
            # Keep multi-query context reads on one WAL snapshot until close.
            con.execute("BEGIN")
            return con
        except Exception:
            con.close()
            raise

    @staticmethod
    def _is_locked_error(exc: BaseException) -> bool:
        from . import preprocess as services_module
        return services_module.is_busy_error(exc)

    def _write_retry(
        self,
        operation: Any,
        *,
        actor_timeout: float | None = None,
        best_effort: bool = False,
        actor_priority: int = 1,
    ) -> Any:
        from . import preprocess as services_module
        actor = getattr(self, "_write_actor", None)
        if actor is not None and actor.is_alive:
            if actor.is_current_thread():
                return actor.submit(operation, timeout=actor_timeout, priority=actor_priority)
            try:
                return actor.submit(operation, timeout=actor_timeout, priority=actor_priority)
            except services_module.WriteQueueTimeout as actor_exc:
                if best_effort:
                    raise
                saturated = isinstance(actor_exc, services_module.WriteQueueSaturated)
                raise services_module._RetryablePreprocessingError(
                    "preprocessing write queue is at capacity" if saturated else
                    "preprocessing write did not start before its queue deadline",
                    retry_after_seconds=(actor_exc.retry_after_seconds
                                         if isinstance(actor_exc, services_module.WriteQueueSaturated) else 30.0),
                    error_code="preprocess_write_queue_saturated" if saturated else
                    "preprocess_write_queue_deadline",
                ) from actor_exc
            except Exception as actor_exc:
                if best_effort or not services_module.is_busy_error(actor_exc):
                    raise
        elif best_effort:
            raise TimeoutError("preprocessor write actor is unavailable")

        def attempt() -> Any:
            if not self._db_lock.acquire(timeout=self._sqlite_busy_seconds):
                raise services_module.sqlite3.OperationalError(
                    "database is locked: preprocessing writer",
                )
            try:
                with services_module.closing(self._connect()) as con:
                    with services_module.write_transaction(
                        con, max_duration_seconds=5.0,
                        rollback_label="preprocessor state write",
                    ):
                        return operation(con)
            finally:
                self._db_lock.release()

        return services_module.retry_busy(
            attempt,
            retries=self._sqlite_write_retries,
            base_delay_seconds=0.015,
        )

    def has_active_project_step(self) -> bool:
        """True for an owned project step or an uncertain in-process lock inventory."""
        if not self._step_locks_guard.acquire(blocking=False):
            return True
        try:
            return any(lock.locked() for lock in self._step_locks.values())
        finally:
            self._step_locks_guard.release()

    def project_step_activity(self, roots: list[str]) -> dict[str, Any] | None:
        """One nonblocking point-in-time view of existing step owners."""
        from . import preprocess as services_module
        if not self._step_locks_guard.acquire(blocking=False):
            return None
        try:
            active = getattr(self, "_active_step_status", None)
            if not isinstance(active, dict):
                return None
            now_mono = services_module.time.monotonic()
            sampled_at = services_module.time.time()
            rows: dict[str, dict[str, Any]] = {}
            for root in roots:
                lock = self._step_locks.get(root)
                if lock is None or not lock.locked():
                    continue
                step = active.get(root)
                if step is None:
                    rows[root] = {
                        "state": "reserved", "phase": None, "admission_lane": None,
                        "started_at": None, "age_seconds": None,
                    }
                else:
                    phase, lane, started_at, started_mono = step
                    rows[root] = {
                        "state": "executing", "phase": phase, "admission_lane": lane,
                        "started_at": started_at, "age_seconds": round(max(0.0, now_mono - started_mono), 1),
                    }
            return {"sampled_at": sampled_at, "projects": rows}
        finally:
            self._step_locks_guard.release()

    def _project_step_lock(self, root: str) -> threading.Lock:
        from . import preprocess as services_module
        with self._step_locks_guard:
            lock = self._step_locks.get(root)
            if lock is None:
                lock = services_module.threading.Lock()
                self._step_locks[root] = lock
            return lock

    def _project_registration_lock(self, root: str) -> threading.Lock:
        """Serialize registration and removal without blocking ordinary steps."""
        from . import preprocess as services_module
        with self._step_locks_guard:
            lock = self._registration_locks.get(root)
            if lock is None:
                lock = self._registration_locks[root] = services_module.threading.Lock()
            return lock

    def _run_project_step(
        self, row: dict[str, Any], *, exclusive_only: bool = False, cpu_index_only: bool = False,
        warm_cards_only: bool = False,
    ) -> bool | None:
        """Run one durable project step with a single in-process owner.

        ``None`` means another loop already owns this project. Callers should simply
        retry later; this is contention, not a foreground-yield or an error.
        """
        from . import preprocess as services_module
        if (self._paused.is_set() or not self._background_work_allowed()
                or (exclusive_only and not self._exclusive_mode_active())):
            return None
        root = str(row.get("root", ""))
        with self._step_locks_guard:
            if root in getattr(self, "_unconfirmed_writes", ()):
                return None
            lock = self._step_locks.setdefault(root, services_module.threading.Lock())
            acquired = lock.acquire(blocking=False)
        if not acquired:
            with self._stats_lock:
                self._stats["project_step_contention"] += 1
            return None
        cpu_lease = None
        cpu_owner = None
        try:
            # Mode admission may close between the first check and acquisition.
            # Publish the lock before this recheck, and never take CPU/GPU work
            # after an administrative mode transition has closed admission.
            if self._paused.is_set() or not self._background_work_allowed():
                return None
            current = self._project_row(root)
            if current is None:
                return None
            fresh = dict(current)
            registration = project_registration(fresh)
            selected = project_registration(row)
            if selected is not None and selected != registration:
                return None
            if ((exclusive_only and not self._exclusive_mode_active())
                    or fresh.get("paused") or fresh.get("phase") != row.get("phase")
                    or fresh.get("status") not in {"queued", "running", "error", "complete"}
                    or (fresh.get("status") == "complete" and row.get("status") != "complete")
                    or float(fresh.get("retry_after") or 0) > services_module.time.time()):
                return None
            if warm_cards_only:
                if fresh.get("phase") != "file_card_enrichment" or not self._warm_file_card_ready():
                    return None
                fresh["_warm_cards_only"] = True
            elif (not cpu_index_only and fresh.get("phase") == "file_card_enrichment"
                  and self._warm_file_card_ready() and self._warm_file_cards_due(root)):
                # The ordinary CPU loop can win the per-project owner lock before
                # the GPU loop. Apply the same no-cold policy at this boundary.
                fresh["_warm_cards_only"] = True
            if cpu_index_only:
                # _step redirects a pending inventory request before executing
                # its current phase. That redirect needs no GPU admission.
                inventory_pending = (int(fresh.get("inventory_request_generation") or 0)
                                     > int(fresh.get("inventory_completed_generation") or 0))
                # A RAG step on this lane can only redirect to inventory or
                # repair invalidated hashes. _step rechecks before dispatch.
                if (fresh.get("phase") not in self.CPU_INDEX_PHASES
                        and fresh.get("phase") != "rag" and not inventory_pending):
                    return None
                cpu_owner = f"preprocess-index:{services_module.threading.get_ident()}"
                admission = self.scheduler.acquire_background_cpu(
                    cpu_owner, self.CPU_INDEX_MEMORY_BYTES, cpu_threads=1,
                    allow_during_foreground=self._cpu_index_allow_foreground(),
                )
                if admission.get("state") != "accepted":
                    return None
                cpu_lease = admission["lease_id"]
                self._cpu_index_step.owner = cpu_owner
            try:
                # The owner lock is also held during eligibility/admission and
                # cleanup; only the actual admitted _step is executing.
                phase = str(fresh.get("phase") or "")
                if phase not in getattr(self, "PHASES", ()):
                    phase = "unknown"
                lane = ("cpu_index" if cpu_index_only else
                        "warm_cards_only" if fresh.get("_warm_cards_only") else "ordinary")
                self._reset_other_phase_progress(root, phase)
                with self._step_locks_guard:
                    active_steps = getattr(self, "_active_step_status", None)
                    if active_steps is None:
                        active_steps = self._active_step_status = {}
                    active_steps[root] = (
                        phase, lane, services_module.time.time(), services_module.time.monotonic(),
                    )
                try:
                    progressed = self._step(fresh)
                finally:
                    with self._step_locks_guard:
                        active_steps.pop(root, None)
                if progressed:
                    if registration is None:
                        self._mark_step_recovered(root)
                    else:
                        self._mark_step_recovered(root, registration)
                return progressed
            except services_module._RetryablePreprocessingError as exc:
                self._defer_project_step(
                    root, exc, max(0.2, float(self.cfg.get("poll_seconds", 1.0))), registration,
                )
                return None
            except Exception as exc:
                self._record_project_step_failure(
                    root, exc, max(0.2, float(self.cfg.get("poll_seconds", 1.0))), registration,
                )
                return None
        finally:
            if cpu_lease is not None and cpu_owner is not None:
                del self._cpu_index_step.owner
                self.scheduler.release_background_cpu(cpu_lease, cpu_owner)
            lock.release()

    def _invalidate_status_cache(self) -> None:
        # A status read already in flight can finish into its previous cache.
        self._status_cache = {}

    def _forget_project_runtime(self, root: str) -> None:
        self._invalidate_status_cache()
        with self._stats_lock:
            getattr(self, "_speed_tracker", {}).pop(root, None)
        with self._db_lock:
            getattr(self, "_rag_batch_limits", {}).pop(root, None)
            getattr(self, "_rag_batch_successes", {}).pop(root, None)
            getattr(self, "_rag_inventory_digests", {}).pop(root, None)
            getattr(self, "_rag_sync_audit_cursors", {}).pop(root, None)
            getattr(self, "_rag_audit_scopes", {}).pop(root, None)
        with self._dirty_lock:
            self._dirty_paths.pop(root, None)
            self._watch_revisions.pop(root, None)
        with self._touch_lock:
            self._last_touch.pop(root, None)
        with self._step_locks_guard:
            lock = self._step_locks.get(root)
            if lock is not None and not lock.locked():
                self._step_locks.pop(root, None)
        with self._hash_git_maps_lock:
            for key in [key for key in self._hash_git_maps if key[0] == root]:
                self._hash_git_maps.pop(key, None)
        self._missing_refs_checked_generations = {
            key for key in self._missing_refs_checked_generations if key[0] != root
        }
        cache_lock = getattr(self, "_code_index_allowed_cache_lock", None)
        cache = getattr(self, "_code_index_allowed_cache", None)
        if cache_lock is not None and isinstance(cache, dict):
            with cache_lock:
                cache.pop(root, None)

    def _active_code_index_roots(self) -> tuple[str, ...] | None:
        """Protect unfinished preprocessing roots across scheduler slot changes."""
        from . import preprocess as services_module
        try:
            with self._db_lock, services_module.closing(self._connect()) as con:
                roots = [str(row[0]) for row in con.execute(
                    "SELECT root FROM projects WHERE status IN ('queued','running','waiting') ORDER BY root"
                ).fetchall()]
        except services_module.sqlite3.Error:
            return None
        return tuple(root for root in roots if root and services_module.Path(root).is_absolute())

    def _init_db(self) -> None:
        from . import preprocess as services_module
        with self._db_lock, services_module.closing(self._connect(wal=False)) as con:
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='source_fts'").fetchone() is not None:
                if not services_module.has_canonical_shared_fts(con):
                    raise services_module.sqlite3.DatabaseError(
                        "preprocess state requires the update-time lexical-index migration"
                    )
            # Set WAL once. The mode is persisted in the database header.
            try:
                initialize_index_database(con)
            except services_module.sqlite3.OperationalError as exc:
                if not self._is_locked_error(exc):
                    raise
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    root TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    status TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    generation INTEGER NOT NULL DEFAULT 0,
                    force_refresh INTEGER NOT NULL DEFAULT 0,
                    inventory_request_generation INTEGER NOT NULL DEFAULT 0,
                    inventory_completed_generation INTEGER NOT NULL DEFAULT 0,
                    inventory_content_recheck_generation INTEGER NOT NULL DEFAULT 0,
                    inventory_hash TEXT,
                    structural_hash TEXT,
                    registered_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_complete_at REAL,
                    next_check_at REAL NOT NULL DEFAULT 0,
                    retry_after REAL NOT NULL DEFAULT 0,
                    last_error TEXT,
                    stats_json TEXT NOT NULL DEFAULT '{}',
                    paused INTEGER NOT NULL DEFAULT 0,
                    last_requested_at REAL NOT NULL DEFAULT 0,
                    registration_source TEXT NOT NULL DEFAULT 'agent'
                );
                CREATE TABLE IF NOT EXISTS file_refs (
                    root TEXT NOT NULL,
                    path TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL DEFAULT 0,
                    needs_hash INTEGER NOT NULL DEFAULT 0,
                    rag_hash TEXT,
                    last_accessed_at REAL NOT NULL DEFAULT 0,
                    generation INTEGER NOT NULL,
                    card_key TEXT,
                    updated_at REAL NOT NULL,
                    centrality_score REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY(root,path)
                );
                CREATE INDEX IF NOT EXISTS idx_file_refs_root_card ON file_refs(root,card_key);
                CREATE INDEX IF NOT EXISTS idx_file_refs_pending_hash ON file_refs(root,path) WHERE needs_hash=1;
                CREATE INDEX IF NOT EXISTS idx_file_refs_status ON file_refs(root,card_key,needs_hash,content_hash,rag_hash);
                CREATE TABLE IF NOT EXISTS source_index (
                    root TEXT NOT NULL,
                    path TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    text TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    text_origin TEXT NOT NULL DEFAULT 'unknown',
                    PRIMARY KEY(root,path)
                );
                CREATE INDEX IF NOT EXISTS idx_source_index_root_hash ON source_index(root,content_hash);
                CREATE INDEX IF NOT EXISTS idx_source_index_hash ON source_index(content_hash);
                CREATE TABLE IF NOT EXISTS content_lexical (
                    content_hash TEXT NOT NULL PRIMARY KEY,
                    text TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_content_lexical_updated ON content_lexical(updated_at,content_hash);
                CREATE TABLE IF NOT EXISTS content_cards (
                    card_key TEXT PRIMARY KEY,
                    content_hash TEXT NOT NULL,
                    model TEXT NOT NULL,
                    analyzer_version TEXT NOT NULL,
                    card_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    accessed_at REAL NOT NULL,
                    hits INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_content_cards_hash ON content_cards(content_hash,model,analyzer_version);
                CREATE TABLE IF NOT EXISTS file_card_enrichment (
                    content_hash TEXT NOT NULL,
                    model TEXT NOT NULL,
                    pipeline_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    retry_after REAL NOT NULL DEFAULT 0,
                    lease_until REAL NOT NULL DEFAULT 0,
                    claim_id TEXT,
                    last_error TEXT,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(content_hash,model,pipeline_version)
                );
                CREATE TABLE IF NOT EXISTS module_cards (
                    root TEXT NOT NULL,
                    module TEXT NOT NULL,
                    revision_hash TEXT NOT NULL,
                    card_json TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(root,module)
                );
                CREATE TABLE IF NOT EXISTS project_cards (
                    root TEXT PRIMARY KEY,
                    revision_hash TEXT NOT NULL,
                    card_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS project_business_logic_pages (
                    root TEXT NOT NULL,
                    path TEXT NOT NULL,
                    input_digest TEXT NOT NULL,
                    draft_json TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(root,path,input_digest)
                );
                CREATE TABLE IF NOT EXISTS project_business_logic_terms (
                    root TEXT NOT NULL,
                    term TEXT NOT NULL,
                    path TEXT NOT NULL,
                    input_digest TEXT NOT NULL,
                    PRIMARY KEY(root,term,path,input_digest)
                );
                CREATE INDEX IF NOT EXISTS idx_business_logic_terms_path
                    ON project_business_logic_terms(root,path);
                CREATE TABLE IF NOT EXISTS diagnostic_baselines (
                    root TEXT PRIMARY KEY,
                    command TEXT NOT NULL,
                    exit_code INTEGER NOT NULL,
                    error_count INTEGER NOT NULL,
                    stdout_preview TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS hot_query_state (
                    root TEXT NOT NULL,
                    query TEXT NOT NULL,
                    revision_hash TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(root,query)
                );
                CREATE TABLE IF NOT EXISTS task_capsules (
                    root TEXT NOT NULL,
                    query TEXT NOT NULL,
                    revision_hash TEXT NOT NULL,
                    capsule_json TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(root,query)
                );
                CREATE TABLE IF NOT EXISTS external_index_state (
                    root TEXT NOT NULL,
                    backend TEXT NOT NULL,
                    revision_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    error TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(root,backend)
                );
                """
            )
            services_module.initialize_fts_rows(
                con, allow_create=not getattr(self, "_preprocess_db_preexisting", False),
            )
            services_module._ensure_file_refs_revision_tracking(
                con, allow_create=not getattr(self, "_preprocess_db_preexisting", False),
            )
            project_columns = {
                row[1] for row in con.execute("PRAGMA table_info(projects)").fetchall()
            }
            for name in ("inventory_request_generation", "inventory_completed_generation",
                         "inventory_content_recheck_generation"):
                if name not in project_columns:
                    con.execute(
                        f"ALTER TABLE projects ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0"
                    )
            from .business_search_revision import ensure_business_search_revisions
            ensure_business_search_revisions(con, allow_create=not getattr(self, "_preprocess_db_preexisting", False))
            enrichment_columns = {
                row[1] for row in con.execute("PRAGMA table_info(file_card_enrichment)").fetchall()
            }
            if "claim_id" not in enrichment_columns:
                raise RuntimeError("preprocessing update migration required: missing file-card claim_id")
            # Move the old persisted phase to the policy-aware optional phase.
            # Preserve pause, retry and progress state during the migration.
            con.execute("UPDATE projects SET phase='serena_optional' WHERE phase='serena'")
            con.commit()

    def _invalidate_rag_sync_state(self, *, legacy_only: bool=False,
                                   fingerprint: str | None=None, reset_required: bool=True) -> None:
        from . import preprocess as services_module
        try:
            now = services_module.time.time()
            with self._db_lock, services_module.closing(self._connect()) as con:
                # The legacy store retains its original database fingerprint.
                # Remember the effective target in this registry, in the same
                # transaction as invalidation, so restarts cannot repeat it.
                con.execute("BEGIN IMMEDIATE")
                if fingerprint:
                    con.execute("""CREATE TABLE IF NOT EXISTS rag_sync_generation (
                        scope TEXT PRIMARY KEY, fingerprint TEXT NOT NULL)""")
                    scope = "legacy" if legacy_only else "all"
                    previous = con.execute(
                        "SELECT fingerprint FROM rag_sync_generation WHERE scope=?", (scope,)
                    ).fetchone()
                    if previous is not None and previous[0] == fingerprint:
                        con.commit()
                        return
                    if previous is None and not reset_required:
                        con.execute("INSERT INTO rag_sync_generation VALUES (?,?)", (scope, fingerprint))
                        con.commit()
                        return
                # A legacy embedding fingerprint reset must not erase the
                # independent active E5 synchronization/receipts.
                restriction=""
                if legacy_only and con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='structural_rag_routes'").fetchone():
                    restriction=" WHERE root NOT IN (SELECT root FROM structural_rag_routes WHERE active_profile<>'legacy')"
                con.execute("UPDATE file_refs SET rag_hash=NULL"+restriction)
                con.execute("DELETE FROM hot_query_state"+restriction)
                con.execute("DELETE FROM task_capsules"+restriction)
                con.execute(
                    """UPDATE projects SET phase='rag',
                       status=CASE WHEN paused=1 THEN 'paused' ELSE 'waiting' END,
                       retry_after=0,next_check_at=0,updated_at=?"""+restriction,
                    (now,),
                )
                self._rebalance_processing_slots(con)
                if fingerprint:
                    con.execute(
                        "INSERT OR REPLACE INTO rag_sync_generation(scope,fingerprint) VALUES (?,?)",
                        (scope, fingerprint),
                    )
                con.commit()
        except Exception:
            if fingerprint:
                # Do not start workers against an unacknowledged generation.
                raise
            # Both DBs are derived acceleration layers. If sync-marker repair fails,
            # normal inventory/recheck remains the foreground correctness fallback.
            pass

    def _repair_registry(self) -> None:
        """Preserve registrations and restore safe preprocessing slots."""
        from . import preprocess as services_module
        try:
            with self._db_lock, services_module.closing(self._connect()) as con:
                rows = con.execute("SELECT root FROM projects").fetchall()
                for row in rows:
                    root = str(row["root"])
                    if self._is_internal_root(root) or self._is_ephemeral_root(root):
                        # Retain previously registered data even when the root
                        # is no longer eligible for background preprocessing.
                        # Preserve explicit pauses and unresolved error checkpoints.
                        con.execute(
                            "UPDATE projects SET status='paused',paused=1,"
                            "last_error='project_root_policy_excluded',next_check_at=0 "
                            "WHERE root=? AND paused=0 AND status<>'error'", (root,)
                        )
                    else:
                        state = self._project_root_state(root)
                        reason = {
                            "missing": "project_root_missing",
                            "not_directory": "project root is not a directory",
                            "volume_unavailable": "project root volume unavailable",
                            "inaccessible": "project root inaccessible",
                        }.get(state)
                        if reason is not None:
                            # Preserve operator pauses and uncertain running/error
                            # checkpoints. Ordinary detached roots can recover when
                            # their checkout returns, without deleting their index.
                            con.execute(
                                "UPDATE projects SET status='waiting',last_error=?,retry_after=0,"
                                "next_check_at=0,updated_at=? WHERE root=? AND paused=0 "
                                "AND status IN ('queued','waiting','complete')",
                                (reason, services_module.time.time(), root),
                            )
                        else:
                            # Configuration may have changed while the Hub was
                            # offline. Revalidate through the normal bounded
                            # inventory queue without forcing content rehashes.
                            # Keep pauses, waiting backoff, and uncertain
                            # checkpoints intact.
                            con.execute(
                                """UPDATE projects SET
                                       status=CASE WHEN status='complete' THEN 'queued' ELSE status END,
                                       phase='inventory',
                                       inventory_request_generation=inventory_request_generation+1,
                                       retry_after=CASE WHEN status='complete' THEN 0 ELSE retry_after END,
                                       next_check_at=CASE WHEN status='complete' THEN 0 ELSE next_check_at END,
                                       updated_at=?
                                   WHERE root=? AND paused=0
                                     AND status IN ('complete','queued','waiting')
                                     AND (status='complete' OR phase<>'inventory')
                                     AND COALESCE(last_error,'') NOT IN
                                         ('project_cleanup_pending','checkpoint_outcome_unknown')""",
                                (services_module.time.time(), root),
                            )
                # A parked size exclusion may have been corrected offline.
                # Give watcher attachment its normal opportunity to reconcile
                # first. Unwatched roots still get one content check per start.
                now = services_module.time.time()
                retry = now + 300.0 if self.cfg.get("fs_watcher_enabled", True) is True else 0.0
                con.execute(
                    """UPDATE projects SET
                           status=CASE WHEN ?=0 THEN 'queued' ELSE 'waiting' END,
                           inventory_content_recheck_generation=inventory_request_generation+1,
                           inventory_request_generation=inventory_request_generation+1,
                           retry_after=?,next_check_at=?,updated_at=?
                       WHERE paused=0 AND phase='inventory' AND status='waiting'
                         AND retry_after=0 AND next_check_at=0
                         AND last_error='inventory_incomplete:oversized_file'""",
                    (retry, retry, retry, now),
                )
                # A running checkpoint at process startup may have committed
                # work before its acknowledgement was lost. Require inspection
                # and explicit resume rather than replaying that checkpoint.
                con.execute("UPDATE projects SET status='error',paused=1,"
                            "last_error='checkpoint_outcome_unknown',retry_after=0,next_check_at=0 "
                            "WHERE status='running' AND paused=0")
                con.execute("UPDATE projects SET status='paused' WHERE status='running' AND paused=1")
                self._rebalance_processing_slots(con)
                con.commit()
        except (services_module.sqlite3.Error, OSError, RuntimeError) as exc:
            # A failed repair cannot establish which running checkpoints were
            # acknowledged. Keep foreground service available, but close
            # preprocessing admission until explicit global recovery.
            self._startup_repair_unconfirmed = True
            self._paused.set()
            services_module.logger.warning("Preprocessing registry repair skipped (%s)", type(exc).__name__)

    def _recover_db(self) -> None:
        """Quarantine the derived preprocessing DB and rebuild it.

        Preprocessing is an acceleration layer, never a foreground correctness
        dependency, so corruption must degrade to a cold rebuild rather than fail startup.
        """
        from . import preprocess as services_module
        stamp = int(services_module.time.time())
        with self._db_lock:
            try:
                if self.db_path.exists():
                    self.db_path.replace(self.db_path.with_name(self.db_path.name + f".corrupt-{stamp}"))
                for suffix in ("-wal", "-shm"):
                    side = services_module.Path(str(self.db_path) + suffix)
                    if side.exists():
                        side.unlink()
            except OSError:
                pass
        self._init_db()

    @staticmethod
    def _ensure_structural_rag_routes(con: sqlite3.Connection) -> None:
        # Additive opt-in only: normal legacy startup/search never creates this.
        con.execute("""CREATE TABLE IF NOT EXISTS structural_rag_routes(
            root TEXT PRIMARY KEY REFERENCES projects(root) ON DELETE CASCADE,
            workspace TEXT NOT NULL UNIQUE, request_id TEXT NOT NULL,
            backend TEXT NOT NULL, device TEXT NOT NULL, target_identity TEXT NOT NULL,
            active_profile TEXT NOT NULL DEFAULT 'legacy' CHECK(active_profile IN ('legacy','structural_e5')),
            status TEXT NOT NULL CHECK(status IN ('pending','ready','error')),
            source_revision INTEGER NOT NULL DEFAULT -1,
            cursor TEXT NOT NULL DEFAULT '',
            target_generation INTEGER NOT NULL DEFAULT 0,
            target_publication TEXT, target_space TEXT, target_files INTEGER NOT NULL DEFAULT 0, error_code TEXT,
            legacy_generation INTEGER, legacy_publication TEXT, legacy_space TEXT,
            route_epoch INTEGER NOT NULL DEFAULT 0
        )""")
        # Prior staged-only rows remain readable; additive columns introduced
        # only at explicit request/activation, never legacy startup.
        columns={row[1] for row in con.execute("PRAGMA table_info(structural_rag_routes)")}
        for name,definition in (("legacy_generation","INTEGER"),("legacy_publication","TEXT"),("legacy_space","TEXT"),
                                ("route_epoch","INTEGER NOT NULL DEFAULT 0")):
            if name not in columns:
                con.execute(f"ALTER TABLE structural_rag_routes ADD COLUMN {name} {definition}")

    @staticmethod
    def _structural_rag_route(con: sqlite3.Connection, root: str) -> dict[str, Any] | None:
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='structural_rag_routes'").fetchone() is None:
            return None
        row=con.execute("SELECT * FROM structural_rag_routes WHERE root=?",(root,)).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _structural_rag_routes_for_roots(con: sqlite3.Connection, roots: list[str]) -> dict[str, dict[str, Any]]:
        """Batch the existing route rows on the caller's status connection."""
        roots = list(dict.fromkeys(roots))
        if not roots or con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='structural_rag_routes'").fetchone() is None:
            return {}
        result: dict[str, dict[str, Any]] = {}
        for offset in range(0, len(roots), 400):
            batch = roots[offset:offset + 400]
            placeholders = ",".join("?" for _ in batch)
            for row in con.execute(f"SELECT * FROM structural_rag_routes WHERE root IN ({placeholders})", batch):
                result[str(row["root"])] = dict(row)
        return result

    def _project_row(self, root: str) -> sqlite3.Row | None:
        from . import preprocess as services_module
        with self._db_lock, services_module.closing(self._connect()) as con:
            row: sqlite3.Row | None = con.execute("SELECT * FROM projects WHERE root=?", (self._root(root),)).fetchone()
            return row

    def _project_settings(self, root: str) -> Any:
        from . import preprocess as services_module
        _api, context = self._project_config_context(root)
        return context.settings if context is not None else services_module.resolve_project_config(root).settings

    def _reset_other_phase_progress(self, root: str, phase: str) -> None:
        # Called at the existing admitted step boundary, including phases
        # which have no measured work. Never carry samples across a phase cycle.
        with self._stats_lock:
            tracker = getattr(self, "_speed_tracker", None)
            if tracker is not None:
                entry = tracker.get(root)
                if entry is not None and (not isinstance(entry, tuple) or entry[0] != phase):
                    tracker.pop(root, None)

    def _record_progress(self, root: str, count: int = 1) -> None:
        from . import preprocess as services_module
        if type(count) is not int or count <= 0:
            return
        # All existing measured work calls occur inside the owned _step.
        # Optional external-index transitions may call this without work;
        # unsupported phases are not throughput evidence.
        with self._step_locks_guard:
            entry = getattr(self, "_active_step_status", {}).get(root)
            phase = entry[0] if entry is not None else None
        if phase not in {"hash", "code_index", "deterministic", "lexical", "rag", "files", "file_card_enrichment"}:
            return
        now = services_module.time.monotonic()
        with self._stats_lock:
            previous = self._speed_tracker.get(root)
            history = previous[1] if isinstance(previous, tuple) and previous[0] == phase else []
            history.append((now, count))
            cutoff = now - 30.0
            self._speed_tracker[root] = (phase, [(t, c) for t, c in history if t >= cutoff])

    def _set_project(self, root: str, *, actor_priority: int | None = None,
                     _force_generation: int | None = None,
                     _expected_inventory_generation: int | None = None,
                     _expected_snapshot: dict[str, Any] | None = None,
                     _recheck_denied_rag: bool = False,
                     _expected_registration: Registration | None = None, **values: Any) -> bool:
        from . import preprocess as services_module
        if not values:
            return False
        # Lifecycle writes jump ahead of queued background metadata writes.
        if actor_priority is None:
            actor_priority = 0 if "status" in values else 1
        root = self._root(root)
        complete_transition = values.get("status") == "complete" and values.get("phase") == "complete"
        dirty_before_complete = complete_transition and self._dirty_paths_pending(root)
        if dirty_before_complete:
            # A bounded watcher batch can leave more changed paths queued. Keep
            # the project runnable until they pass through dependent phases.
            values.update(status="queued", phase="inventory", next_check_at=0)
        values["updated_at"] = services_module.time.time()
        if not set(values) <= self._PROJECT_COLUMNS:
            bad = set(values) - self._PROJECT_COLUMNS
            raise ValueError(f"_set_project: invalid column(s): {bad}")
        # A step may finish after an operator pauses the project. Preserve the
        # pause in the same SQL write that commits its checkpoint. Only an
        # explicit resume may clear it.
        assignments = []
        params: list[object] = []
        for key, value in values.items():
            if key == "status":
                assignments.append("status=CASE WHEN paused=1 THEN status ELSE ? END")
            elif key == "paused":
                assignments.append("paused=CASE WHEN paused=1 THEN 1 ELSE ? END")
            elif key == "force_refresh" and _force_generation is not None:
                # An older inventory checkpoint cannot clear a newer explicit force.
                assignments.append("force_refresh=CASE WHEN inventory_request_generation>? THEN force_refresh ELSE ? END")
                params.append(_force_generation)
            else:
                assignments.append(f"{key}=?")
            params.append(value)
        if _recheck_denied_rag:
            if (_expected_snapshot is None or _expected_snapshot.get("phase") != "rag"
                    or values.get("status") != "waiting" or "phase" in values):
                return False
            # A watcher request can race the rejected batch. Test its durable
            # content intent in the same write as the original retry deadline.
            assignments.append(
                "phase=CASE WHEN inventory_completed_generation < inventory_content_recheck_generation "
                "AND inventory_content_recheck_generation <= inventory_request_generation "
                "THEN 'inventory' ELSE phase END"
            )
        columns = ",".join(assignments)
        condition: tuple[object, ...] = (root,)
        where = "root=?"
        if _expected_snapshot is not None:
            from .preprocess_phases import _SNAPSHOT_GUARD, _snapshot_args
            if root != _expected_snapshot["root"]:
                return False
            where = _SNAPSHOT_GUARD
            condition = _snapshot_args(_expected_snapshot)
            if _recheck_denied_rag:
                where += " AND paused=0 AND status IN ('queued','running') AND retry_after<=?"
                condition += (values["updated_at"],)
        if _expected_inventory_generation is not None:
            # Never park a newer watch reconciliation behind an older scan.
            where += " AND inventory_request_generation=?"
            condition += (_expected_inventory_generation,)
        if _expected_registration is not None:
            if _expected_snapshot is None:
                where += " AND registered_at=? AND workspace=?"
                condition += _expected_registration
            elif project_registration(_expected_snapshot) != _expected_registration:
                return False
        applied = self._write_retry(
            lambda con: con.execute(f"UPDATE projects SET {columns} WHERE {where}", (*params, *condition)).rowcount,
            actor_priority=actor_priority,
        )
        if not applied:
            return False
        if complete_transition and not dirty_before_complete and self._dirty_paths_pending(root):
            # Close the race where an event arrives after the first in-memory
            # check but before the completion update reaches SQLite.
            now = services_module.time.time()
            if _expected_snapshot is not None:
                # The guarded update above advanced this snapshot to complete.
                condition = _snapshot_args(_expected_snapshot, phase="complete")
                if _expected_inventory_generation is not None:
                    condition += (_expected_inventory_generation,)
            self._write_retry(lambda con: con.execute(
                "UPDATE projects SET status='queued',phase='inventory',next_check_at=0,updated_at=? "
                f"WHERE {where} AND paused=0", (now, *condition),
            ))
        self._invalidate_status_cache()
        return True

    def _mark_step_recovered(self, root: str, registration: Registration | None = None) -> None:
        """Clear transient failure state after a preprocessing step succeeds."""
        from . import preprocess as services_module
        current = self._project_row(root)
        if current is None or (registration is not None and project_registration(current) != registration):
            return
        # A step can make progress by persisting an intentional wait. Preserve
        # its reason and retry deadline instead of immediately clearing them.
        if (current["status"] in {"waiting", "paused"} or current["paused"]
                or (current["status"] == "queued" and float(current["retry_after"] or 0) > services_module.time.time())
                or current["last_error"] in {"project_cleanup_pending", "checkpoint_outcome_unknown"}):
            return
        try:
            stats = services_module.json.loads(str(current["stats_json"] or "{}"))
        except (TypeError, ValueError, services_module.json.JSONDecodeError):
            return
        if not isinstance(stats, dict):
            return
        if not current["last_error"] and not current["retry_after"] and "consecutive_errors" not in stats:
            return
        stats.pop("consecutive_errors", None)
        # A pause, cleanup or newer failure may have arrived after the read.
        # Clear only the exact checkpoint that this successful step observed.
        changed = self._write_retry(lambda con: con.execute(
            "UPDATE projects SET last_error=NULL,retry_after=0,stats_json=?,updated_at=? "
            "WHERE root=? AND registered_at=? AND workspace=? AND paused=0 AND status IS ? AND last_error IS ? "
            "AND retry_after IS ? AND stats_json IS ? AND phase IS ? "
            "AND inventory_request_generation IS ? AND updated_at IS ?",
            (services_module.json_dumps(stats, ensure_ascii=False, separators=(",", ":")),
             services_module.time.time(), root, current["registered_at"], current["workspace"],
             current["status"], current["last_error"],
             current["retry_after"], current["stats_json"], current["phase"],
             current["inventory_request_generation"], current["updated_at"]),
        ).rowcount, actor_priority=0)
        if changed:
            self._invalidate_status_cache()

    def _run_idle_database_maintenance(self) -> bool:
        """Run coarse derived-index maintenance from an existing idle worker turn."""
        from . import preprocess as services_module
        now = services_module.time.time()
        configured_maintenance_interval = max(300, int(self.cfg.get("db_maintenance_interval_seconds", 1800)))
        retry_interval = getattr(self, "_db_maintenance_retry_interval", None)
        maintenance_interval = (
            min(configured_maintenance_interval, retry_interval)
            if type(retry_interval) is int and retry_interval >= 300
            else configured_maintenance_interval
        )
        if self._yield():
            return False
        if now - self._last_db_maintenance < maintenance_interval:
            return self._cleanup_missing_projects_before_interval(now)
        if not self._db_maintenance_lock.acquire(blocking=False):
            return False
        try:
            return self._run_idle_database_maintenance_locked(
                now, configured_maintenance_interval, maintenance_interval
            )
        finally:
            self._db_maintenance_lock.release()

    def _run_idle_database_maintenance_locked(
        self, now: float, configured_maintenance_interval: int, maintenance_interval: int,
    ) -> bool:
        from . import preprocess as services_module
        next_maintenance_interval = configured_maintenance_interval
        try:
            with self._db_lock, services_module.closing(self._connect()) as con:
                # Prune orphan content cards not referenced by any active file and older than 30 days
                cutoff_30d = now - (30 * 86400)
                con.execute(
                    """DELETE FROM content_cards
                       WHERE accessed_at < ?
                         AND card_key NOT IN (SELECT DISTINCT card_key FROM file_refs WHERE card_key IS NOT NULL)""",
                    (cutoff_30d,),
                )
                con.execute(
                    """DELETE FROM content_lexical WHERE content_hash IN (
                           SELECT c.content_hash FROM content_lexical c WHERE c.updated_at < ?
                             AND NOT EXISTS (SELECT 1 FROM source_index s
                                  WHERE s.content_hash=c.content_hash AND s.text_origin='source')
                           ORDER BY c.updated_at,c.content_hash LIMIT 256
                       )""",
                    (cutoff_30d,),
                )
                con.execute("PRAGMA optimize")
                # A checkpoint cannot run inside the DELETE's write transaction.
                # Commit pruning first so a busy checkpoint cannot roll it back.
                con.commit()
                con.execute("BEGIN IMMEDIATE")
                repair_cursor = self._repair_attached_file_cards(con, now)
                con.commit()
                self._file_card_repair_cursor = repair_cursor
                con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except services_module.sqlite3.DatabaseError as maintenance_exc:
            services_module.logger.warning(
                "Preprocessing database maintenance skipped path=%s error_type=%s sqlite_error=%s error=%s",
                self.db_path, type(maintenance_exc).__name__,
                getattr(maintenance_exc, "sqlite_errorname", None), str(maintenance_exc),
            )
        for component in (self.code_index, self.deterministic, self.rag):
            try:
                if component is not None and hasattr(component, "optimize"):
                    component.optimize()
            except Exception as maintenance_exc:
                services_module.logger.debug("Derived-index optimization skipped (%s)", type(maintenance_exc).__name__)
        # Incremental vacuum can hold the code-index writer lock for seconds.
        # Keep it off the indexing path and run it only from this idle maintenance turn.
        enforce_budget = getattr(self.code_index, "enforce_size_limit", None)
        if callable(enforce_budget):
            try:
                with self._db_lock, services_module.closing(self._connect()) as con:
                    protected_roots = tuple(sorted(
                        str(row[0]) for row in con.execute(
                            "SELECT root FROM projects WHERE status='running'"
                        ).fetchall()
                    ))
                budget_result = enforce_budget(protected_roots=protected_roots, max_files=512)
                if not isinstance(budget_result, dict) or budget_result.get("success") is not True or budget_result.get("within_budget") is False:
                    next_maintenance_interval = min(maintenance_interval, 300)
                    services_module.logger.warning("Code-index size budget remains exceeded or could not be enforced")
            except Exception as maintenance_exc:
                services_module.logger.warning("Code-index size maintenance skipped (%s)", type(maintenance_exc).__name__)
        # cleanup_deleted_projects also performs the same bounded incremental vacuum.
        try:
            self._cleanup_deleted_projects_locked(prune_missing=False)
        except services_module.sqlite3.DatabaseError as cleanup_exc:
            services_module.logger.warning(
                "Deleted-project cleanup skipped path=%s error_type=%s sqlite_error=%s error=%s",
                self.db_path, type(cleanup_exc).__name__,
                getattr(cleanup_exc, "sqlite_errorname", None), str(cleanup_exc),
            )
        self.cleanup_orphaned_indexes()
        try:
            from .sqlite_support import clean_quarantined_files
            clean_quarantined_files(self.state_dir, max_age_seconds=86400 * 7)
        except Exception as clean_exc:
            services_module.logger.debug("Quarantined file cleanup skipped (%s)", type(clean_exc).__name__)
        self._last_db_maintenance = now
        self._db_maintenance_retry_interval = (
            next_maintenance_interval
            if next_maintenance_interval < configured_maintenance_interval
            else None
        )
        with self._stats_lock:
            self._stats["db_maintenance_runs"] = self._stats.get("db_maintenance_runs", 0) + 1
        return True

    def _cleanup_missing_projects_before_interval(self, now: float) -> bool:
        """Prune deleted roots on an idle turn without waiting for full DB maintenance."""
        from . import preprocess as services_module
        if not self._db_maintenance_lock.acquire(blocking=False):
            return False
        try:
            last_attempt = getattr(self, "_last_missing_project_cleanup_attempt", None)
            if last_attempt is not None and 0 <= now - last_attempt < 300:
                return False
            with self._db_lock, services_module.closing(self._connect()) as con:
                rows = con.execute("SELECT root,status,paused,last_error,next_check_at,retry_after FROM projects").fetchall()
            candidates = (
                row for row in rows
                if (not row["paused"] or (row["status"] == "error" and row["last_error"] == "project_cleanup_pending"))
                and not (row["status"] == "waiting" and (row["next_check_at"] or 0) > now)
            )
            if not any(
                self._project_root_state(str(row["root"])) in {"missing", "not_directory", "volume_unavailable"}
                or (not row["paused"] and self._project_waits_for_root(row)
                    and (row["retry_after"] or 0) <= now)
                for row in candidates
            ):
                return False
            # A partial cleanup must not postpone the full maintenance pass.
            self._last_missing_project_cleanup_attempt = now
            result = self._cleanup_deleted_projects_locked(prune_missing=False)
            if not isinstance(result, dict) or result.get("success") is not True:
                services_module.logger.warning("Deleted-project cleanup remains incomplete")
            return True
        except Exception as exc:
            self._last_missing_project_cleanup_attempt = now
            services_module.logger.warning(
                "Idle deleted-project cleanup failed (%s)", type(exc).__name__
            )
            return False
        finally:
            self._db_maintenance_lock.release()

    def search_project_business_logic(self, root: str, query: str, limit: int = 4, *,
                                      offset: int = 0, expected_revision: str | None = None,
                                      match_mode: str = "all") -> dict[str, Any]:
        """Search exact indexed pages or a bounded one-shot relevant task context."""
        from . import preprocess as services_module
        from .monotonic_deadline import current_deadline
        from .preprocess_cards import (
            _business_logic_page_digest, _business_logic_query_terms, _business_logic_terms, _project_business_logic_evidence,
            _refresh_project_business_logic_freshness,
        )

        terms = _business_logic_query_terms(query)
        if match_mode == "relevant":
            # Preserve the order of the caller's high-signal anchors when a
            # compound expands into more than eight indexed lexical terms.
            import re
            ordered = dict.fromkeys(word for word in re.findall(r"[^\W_]+", query.casefold(), re.UNICODE)
                                    if word in terms)
            terms = set(list(ordered)[:8])
        ranked = match_mode == "relevant"
        if (match_mode not in {"all", "relevant"} or (ranked and (offset or expected_revision))
                or not terms or len(terms) > 8 or type(limit) is not int or not 1 <= limit <= 8
                or type(offset) is not int or not 0 <= offset <= 10_000_000
                or (offset and not expected_revision)):
            return {"status": "invalid_query", "matches": [], "truncated": False}
        parent = current_deadline()

        def expired() -> bool:
            return parent is not None and parent.is_expired

        def deadline_result(*, not_started: bool = False) -> dict[str, Any]:
            return {"status": "request_deadline_exceeded", "matches": [], "truncated": True,
                    "search_deadline_exceeded": True,
                    **({"operation_not_started": True} if not_started else {})}

        if expired():
            return deadline_result(not_started=True)
        resolved = self._root(root)
        if expired():
            return deadline_result()
        placeholders = ",".join("?" for _ in terms)
        try:
            deadline = services_module.time.monotonic() + 1.0
            if parent is not None:
                deadline = min(deadline, parent.deadline)
            positions: dict[str, int] = {}
            catalog_revision = None
            with services_module.closing(self._read_connection(
                deadline=deadline,
            )) as con:
                # Rank ordinary task context by the number of matching
                # query anchors. One incidental term cannot admit a draft
                # when the task supplied multiple meaningful terms.
                minimum = min(2, len(terms)) if ranked else len(terms)
                comparison = ">=" if ranked else "="
                ordering = "t.matched DESC,f.path,t.input_digest" if ranked else "f.path,t.input_digest"
                sql = f"""WITH candidates AS (
                           SELECT path,input_digest,COUNT(*) AS matched FROM project_business_logic_terms
                           WHERE root=? AND term IN ({placeholders})
                           GROUP BY path,input_digest HAVING COUNT(*){comparison}?
                       )
                       SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model,p.input_digest,p.draft_json
                       FROM candidates t JOIN project_business_logic_pages p
                         ON p.root=? AND p.path=t.path AND p.input_digest=t.input_digest
                       JOIN file_refs f ON f.root=p.root AND f.path=p.path
                       LEFT JOIN content_cards c ON c.card_key=f.card_key ORDER BY {ordering}"""
                params = (resolved, *sorted(terms), minimum, resolved)
                # A context request only needs four drafts; bound source
                # revalidation to sixteen candidate pages plus a sentinel.
                candidate_limit = 16 if ranked else 64
                rows = con.execute(sql + " LIMIT ? OFFSET ?", (*params, candidate_limit + 1, offset)).fetchall()
                if expired():
                    return deadline_result()
                state = con.execute("SELECT card_json FROM project_cards WHERE root=?", (resolved,)).fetchone()
                search_revision = None
                if not ranked and not expired():
                    try:
                        search_revision = _business_search_revision(con, resolved, terms)
                    except (TypeError, TimeoutError, sqlite3.Error):
                        pass
                if expected_revision and search_revision != expected_revision:
                    if not search_revision and expired():
                        return deadline_result()
                    return {"status": "search_changed" if search_revision else "search_scan_budget_exceeded",
                            "matches": [], "truncated": True, "restart_query": f"business logic search {query}"}
                # Ordinary context consumes source citations, not public
                # source-page navigation or a resumable exact-search cursor.
                positions = {} if ranked else {str(row["path"]): -1 for row in rows[:64]}
                if positions and not expired():
                    try:
                        catalog_revision, _, _ = _business_catalog_page(con, resolved, -1, deadline, positions)
                    except (TimeoutError, sqlite3.OperationalError):
                        catalog_revision = None
            scan_status = "unknown"
            if state:
                try:
                    scan_status = services_module.json.loads(state["card_json"]).get(
                        "business_logic_page_scan", {},
                    ).get("status", "unknown")
                except (ValueError, TypeError, AttributeError):
                    pass
            matches = []
            stale = 0
            consumed = 0
            deadline_exhausted = False
            for row in rows[:candidate_limit]:
                if expired():
                    deadline_exhausted = True
                    break
                inventory = _project_business_logic_evidence(
                    resolved, [row], total_files=1, max_evidence=64, per_file_limit=64,
                )
                if expired():
                    deadline_exhausted = True
                    break
                inventory_digest = _business_logic_page_digest(inventory)
                if expired():
                    deadline_exhausted = True
                    break
                if inventory_digest != row["input_digest"]:
                    consumed += 1
                    stale += 1
                    continue
                saved = services_module.json.loads(row["draft_json"])
                if expired():
                    deadline_exhausted = True
                    break
                fresh = _refresh_project_business_logic_freshness(
                    resolved, saved, **({"deadline": parent.deadline} if parent is not None else {}),
                )
                if expired():
                    # A timed-out observation is not a stale source witness or
                    # a completed cursor row. Keep earlier admitted matches.
                    deadline_exhausted = True
                    break
                consumed += 1
                if not fresh:
                    stale += 1
                    continue
                # A source may change or become unavailable after inventory
                # admission. The refresh already removes unsupported claims;
                # count its typed partial/stale observation without discarding
                # any surviving current citations or issuing another read.
                if fresh.get("freshness") == "stale_or_unavailable":
                    stale += 1
                path_terms = _business_logic_terms(str(row["path"]))
                def claim_score(text: str) -> int:
                    return len(terms & _business_logic_terms(text))
                def relevant(text: str) -> bool:
                    if ranked:
                        return claim_score(text) >= minimum
                    return bool(claim_score(text)) or terms <= path_terms
                entities = fresh.get("entities", [])
                for group in ("rules", "processes", "entities", "relationships"):
                    if ranked:
                        scored = [(claim_score(" ".join(str(item.get(key, "")) for key in (
                            "title", "statement", "source_entity", "target_entity",
                        ))), index, item) for index, item in enumerate(fresh.get(group, []))]
                        fresh[group] = [item for score, index, item in sorted(scored, key=lambda row: (-row[0], row[1]))
                                        if score >= minimum][:8]
                    else:
                        fresh[group] = [item for item in fresh.get(group, []) if relevant(
                            " ".join(str(item.get(key, "")) for key in ("title", "statement", "source_entity", "target_entity")),
                        )][:8]
                endpoints = {str(item.get(key, "")).casefold() for item in fresh["relationships"]
                             for key in ("source_entity", "target_entity")}
                for entity in entities:
                    if str(entity.get("title", "")).casefold() in endpoints and entity not in fresh["entities"]:
                        fresh["entities"].append(entity)
                if not relevant(str(fresh.get("summary") or "")):
                    fresh.update(summary="", summary_evidence_ids=[])
                refs = set(fresh.get("summary_evidence_ids", []))
                for group in ("rules", "processes", "entities", "relationships"):
                    for item in fresh[group]:
                        refs.update(item.get("evidence_ids", []))
                fresh["evidence"] = [item for item in fresh["evidence"] if item["id"] in refs]
                if not refs:
                    continue
                match = {"path": row["path"], "business_logic": fresh}
                position = positions.get(str(row["path"]), -1)
                if catalog_revision and position >= 0:
                    match["source_query"] = f"business logic source page {position} {catalog_revision}"
                matches.append(match)
                if len(matches) >= limit:
                    break
            next_offset = offset + consumed
            more = consumed < len(rows)
            result = {"status": "request_deadline_exceeded" if deadline_exhausted and not matches else "available",
                    "matches": matches[:limit], "page_scan_status": scan_status,
                    "source_navigation": "available" if catalog_revision else "unavailable",
                    "stale_candidates": stale, "truncated": more or deadline_exhausted,
                    "pagination_status": "available" if search_revision else "unavailable",
                    **({"search_deadline_exceeded": True} if deadline_exhausted else {})}
            if ranked:
                result.update(match_mode="relevant", query_term_count=len(terms),
                              minimum_claim_overlap=minimum, pagination_status="not_requested")
            if more and search_revision:
                result["next_query"] = f"business logic search page {next_offset} {search_revision} {query}"
            return result
        except (services_module.sqlite3.Error, ValueError, TypeError, KeyError):
            if expired():
                return deadline_result()
            return {"status": "store_unavailable", "matches": [], "truncated": True}

    def project_business_logic_source_page(
        self, root: str, page: int, expected_revision: str | None = None,
    ) -> dict[str, Any]:
        """Browse one indexed file at a time beyond the overview evidence sample."""
        from . import preprocess as services_module
        from .preprocess_cards import (
            _business_logic_page_digest, _project_business_logic_evidence, _source_business_logic_candidates,
        )

        if type(page) is not int or not 0 <= page <= 10_000_000:
            return {"success": False, "status": "invalid_page", "business_logic": None}
        if expected_revision is not None and (
            not isinstance(expected_revision, str) or len(expected_revision) != 64
            or any(character not in "0123456789abcdef" for character in expected_revision)
        ):
            return {"success": False, "status": "invalid_revision", "business_logic": None}
        resolved = self._root(root)
        try:
            with services_module.closing(self._read_connection(
                deadline=services_module.time.monotonic() + 1.0,
            )) as con:
                # The read connection holds one snapshot for the catalog and selected card.
                revision, total, selected = _business_catalog_page(con, resolved, page, time.monotonic() + 1.0)
                if expected_revision is not None and revision != expected_revision:
                    return {"success": True, "status": "catalog_changed", "page": page,
                            "total_files": total, "catalog_revision": revision,
                            "restart_query": "business logic source page 0", "business_logic": None}
                if selected is None:
                    return {"success": True, "status": "no_page", "page": page, "total_files": total,
                            "catalog_revision": revision, "restart_query": "business logic source page 0",
                            "business_logic": None}
                row = con.execute(
                    """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                       FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                       WHERE f.root=? AND f.path=?""", (resolved, selected),
                ).fetchone()
            inventory = _project_business_logic_evidence(
                resolved, [row], total_files=total, max_evidence=64, per_file_limit=64,
            )
            draft = _source_business_logic_candidates(inventory, per_kind_limit=64)
            if inventory["evidence"]:
                digest = _business_logic_page_digest(inventory)
                with services_module.closing(self._read_connection(
                    deadline=services_module.time.monotonic() + 1.0,
                )) as con:
                    cached = con.execute(
                        "SELECT draft_json FROM project_business_logic_pages WHERE root=? AND path=? AND input_digest=?",
                        (resolved, row["path"], digest),
                    ).fetchone()
                if cached:
                    saved = services_module.json.loads(cached["draft_json"])
                    if isinstance(saved, dict) and saved.get("status") in {"generated_draft", "partial_evidence"}:
                        draft = {**saved, "evidence": inventory["evidence"], "coverage": inventory["coverage"]}
                    elif isinstance(saved, dict) and saved.get("synthesis_error"):
                        draft["synthesis_error"] = saved["synthesis_error"]
            return {"success": True, "status": "source_page", "page": page, "total_files": total,
                    "path": str(row["path"]), "next_page": page + 1 if page + 1 < total else None,
                    "catalog_revision": revision,
                    "restart_query": "business logic source page 0",
                    "next_query": f"business logic source page {page + 1} {revision}" if page + 1 < total else None,
                    "previous_query": f"business logic source page {page - 1} {revision}" if page > 0 else None,
                    "business_logic": draft}
        except TimeoutError:
            return {"success": False, "status": "catalog_scan_budget_exceeded", "business_logic": None}
        except (services_module.sqlite3.Error, ValueError, TypeError):
            return {"success": False, "status": "store_unavailable", "business_logic": None}

    def project_business_scenario_links(self, root: str, context: dict[str, Any],
                                        batch: int = 0, offset: int = 0,
                                        expected_revision: str | None = None) -> dict[str, Any]:
        """Browse bounded batches of indexed Python and Cucumber step definitions."""
        from . import preprocess as services_module
        from .preprocess_cards import _refresh_project_business_logic_freshness
        from .source_scenario_links import scenario_link_file_batch, scenario_step_links

        if type(batch) is not int or not 0 <= batch <= 1_250_000 or type(offset) is not int or not 0 <= offset <= 1_000_000:
            return {"status": "invalid_batch", "links": []}
        if expected_revision is None:
            expected_revision = context.get("catalog_revision")
        if expected_revision is not None and (
            not isinstance(expected_revision, str) or len(expected_revision) != 64
            or any(character not in "0123456789abcdef" for character in expected_revision)
        ):
            return {"status": "invalid_revision", "links": []}
        draft = context.get("business_logic") or {}
        evidence = [item for item in draft.get("evidence", []) if item.get("source_kind") == "scenario_expectation"]
        if not evidence:
            return {"status": "not_scenario", "links": []}
        resolved = self._root(root)
        try:
            with services_module.closing(self._read_connection(
                deadline=services_module.time.monotonic() + 1.0,
            )) as con:
                revision, _, _ = _business_catalog_page(
                    con, resolved, -1, services_module.time.monotonic() + 1.0,
                )
                if expected_revision is not None and revision != expected_revision:
                    return {"status": "catalog_changed", "links": [], "restart_query": "business logic source page 0"}
                rows = scenario_link_file_batch(con, resolved, batch)
            result = scenario_step_links(resolved, evidence, [(row["path"], row["content_hash"]) for row in rows[:8]], offset)
            fresh = _refresh_project_business_logic_freshness(resolved, draft)
            if not fresh or not all(item.get("id") in {e.get("id") for e in fresh.get("evidence", [])} for item in evidence):
                return {"status": "source_changed", "links": []}
            next_offset = result.pop("next_offset")
            next_position = (batch, next_offset) if next_offset is not None else (batch + 1, 0) if len(rows) > 8 else None
            return {"status": "available", **result, "batch": batch, "scanned_files": min(8, len(rows)),
                    "next_position": next_position}
        except (services_module.sqlite3.Error, OSError, TypeError, ValueError, KeyError):
            return {"status": "index_unavailable", "links": []}

    def project_business_logic_python_graph(self, root: str) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_python_graph import project_python_graph

        deadline = services_module.time.monotonic() + 5.0
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                return project_python_graph(con, self._root(root), deadline=deadline)
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
            return {"status": "store_unavailable", "relationships": [], "evidence": []}

    def project_business_logic_csharp_graph(self, root: str) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_csharp_graph import project_csharp_graph

        deadline = services_module.time.monotonic() + 15.0
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                return project_csharp_graph(con, self._root(root), deadline=deadline)
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
            return {"status": "store_unavailable", "relationships": [], "evidence": []}

    def project_business_logic_rust_graph(self, root: str) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_rust_graph import project_rust_graph

        deadline = services_module.time.monotonic() + 15.0
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                return project_rust_graph(con, self._root(root), deadline=deadline)
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
            return {"status": "store_unavailable", "relationships": [], "evidence": []}

    def project_business_logic_go_graph(self, root: str) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_go_graph import project_go_graph

        deadline = services_module.time.monotonic() + 15.0
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                return project_go_graph(con, self._root(root), deadline=deadline)
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
            return {"status": "store_unavailable", "relationships": [], "evidence": []}

    def project_business_logic_php_graph(self, root: str) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_php_graph import project_php_graph

        deadline = services_module.time.monotonic() + 15.0
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                return project_php_graph(con, self._root(root), deadline=deadline)
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
            return {"status": "store_unavailable", "relationships": [], "evidence": []}

    def project_business_logic_javascript_graph(self, root: str) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_js_graph import project_js_graph

        deadline = services_module.time.monotonic() + 15.0
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                return project_js_graph(con, self._root(root), deadline=deadline)
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
            return {"status": "store_unavailable", "relationships": [], "evidence": []}

    def project_business_logic_sql_graph(self, root: str) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_sql_graph import project_sql_graph

        deadline = services_module.time.monotonic() + 5.0
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                return project_sql_graph(con, self._root(root), deadline=deadline)
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
            return {"status": "store_unavailable", "relationships": [], "evidence": []}

    def project_business_logic_draft(self, root: str) -> dict[str, Any]:
        """Read only the project draft without loading unrelated context cards."""
        from . import preprocess as services_module

        resolved = self._root(root)
        try:
            with services_module.closing(self._read_connection(
                deadline=services_module.time.monotonic() + 1.0,
            )) as con:
                row = con.execute(
                    """SELECT length(CAST(card_json AS BLOB)),
                              CASE WHEN length(CAST(card_json AS BLOB)) <= 1048576
                                   THEN json_valid(card_json) END,
                              CASE WHEN length(CAST(card_json AS BLOB)) <= 1048576
                                   AND json_valid(card_json)
                                   THEN json_extract(card_json, '$.business_logic') END
                       FROM project_cards WHERE root=?""", (resolved,),
                ).fetchone()
            if row is None:
                return {"success": True, "status": "no_project_card", "business_logic": None}
            if row[0] is None or row[0] > 1048576:
                return {"success": False, "status": "card_too_large", "business_logic": None}
            if row[1] != 1:
                return {"success": False, "status": "invalid_card", "business_logic": None}
            draft = services_module.json.loads(row[2]) if row[2] else None
            return {"success": True, "status": "available" if isinstance(draft, dict) else "no_draft",
                    "business_logic": draft if isinstance(draft, dict) else None}
        except (services_module.sqlite3.Error, ValueError, TypeError):
            return {"success": False, "status": "store_unavailable", "business_logic": None}

    def lookup(
        self, root: str, query: str, limit: int = 5, *, deadline: float | None = None,
    ) -> dict[str, Any]:
        """Return optional context without letting a transient read block its caller."""
        from . import preprocess as services_module
        try:
            deadline = deadline if deadline is not None else services_module.time.monotonic() + 1.0
            result = self._lookup_cards(root, query, limit, deadline=deadline)
            project = result.get("project")
            if isinstance(project, dict) and isinstance(project.get("business_logic"), dict):
                from .preprocess_cards import _refresh_project_business_logic_freshness

                fresh = _refresh_project_business_logic_freshness(self._root(root), project["business_logic"], deadline=deadline)
                if fresh is None:
                    project.pop("business_logic", None)
                else:
                    project["business_logic"] = fresh
            return result
        except services_module.sqlite3.Error as exc:
            services_module.logger.debug(
                "Preprocessing context read unavailable (%s)", type(exc).__name__,
            )
            return {
                "success": True, "root": self._root(root), "project": {},
                "modules": [], "files": [], "capsules": [], "preprocessed": False,
                "context_revision": "cold", "degraded": True,
                "warning": "preprocessing context read unavailable",
            }

    def _lookup_cards(
        self, root: str, query: str, limit: int, *, deadline: float | None = None,
    ) -> dict[str, Any]:
        """Return tiny precomputed context without scanning hundreds of cards in Python."""
        from . import preprocess as services_module
        from .preprocess_card_store import path_file_card_identity_matches
        resolved = self._root(root)
        terms = set(self.repo_tools._terms(query))
        deadline = deadline if deadline is not None else services_module.time.monotonic() + 1.0
        revision = self.context_revision(resolved, deadline=deadline)
        cache_key = services_module.stable_hash({"root": resolved, "query": " ".join(sorted(terms)) or str(query).lower().strip(), "limit": int(limit)})
        now = services_module.time.time()
        with self._lookup_cache_lock:
            cached = self._lookup_cache.get(cache_key)
            if cached and cached[1] == revision and now - cached[0] <= self._lookup_cache_ttl:
                return services_module.copy.deepcopy(cached[2])

        with services_module.closing(self._read_connection(deadline=deadline)) as con:
            project_row = con.execute("SELECT card_json,revision_hash FROM project_cards WHERE root=?", (resolved,)).fetchone()
            module_rows = con.execute("SELECT module,card_json FROM module_cards WHERE root=?", (resolved,)).fetchall()
            # Let SQLite narrow candidate cards. This avoids JSON-decoding up to 800
            # cards for every local-model/tool request on a warm repository.
            term_list = list(sorted(terms))[:8]
            if term_list:
                clauses = []
                params: list[Any] = [resolved]
                for term in term_list:
                    clauses.append("(lower(f.path) LIKE ? OR lower(c.card_json) LIKE ?)")
                    needle = "%" + term.lower() + "%"
                    params.extend([needle, needle])
                params.append(max(40, min(160, int(self.cfg.get("lookup_candidate_cards", 120)))))
                file_rows = con.execute(
                    "SELECT f.path,f.content_hash,c.card_json,c.card_key,c.model,c.analyzer_version FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND (" + " OR ".join(clauses) + ") ORDER BY f.last_accessed_at DESC,f.updated_at DESC LIMIT ?",
                    tuple(params),
                ).fetchall()
            else:
                file_rows = con.execute(
                    "SELECT f.path,f.content_hash,c.card_json,c.card_key,c.model,c.analyzer_version FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? ORDER BY f.last_accessed_at DESC,f.updated_at DESC LIMIT ?",
                    (resolved, max(20, min(80, int(self.cfg.get("lookup_candidate_cards", 80))))),
                ).fetchall()
            capsule_rows = con.execute("SELECT query,capsule_json FROM task_capsules WHERE root=? ORDER BY updated_at DESC LIMIT 32", (resolved,)).fetchall()
        file_rows = [r for r in file_rows if path_file_card_identity_matches(
            str(r["card_key"]), str(r["content_hash"]), str(r["model"]), resolved, str(r["path"]),
        )]

        project: dict[str, Any] = {}
        if project_row:
            try:
                decoded_project = services_module.json.loads(project_row["card_json"] or "{}")
            except (services_module.json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
                services_module.logger.debug(
                    "Skipping invalid preprocessing card (kind=project, error_type=%s)",
                    type(exc).__name__,
                )
            else:
                if isinstance(decoded_project, dict):
                    project = decoded_project
                else:
                    services_module.logger.debug(
                        "Skipping invalid preprocessing card (kind=project, value_type=%s)",
                        type(decoded_project).__name__,
                    )
        modules: list[tuple[str, str, dict[str, Any]]] = []
        for row in module_rows:
            try:
                card = services_module.json.loads(row["card_json"] or "{}")
            except (services_module.json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
                services_module.logger.debug(
                    "Skipping invalid preprocessing card (kind=module, error_type=%s)",
                    type(exc).__name__,
                )
                continue
            if not isinstance(card, dict):
                services_module.logger.debug(
                    "Skipping invalid preprocessing card (kind=module, value_type=%s)",
                    type(card).__name__,
                )
                continue
            name = str(row["module"]).lower()
            blob = name + " " + services_module.json_dumps(card, ensure_ascii=False).lower()
            modules.append((name, blob, {"module": row["module"], **card}))
        scored_files: list[tuple[int, dict[str, Any]]] = []
        for row in file_rows:
            try:
                card = services_module.json.loads(row["card_json"] or "{}")
            except (services_module.json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
                services_module.logger.debug(
                    "Skipping invalid preprocessing card (kind=file, error_type=%s)",
                    type(exc).__name__,
                )
                continue
            if not isinstance(card, dict):
                services_module.logger.debug(
                    "Skipping invalid preprocessing card (kind=file, value_type=%s)",
                    type(card).__name__,
                )
                continue
            if (row["model"] == "deterministic-stub"
                    and row["analyzer_version"] != services_module.PREPROCESS_ANALYZER_VERSION):
                card["epistemic_class"] = "unknown"
            blob = (str(row["path"]) + " " + services_module.json_dumps(card, ensure_ascii=False)).lower()
            score = sum(3 for t in terms if t in str(row["path"]).lower()) + sum(1 for t in terms if t in blob)
            if score or not terms:
                scored_files.append((score, {"path": row["path"], **card}))
        scored_files.sort(key=lambda x: (-x[0], x[1]["path"]))
        scored_capsules: list[tuple[int, dict[str, Any]]] = []
        for row in capsule_rows:
            try:
                capsule = services_module.json.loads(row["capsule_json"] or "{}")
            except (services_module.json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
                services_module.logger.debug(
                    "Skipping invalid preprocessing card (kind=capsule, error_type=%s)",
                    type(exc).__name__,
                )
                continue
            if not isinstance(capsule, dict):
                services_module.logger.debug(
                    "Skipping invalid preprocessing card (kind=capsule, value_type=%s)",
                    type(capsule).__name__,
                )
                continue
            capsule_query = str(row["query"])
            capsule["modules"] = self._matching_module_cards(
                modules, set(self.repo_tools._terms(capsule_query)), 3,
            )
            blob = (capsule_query + " " + services_module.json_dumps(capsule, ensure_ascii=False)).lower()
            score = sum(3 for t in terms if t in str(row["query"]).lower()) + sum(1 for t in terms if t in blob)
            if score:
                scored_capsules.append((score, capsule))
        scored_capsules.sort(key=lambda x: -x[0])
        result = {
            "success": True, "root": resolved, "project": project,
            "modules": self._matching_module_cards(modules, terms, max(1, min(limit, 4))),
            "files": [x[1] for x in scored_files[: max(1, limit)]],
            "capsules": [x[1] for x in scored_capsules[:2]],
            "preprocessed": bool(project_row or file_rows or capsule_rows),
            "context_revision": revision,
        }
        with self._lookup_cache_lock:
            if len(self._lookup_cache) >= 1024:
                oldest = min(self._lookup_cache.items(), key=lambda x: x[1][0])[0]
                self._lookup_cache.pop(oldest, None)
            self._lookup_cache[cache_key] = (now, revision, result)
        return services_module.copy.deepcopy(result)

    def compact_context(self, root: str, query: str, max_chars: int = 3500) -> str:
        from . import preprocess as services_module
        found = self.lookup(root, query, limit=int(self.cfg.get("lookup_file_cards", 5)))
        if not found.get("preprocessed"):
            return ""
        payload = {
            "project": found.get("project", {}),
            "modules": found.get("modules", []),
            "files": found.get("files", []),
            "capsules": found.get("capsules", []),
        }
        budget = max(256, int(max_chars))
        text = services_module.json_dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(text) <= budget:
            # Preserve the exact existing serialization for a complete payload.
            def reject_constant(value: str) -> None:
                raise ValueError(f"Non-finite JSON constant: {value}")
            try:
                services_module.json.loads(text, parse_constant=reject_constant)
            except ValueError:
                pass
            else:
                return text

        # A clipped JSON string is neither structured nor meaningful evidence.
        # Keep each card whole (including provenance), in its existing rank
        # order. Query-ranked file cards take priority over broad project data.
        omitted = {
            "project": int(bool(payload["project"])),
            **{key: len(payload[key]) for key in ("modules", "files", "capsules")},
        }
        packed: dict[str, Any] = {
            "project": {}, "modules": [], "files": [], "capsules": [],
            "omitted_cards": omitted,
        }

        def render() -> str:
            return services_module.json_dumps(
                packed, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
            )

        def fits() -> bool:
            try:
                return len(render()) <= budget
            except (TypeError, ValueError):
                return False

        for key in ("files", "modules", "capsules"):
            for card in payload[key]:
                packed[key].append(card)
                omitted[key] -= 1
                if not fits():
                    packed[key].pop()
                    omitted[key] += 1
        if payload["project"]:
            packed["project"] = payload["project"]
            omitted["project"] = 0
            if not fits():
                packed["project"] = {}
                omitted["project"] = 1
        return render()

    def live_counters(self) -> dict[str, Any]:
        """Sample process-local work without reading the registry or model state."""
        with self._stats_lock:
            counters = {key: value for key, value in self._stats.items()
                        if type(value) is int and value >= 0}
            sampled_at = time.time()
        # The public live-status projection owns the explicit field allowlist
        # and suppresses all process-wide counters for scoped repositories.
        return {"scope": "process_local_since_hub_start",
                "sampled_at": sampled_at, "counters": counters}

    def stats(self) -> dict[str, Any]:
        from . import preprocess as services_module
        now_mono = services_module.time.monotonic()
        if not hasattr(self, "_stats_summary_cache"):
            self._stats_summary_cache: dict[str, _StatsSummary] = {}
        cached = self._stats_summary_cache.get("summary")
        if cached and now_mono - cached["time"] < 3.0:
            return dict(cached["data"])
        with self._stats_lock:
            stats = dict(self._stats)
        try:
            with services_module.closing(self._connect()) as con:
                projects = int(con.execute("SELECT COUNT(*) FROM projects").fetchone()[0])
                active_projects = int(con.execute("SELECT COUNT(*) FROM projects WHERE paused=0").fetchone()[0])
                paused_projects = int(con.execute("SELECT COUNT(*) FROM projects WHERE paused=1").fetchone()[0])
                waiting_projects = int(con.execute("SELECT COUNT(*) FROM projects WHERE paused=0 AND status='waiting'").fetchone()[0])
                processing_projects = int(con.execute("SELECT COUNT(*) FROM projects WHERE paused=0 AND status IN ('queued','running','error') AND phase<>?", (self.PHASES[-1],)).fetchone()[0])
                cards = int(con.execute("SELECT COUNT(*) FROM content_cards").fetchone()[0])
                refs = int(con.execute("SELECT COUNT(*) FROM file_refs").fetchone()[0])
                modules = int(con.execute("SELECT COUNT(*) FROM module_cards").fetchone()[0])
                source_files = int(con.execute("SELECT COUNT(*) FROM source_index").fetchone()[0])
                capsules = int(con.execute("SELECT COUNT(*) FROM task_capsules").fetchone()[0])
            stats.update({"enabled": self.enabled, "paused": self._paused.is_set(), "projects": projects, "active_projects": active_projects, "processing_projects": processing_projects, "max_preprocessing_projects": self._project_limit(), "waiting_projects": waiting_projects, "paused_projects": paused_projects, "content_cards": cards, "file_refs": refs, "module_cards": modules, "source_index_files": source_files, "task_capsules": capsules})
            self._stats_summary_cache["summary"] = {"time": now_mono, "data": stats}
            return stats
        except Exception:
            return stats
