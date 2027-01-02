from __future__ import annotations

import io
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from .preprocess_state import PreprocessState, Registration, project_registration
from .preprocess_write_actor import BatchRolledBackError, WriteOutcomeUnknown
from .preprocess_controls import (
    CPU_INDEX_REDIRECT_SQL, OLDEST_FIRST_AFTER_SECONDS, OLDEST_FIRST_ORDER, structured_synthesis_disabled,
)
from .preprocess_card_store import (
    ENRICHABLE_DETERMINISTIC_MODELS,
    FILE_CARD_ENRICHMENT_BLOCKED,
)


if TYPE_CHECKING:
    from watchdog.observers.api import BaseObserver


_GPU_WORKER_PHASES = ("rag", "files", "file_card_enrichment", "modules", "project", "hot_queries")


# A project can be removed and re-registered at the same path while a
# separate RAG database is being probed. Recheck the selected checkpoint
# on every outcome, including a failed probe's backoff.
_COMPLETED_RAG_GUARD = (
    "root=? AND registered_at=? AND workspace=? AND generation=? "
    "AND inventory_completed_generation=? AND inventory_request_generation=? "
    "AND updated_at=? AND next_check_at=? AND paused=0 AND retry_after<=? "
    "AND status='complete' AND phase='complete'"
)


def _completed_rag_snapshot(project: sqlite3.Row, now: float) -> tuple[Any, ...]:
    return (
        project["root"], project["registered_at"], project["workspace"], project["generation"],
        project["inventory_completed_generation"], project["inventory_request_generation"],
        project["updated_at"], project["next_check_at"], now,
    )


class _DeferredUpdates(TypedDict):
    status: str
    last_error: str
    retry_after: float
    actor_priority: int
    stats_json: NotRequired[str]


def _use_iocp_preprocess_watcher() -> bool:
    import sys
    return sys.platform == "win32"


class _IOCPPreprocessObserver:
    """Adapt native Windows notifications to the preprocessing handler."""

    def __init__(self) -> None:
        self._watches: dict[str, Any] = {}
        self._retired: list[Any] = []

    def start(self) -> None:
        pass

    def covers(self, root: str) -> bool:
        watch = self._watches.get(root)
        return bool(watch and watch.ready.is_set() and (
            not hasattr(watch.watcher, "is_ready") or watch.watcher.is_ready()
        ))

    def refresh(self, root: str) -> None:
        watch = self._watches.get(root)
        refresh = getattr(watch.watcher, "refresh", None) if watch else None
        if callable(refresh):
            refresh()

    def schedule(self, handler: Any, path: str, recursive: bool) -> Any:
        import threading
        from types import SimpleNamespace
        from .iocp_file_watcher import IOCPFileWatcher

        ready = threading.Event()
        initial = threading.Event()
        watch = SimpleNamespace(ready=ready, watcher=None, armed_once=False, loss_reported=False)

        def receive(event: Any) -> None:
            action = event.action
            try:
                if action == "watcher_error":
                    ready.clear()
                    watch.loss_reported = True
                    initial.set()
                    handler.on_events_lost(event)
                elif action == "rescan_required":
                    ready.clear()
                    watch.loss_reported = True
                    handler.on_events_lost(event)
                elif action == "watcher_rearmed":
                    if watch.armed_once and not watch.loss_reported:
                        handler.on_events_lost(event)
                    watch.armed_once = True
                    watch.loss_reported = False
                    ready.set()
                    initial.set()
                else:
                    kind = {"renamed_old": "deleted", "renamed_new": "created"}.get(action, action)
                    # Directory notifications lack a type. Structural changes
                    # conservatively reconcile the subtree, including deletions.
                    is_directory = Path(event.path).is_dir()
                    handler.on_any_event(SimpleNamespace(event_type=kind, src_path=event.path,
                                                        dest_path="", is_directory=is_directory))
                    if kind == "deleted" and not is_directory:
                        # Windows does not identify deleted directories. Filter
                        # ignored paths before requesting an ordinary inventory.
                        handler._preprocessor.notify_directory_changed(path, [event.path], content_recheck=False)
            except Exception:
                ready.clear()
                initial.set()
                handler._preprocessor._defer_watch_reconciliation(path, content_recheck=True)

        preprocessor = getattr(handler, "_preprocessor", None)
        state_dir = getattr(preprocessor, "state_dir", None)
        if (recursive and state_dir is not None
                and Path(state_dir).resolve().parent == Path(path).resolve()):
            from .iocp_preprocess_tree import IOCPPreprocessTree

            ignored = set(getattr(getattr(preprocessor, "repo_tools", None), "ignore_dirs", ()))
            # Hub installation output is excluded by this repository’s .gitignore.
            ignored.add("artifacts")
            watch.watcher = IOCPPreprocessTree(path, str(state_dir), receive,
                                               watcher_factory=IOCPFileWatcher, ignored_names=ignored)
        else:
            watch.watcher = IOCPFileWatcher(path, recursive=recursive, callback=receive,
                                            notify_initial_arm=True, queue_events=False)
        self._watches[path] = watch
        try:
            watch.watcher.start()
            if not initial.wait(3.0) or not ready.is_set():
                raise OSError("Windows directory watch did not arm")
        except Exception:
            self._watches.pop(path, None)
            watch.watcher.stop()
            raise
        return watch

    def unschedule(self, watch: Any) -> None:
        for path, current in list(self._watches.items()):
            if current is watch:
                self._watches.pop(path, None)
        watch.ready.clear()
        watch.watcher.stop()
        self._retired.append(watch.watcher)
        self.join(timeout=0)

    def stop(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        watches = list(self._watches.values())
        self._watches.clear()
        for watch in watches:
            watch.ready.clear()
        if watches:
            # Each native stop signals its worker and waits briefly. Stop
            # independent workers concurrently to avoid serial shutdown delays.
            with ThreadPoolExecutor(max_workers=min(16, len(watches))) as pool:
                list(pool.map(lambda watch: watch.watcher.stop(), watches))
            self._retired.extend(watch.watcher for watch in watches)

    def join(self, timeout: float = 0) -> None:
        import time

        deadline = time.monotonic() + timeout
        remaining = []
        for watcher in self._retired:
            thread = getattr(watcher, "_thread", None)
            if thread is not None and thread.is_alive():
                thread.join(max(0.0, deadline - time.monotonic()))
                if thread.is_alive():
                    remaining.append(watcher)
        self._retired = remaining


class PreprocessSchedulerMixin(PreprocessState):
    _iocp_preprocess_observer: _IOCPPreprocessObserver | None

    def _watcher_covers(self, root: str) -> bool:
        if not (getattr(self, "_watcher_active", False)
                and root in getattr(self, "_watched_roots", frozenset())):
            return False
        observer = getattr(self, "_iocp_preprocess_observer", None)
        if observer is not None and not observer.covers(root):
            return False
        with self._dirty_lock:
            return not getattr(self, "_missed_watch_events", {}).get(root, 0)

    @staticmethod
    def _is_selection_io_error(exc: Exception) -> bool:
        code = getattr(exc, "sqlite_errorcode", None)
        return isinstance(exc, sqlite3.OperationalError) and isinstance(code, int) and (code & 255) == sqlite3.SQLITE_IOERR

    @staticmethod
    def _scheduler_order(now: float) -> tuple[str, tuple[float, ...]]:
        """Share bounded age, activity, and phase ordering across workers."""
        return (
            f"""{OLDEST_FIRST_ORDER},
               CASE WHEN status='queued' AND last_requested_at>=? AND last_requested_at>=updated_at THEN 0 ELSE 1 END,
               CASE WHEN status='queued' AND last_requested_at>=? AND last_requested_at>=updated_at THEN last_requested_at END DESC,
               CASE WHEN updated_at<=? THEN 0 ELSE 1 END,
               CASE WHEN updated_at<=? AND last_requested_at>=? THEN 0 ELSE 1 END,
               CASE WHEN updated_at<=? AND last_requested_at>=? THEN last_requested_at END DESC,
               CASE WHEN last_requested_at>=? THEN 0 ELSE 1 END,
               CASE phase
                   WHEN 'inventory' THEN 0 WHEN 'hash' THEN 1
                   WHEN 'code_index' THEN 2 WHEN 'deterministic' THEN 3
                   WHEN 'lexical' THEN 4 WHEN 'rag' THEN 5
                   WHEN 'files' THEN 6 WHEN 'serena_optional' THEN 7
                   WHEN 'modules' THEN 8 WHEN 'project' THEN 9
                   WHEN 'hot_queries' THEN 10 WHEN 'file_card_enrichment' THEN 11
                   WHEN 'diagnostics' THEN 12 ELSE 13 END,
               force_refresh DESC,
               CASE WHEN last_requested_at>=? THEN 0 ELSE 1 END,
               updated_at-CASE WHEN last_requested_at>=? THEN 60 ELSE 0 END ASC,
               CASE status WHEN 'queued' THEN 0 WHEN 'running' THEN 1 ELSE 2 END,
               root ASC""",
            (now - OLDEST_FIRST_AFTER_SECONDS,
             now - 300.0, now - 300.0, now - 300.0, now - 300.0,
             now - 300.0, now - 300.0, now - 300.0, now - 86_400.0,
             now - 60.0, now - 300.0),
        )

    def _occupied_project_slots(self, con: sqlite3.Connection) -> int:
        """Count admitted projects and owners finishing a checkpoint exactly once."""
        from . import preprocess as services_module

        roots = {row[0] for row in con.execute(
            "SELECT root FROM projects WHERE paused=0 AND status IN ('queued','running') AND phase<>?",
            (self.PHASES[-1],),
        )}
        guard = getattr(self, "_step_locks_guard", None)
        with guard if guard is not None else services_module.nullcontext():
            roots.update(root for root, lock in getattr(self, "_step_locks", {}).items() if lock.locked())
        return len(roots)

    def _selection_candidate_limit(self) -> int:
        # Locked roots cannot advance on this worker. Include enough candidates
        # to select an unowned root without exceeding the processing-slot limit.
        guard = getattr(self, "_step_locks_guard", None)
        if guard is None:
            return self._project_limit()
        with guard:
            locked = sum(lock.locked() for lock in self._step_locks.values())
        return self._project_limit() + locked

    def _first_available_completed(self, cursor: sqlite3.Cursor) -> sqlite3.Row | None:
        """Scan one ordered snapshot in pages, closing it before any update."""
        from . import preprocess as services_module

        with services_module.closing(cursor):
            page_size = max(1, self._selection_candidate_limit())
            while rows := cursor.fetchmany(page_size):
                candidate = self._first_unowned_project(rows)
                if candidate is not None:
                    return candidate
        return None

    def _next_cpu_project(self, *, rebalance: bool = True, cpu_index_only: bool = False) -> sqlite3.Row | None:
        from . import preprocess as services_module
        now = services_module.time.time()
        order_sql, order_params = self._scheduler_order(now)
        cpu_phases = tuple(sorted(self.CPU_INDEX_PHASES))
        watcher_active = bool(getattr(self, "_watcher_active", False))
        if rebalance:
            # A watcher queues only the first edit in a coalesced batch. If
            # that write timed out, a watched project has no periodic scan to
            # pick up the retained paths. Reconcile in the existing writer turn.
            with getattr(self, "_dirty_lock", services_module.nullcontext()):
                dirty_roots = [(root, now) for root, paths in getattr(self, "_dirty_paths", {}).items() if paths]
                pending_inventory_requests = dict(getattr(self, "_pending_inventory_requests", {}))
                pending_inventory_rechecks = dict(getattr(self, "_pending_inventory_rechecks", {}))
            inventory_recovery_needed = not getattr(self, "_inventory_recovery_checked", False)
            recover_inventory = inventory_recovery_needed or bool(dirty_roots or pending_inventory_requests)

            workspace_focus = self._take_bound_workspace_focus()

            def ordinary_rebalance(con: sqlite3.Connection, *, index_only: bool = False) -> None:
                if workspace_focus is not None:
                    self._rebalance_processing_slots(con, cpu_index_only=index_only, workspace_focus=workspace_focus)
                elif index_only:
                    self._rebalance_processing_slots(con, cpu_index_only=True)
                else:
                    self._rebalance_processing_slots(con)

            def recover_and_rebalance(con: sqlite3.Connection) -> dict[str, int]:
                con.executemany(
                    """UPDATE projects SET status='queued',phase='inventory',next_check_at=0,
                           retry_after=CASE WHEN phase='inventory' THEN 0 ELSE retry_after END
                       WHERE root=? AND paused=0 AND (
                           (phase='complete' AND status='complete' AND retry_after<=?)
                           OR (phase='inventory' AND status='waiting'
                               AND last_error='inventory_incomplete:oversized_file'
                               AND retry_after BETWEEN 0 AND 1.7976931348623157e308))""",
                    dirty_roots,
                )
                if inventory_recovery_needed:
                    # Previously parked stat errors have no retry timestamp.
                    # Never revive exhausted retries, paused rows or limit errors.
                    con.execute(
                        """UPDATE projects SET retry_after=?,next_check_at=?
                           WHERE paused=0 AND phase='inventory' AND status='waiting'
                             AND retry_after=0 AND next_check_at=0 AND last_error='inventory_incomplete:inventory_error'""",
                        (now + 30.0, now + 30.0),
                    )
                # Durable requests can outlive the in-memory watcher batch and
                # an in-flight step that finishes after the overflow callback.
                con.execute(
                    """UPDATE projects SET
                           status=CASE WHEN status IN ('complete','paused','waiting') THEN 'queued' ELSE status END,
                           phase=CASE WHEN status='waiting' AND inventory_completed_generation>0
                                          AND phase IN ('hash','code_index','deterministic','lexical','rag') THEN phase
                                      WHEN status IN ('complete','paused','waiting') THEN 'inventory' ELSE phase END,
                           next_check_at=CASE WHEN status IN ('complete','paused','waiting') THEN 0 ELSE next_check_at END,
                           retry_after=CASE WHEN status IN ('complete','paused','waiting') THEN 0 ELSE retry_after END
                       WHERE paused=0
                         AND inventory_request_generation>inventory_completed_generation
                         AND (status<>'waiting' OR retry_after<=?)
                         AND NOT (status='waiting' AND phase='inventory'
                                  AND instr(coalesce(last_error,''),'inventory_incomplete:')=1)""",
                    (now,),
                )
                for root, count in pending_inventory_requests.items():
                    cursor = con.execute(
                        """UPDATE projects SET
                               inventory_content_recheck_generation=CASE WHEN ? THEN inventory_request_generation+? ELSE inventory_content_recheck_generation END,
                               inventory_request_generation=inventory_request_generation+?,
                               status=CASE WHEN status IN ('complete','paused','waiting') THEN 'queued' ELSE status END,
                               phase=CASE WHEN status='waiting' AND inventory_completed_generation>0
                                              AND phase IN ('hash','code_index','deterministic','lexical','rag') THEN phase
                                          WHEN status IN ('complete','paused','waiting') THEN 'inventory' ELSE phase END,
                               next_check_at=CASE WHEN status IN ('complete','paused','waiting') THEN 0 ELSE next_check_at END,
                               retry_after=0,
                               updated_at=?
                           WHERE root=? AND paused=0""",
                        (int(bool(pending_inventory_rechecks.get(root))), count, count, now, root),
                    )
                    if cursor.rowcount:
                        con.execute("DELETE FROM external_index_state WHERE root=?", (root,))
                ordinary_rebalance(con)
                return pending_inventory_requests

            try:
                def rebalance_index_slots(con: sqlite3.Connection) -> dict[str, int]:
                    if recover_inventory:
                        pending = recover_and_rebalance(con)
                    else:
                        pending = {}
                    ordinary_rebalance(con, index_only=True)
                    return pending

                persist = rebalance_index_slots if cpu_index_only else (
                    recover_and_rebalance
                    if recover_inventory
                    else ordinary_rebalance
                )
                persisted_inventory_requests = self._write_retry(
                    persist,
                    actor_timeout=0.25,
                    actor_priority=0,
                )
                if recover_inventory:
                    self._inventory_recovery_checked = True
                if isinstance(persisted_inventory_requests, dict) and persisted_inventory_requests:
                    with getattr(self, "_dirty_lock", services_module.nullcontext()):
                        for root, persisted_count in persisted_inventory_requests.items():
                            pending_count = int(getattr(self, "_pending_inventory_requests", {}).get(root, 0))
                            remaining = max(0, pending_count - persisted_count)
                            if remaining:
                                self._pending_inventory_requests[root] = remaining
                            else:
                                self._pending_inventory_requests.pop(root, None)
                            rechecks = getattr(self, "_pending_inventory_rechecks", {})
                            remaining_rechecks = max(0, int(rechecks.get(root, 0)) - int(pending_inventory_rechecks.get(root, 0)))
                            if remaining_rechecks:
                                rechecks[root] = remaining_rechecks
                            else:
                                rechecks.pop(root, None)
                    self._invalidate_status_cache()
            except (TimeoutError, services_module._RetryablePreprocessingError):
                # Slot bookkeeping is advisory; a busy writer must not stall selection.
                pass
        with self._db_lock, services_module.closing(self._connect()) as con:
            rows = con.execute(
                """SELECT * FROM projects
                   WHERE paused=0 AND retry_after<=?
                     AND status IN ('queued','running')
                     AND phase IN ('inventory', 'hash', 'code_index', 'deterministic', 'lexical', 'rag', 'files', 'serena_optional', 'file_card_enrichment', 'modules', 'project', 'hot_queries', 'diagnostics')
                     AND (?=0 OR phase IN (""" + ",".join("?" for _ in cpu_phases) + f"""
                          ) OR {CPU_INDEX_REDIRECT_SQL}) """
                + "ORDER BY " + order_sql + " LIMIT ?",
                (now, int(cpu_index_only), *cpu_phases, *order_params, self._selection_candidate_limit()),
            ).fetchall()
            if rows:
                return self._first_unowned_project(rows)
            if cpu_index_only:
                return None
            if self._occupied_project_slots(con) >= self._project_limit():
                return None
            # Neither a policy change nor GPU admission produces a file event.
            # Rebuild a card with changed policy even while the GPU is busy:
            # the CPU step can publish source candidates and clear stale waits.
            disabled = structured_synthesis_disabled(self)
            pending = self._first_available_completed(con.execute(
                """SELECT p.*,
                          COALESCE(json_extract(CASE WHEN json_valid(c.card_json) THEN c.card_json END,
                                                '$.synthesis_disabled'), 0) <> ? AS policy_changed
                   FROM projects p JOIN project_cards c ON c.root=p.root
                   WHERE p.paused=0 AND p.retry_after<=? AND p.next_check_at<=?
                     AND p.status='complete' AND p.phase='complete'
                     AND (policy_changed OR json_extract(
                            CASE WHEN json_valid(c.card_json) THEN c.card_json END, '$.synthesis_pending')=1)
                   ORDER BY p.next_check_at,p.root""", (disabled, now, now),
            ))
            if pending is not None:
                if pending["policy_changed"] or not self._gpu_yield():
                    # Resume directly without restarting the entire inventory.
                    con.execute(
                        "UPDATE projects SET status='queued',phase='project',next_check_at=0,updated_at=? "
                        "WHERE root=? AND paused=0 AND retry_after<=? AND status='complete' "
                        "AND phase='complete' AND next_check_at=?",
                        (now, pending["root"], now, pending["next_check_at"]),
                    )
                    self._rebalance_processing_slots(con, preferred_root=pending["root"])
                    con.commit()
                    return None
                con.execute("UPDATE projects SET next_check_at=? WHERE root=? AND next_check_at=?",
                            (now + 30, pending["root"], pending["next_check_at"]))
                con.commit()
            # File watchers cannot observe extractor upgrades. Reconcile old
            # source scans separately without waking every full inventory.
            from .preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION
            from .repo_knowledge_discovery import source_business_scan_enabled

            cursor = getattr(self, "_business_scan_reconcile_cursor", "")
            scan_candidates = con.execute(
                """SELECT p.* FROM projects p JOIN project_cards c ON c.root=p.root
                   WHERE p.paused=0 AND p.retry_after<=? AND p.status='complete' AND p.phase='complete'
                     AND p.root>? AND (json_extract(CASE WHEN json_valid(c.card_json) THEN c.card_json END,
                         '$.business_source_scan.version') IS NOT ? OR json_extract(
                         CASE WHEN json_valid(c.card_json) THEN c.card_json END,
                         '$.business_source_scan.status') = 'authorization_unavailable')
                   ORDER BY p.root LIMIT 32""", (now, cursor, BUSINESS_SOURCE_SCAN_VERSION),
            ).fetchall()
            self._business_scan_reconcile_cursor = str(scan_candidates[-1]["root"]) if len(scan_candidates) == 32 else ""
            denied_until = getattr(self, "_business_scan_denied_until", None)
            if denied_until is None:
                self._business_scan_denied_until: dict[str, float] = {}
                denied_until = self._business_scan_denied_until
            if len(denied_until) >= 1024:
                denied_until.clear()
            for candidate in scan_candidates:
                candidate_root = str(candidate["root"])
                if denied_until.get(candidate_root, 0) > now:
                    continue
                if not source_business_scan_enabled(self.config, candidate_root):
                    denied_until[candidate_root] = now + 60
                    continue
                denied_until.pop(candidate_root, None)
                if self._first_unowned_project([candidate]) is None:
                    continue
                con.execute(
                    "UPDATE projects SET status='queued',phase='project',next_check_at=0,updated_at=? "
                    "WHERE root=? AND paused=0 AND retry_after<=? AND status='complete' AND phase='complete'",
                    (now, candidate["root"], now),
                )
                self._rebalance_processing_slots(con, preferred_root=candidate["root"])
                con.commit()
                return None
            # A healthy filesystem watcher queues only changed paths. Avoid waking
            # completed projects into a full-tree inventory while that signal is
            # available. Still reconcile completed RAG indexes on their existing
            # recheck cadence; chunk-store loss does not produce filesystem events.
            if not watcher_active:
                # Periodic inventory remains the fallback when watching is
                # disabled or unavailable.
                due_project = self._first_available_completed(con.execute(
                    """SELECT * FROM projects
                       WHERE paused=0 AND next_check_at<=? AND retry_after<=?
                         AND status='complete' AND phase='complete'
                       ORDER BY next_check_at,root""",
                    (now, now),
                ))
            else:
                # Projects beyond the OS watch budget still need periodic inventory.
                watched = tuple(sorted(getattr(self, "_watched_roots", frozenset())))
                if not watched:
                    watched_filter = ""
                else:
                    watched_filter = " AND root NOT IN (" + ",".join("?" for _ in watched) + ")"
                unwatched = self._first_available_completed(con.execute(
                    """SELECT * FROM projects WHERE paused=0 AND next_check_at<=? AND retry_after<=?
                       AND status='complete' AND phase='complete'""" + watched_filter +
                    " ORDER BY next_check_at,root", (now, now, *watched),
                ))
                if unwatched is not None:
                    return unwatched
        if not watcher_active:
            # Reconcile before inventory so unchanged files reach the RAG phase.
            return (self._reconcile_completed_rag_index(now, project=due_project, periodic_inventory=True)
                    if due_project is not None else None)
        return self._reconcile_completed_rag_index(now)

    def _reconcile_completed_rag_index(
        self, now: float, *, project: sqlite3.Row | None = None, periodic_inventory: bool = False,
    ) -> sqlite3.Row | None:
        """Requeue completed projects needing RAG repair, with bounded failure deferral."""
        from . import preprocess as services_module
        if self.rag is None:
            return project if periodic_inventory else None
        if project is None:
            with self._db_lock, services_module.closing(self._connect()) as con:
                project = self._first_available_completed(con.execute(
                    """SELECT root,registered_at,workspace,generation,next_check_at,updated_at,
                              inventory_completed_generation,inventory_request_generation
                       FROM projects
                       WHERE paused=0 AND retry_after<=? AND next_check_at<=?
                         AND status='complete' AND phase='complete'
                       ORDER BY next_check_at,root""",
                    (now, now),
                ))
        if project is None:
            return None

        try:
            return self._reconcile_completed_rag_candidate(project, now, periodic_inventory=periodic_inventory)
        except Exception as exc:
            interval = max(30, int(self.cfg.get("auto_recheck_seconds", 1800)))
            retry_at = now + min(300, interval)
            try:
                with self._db_lock, services_module.closing(self._connect()) as con:
                    con.execute(
                        "UPDATE projects SET next_check_at=?,updated_at=? WHERE " + _COMPLETED_RAG_GUARD,
                        (retry_at, services_module.time.time(), *_completed_rag_snapshot(project, now)),
                    )
                    con.commit()
            except Exception as defer_exc:
                services_module.logger.error(
                    "Completed RAG integrity retry scheduling failed (root=%s error=%s)",
                    project["root"], type(defer_exc).__name__,
                )
            services_module.logger.warning(
                "Completed RAG integrity check deferred (root=%s error=%s)",
                project["root"], type(exc).__name__,
            )
            return None

    def _reconcile_completed_rag_candidate(
        self, project: sqlite3.Row, now: float, *, periodic_inventory: bool = False,
    ) -> sqlite3.Row | None:
        from . import preprocess as services_module
        root = str(project["root"])
        workspace = str(project["workspace"])
        snapshot = _completed_rag_snapshot(project, now)
        semantic_rows: list[services_module.sqlite3.Row] = []
        rag_allowed = self._project_phase_allowed(root, "rag")
        if rag_allowed:
            with self._db_lock, services_module.closing(self._connect()) as con:
                semantic_rows = con.execute(
                    """SELECT path,content_hash FROM file_refs
                       WHERE root=? AND needs_hash=0 AND content_hash<>''
                       ORDER BY path""",
                    (root,),
                ).fetchall()
        deterministic = self.deterministic
        if deterministic is not None and self.cfg.get("skip_rag_for_deterministic_declarative", True):
            semantic_rows = [
                item for item in semantic_rows
                if deterministic.semantic_needed(root, str(item["path"]))
            ]
        semantic_paths = [str(item["path"]) for item in semantic_rows]
        if rag_allowed:
            indexed_paths = self.rag.indexed_paths(workspace=workspace, paths=semantic_paths)
            if not isinstance(indexed_paths, set):
                raise RuntimeError("RAG indexed-path check returned an invalid result")
            lexical_paths: set[str] = getattr(self.rag, "indexed_lexical_paths", lambda **_kwargs: set())(
                workspace=workspace, paths=semantic_paths,
            )
            if not isinstance(lexical_paths, set):
                raise RuntimeError("RAG lexical indexed-path check returned an invalid result")
            indexed_file_paths = (indexed_paths | lexical_paths).intersection(semantic_paths)
            indexed_chunk_paths = self.rag.indexed_chunk_paths(
                workspace=workspace, paths=sorted(indexed_file_paths),
            ) if indexed_file_paths else set()
            if not isinstance(indexed_chunk_paths, set):
                raise RuntimeError("RAG indexed-chunk check returned an invalid result")
        else:
            indexed_paths = set()
            indexed_file_paths = set()
            indexed_chunk_paths = set()
        hashes = {str(item["path"]): str(item["content_hash"]) for item in semantic_rows}
        missing_paths = [
            path for path in semantic_paths
            if path not in indexed_paths and path not in lexical_paths
        ]
        missing_paths.extend(
            path for path in sorted(indexed_file_paths - indexed_chunk_paths)
            if self._completed_rag_path_has_content(root, path)
        )
        if rag_allowed and not missing_paths:
            missing_paths = [
                path for path in self._rag_reindex_paths(root, workspace, limit=128) if path in hashes
            ]
        interval = max(30, int(self.cfg.get("auto_recheck_seconds", 1800)))
        updated_at = services_module.time.time()

        with self._db_lock, services_module.closing(self._connect()) as con:
            if missing_paths:
                cur = con.execute(
                    "UPDATE projects SET status='queued',phase='rag',next_check_at=0,updated_at=? "
                    "WHERE " + _COMPLETED_RAG_GUARD,
                    (updated_at, *snapshot),
                )
                if cur.rowcount != 1:
                    return None
                con.executemany(
                    """UPDATE file_refs SET rag_hash=NULL,updated_at=?
                       WHERE root=? AND path=? AND content_hash=? AND needs_hash=0""",
                    [(updated_at, root, path, hashes[path]) for path in missing_paths],
                )
            else:
                cur = con.execute(
                    "UPDATE projects SET next_check_at=?,updated_at=? WHERE " + _COMPLETED_RAG_GUARD,
                    (now + interval, updated_at, *snapshot),
                )
                if cur.rowcount != 1:
                    return None
            # Return only a row read inside this successful write transaction.
            selected: sqlite3.Row | None = None
            if missing_paths or periodic_inventory:
                selected = con.execute("SELECT * FROM projects WHERE root=?", (root,)).fetchone()
            con.commit()
            return selected

    @staticmethod
    def _completed_rag_path_has_content(root: str, relative_path: str) -> bool:
        """Distinguish lost chunks from indexed empty/whitespace-only files."""
        from . import preprocess as services_module
        root_path = services_module.Path(root).resolve(strict=True)
        relative = services_module.PureWindowsPath(relative_path)
        parts = relative.parts
        if relative.is_absolute() or relative.drive or not parts or any(
            part in {"", ".", ".."} for part in parts
        ):
            raise ValueError("RAG integrity path must stay relative to its project root")

        candidate = root_path
        try:
            for part in parts:
                candidate = candidate / part
                info = services_module.os.lstat(candidate)
                if services_module.stat.S_ISLNK(info.st_mode) or (
                    getattr(info, "st_file_attributes", 0)
                    & getattr(services_module.stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                ):
                    raise ValueError("RAG integrity path cannot traverse symlinks or junctions")
        except FileNotFoundError:
            return True
        if not services_module.stat.S_ISREG(info.st_mode):
            return True
        # Match the BOM-aware decoder used by RAG indexing. Reading UTF-16 as
        # UTF-8 makes whitespace-only files appear nonempty forever.
        from .rag import RAGStore
        try:
            fd, _ = RAGStore._safe_open_diagram(root_path, candidate)
        except FileNotFoundError:
            return True
        with services_module.os.fdopen(fd, "rb") as raw:
            prefix = raw.read(4)
            raw.seek(0)
            if prefix.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
                encoding = "utf-32"
            elif prefix.startswith((b"\xfe\xff", b"\xff\xfe")):
                encoding = "utf-16"
            else:
                encoding = "utf-8-sig"
            stream = io.TextIOWrapper(raw, encoding=encoding, errors="replace")
            for text in iter(lambda: stream.read(64 * 1024), ""):
                if "\x00" in text:
                    return False
                if text.strip():
                    return True
        return False

    def _next_gpu_project(self, *, rag_only: bool = False, warm_cards_only: bool = False) -> sqlite3.Row | None:
        from . import preprocess as services_module
        now = services_module.time.time()
        order_sql, order_params = self._scheduler_order(now)
        try:
            self._write_retry(self._rebalance_processing_slots, actor_timeout=0.25, actor_priority=0)
        except (TimeoutError, services_module._RetryablePreprocessingError):
            # Selection can proceed from the last durable slot allocation.
            pass
        with self._db_lock, services_module.closing(self._connect()) as con:
            # CPU phases have their own workers. They must not block ready
            # GPU work belonging to another project at the head of the queue.
            phase_params: tuple[Any, ...] = ()
            # Barrel cards are already deliberately deterministic; their ordinary
            # refresh must not keep the opportunistic warm worker spinning.
            card_models = tuple(model for model in ENRICHABLE_DETERMINISTIC_MODELS
                                if not warm_cards_only or model != "deterministic-barrel")
            card_placeholders = ",".join("?" for _ in card_models)
            if warm_cards_only:
                # A warm-only step must have a due provisional card. Do not select
                # a finished enrichment phase whose next work is module synthesis.
                if not self._file_card_enrichment_enabled():
                    return None
                phase_filter = f"""phase='file_card_enrichment' AND EXISTS (
                    SELECT 1 FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                    WHERE f.root=projects.root AND f.size<=? AND f.needs_hash=0
                    AND (f.card_key IS NULL OR c.model IN ({card_placeholders}))
                    AND NOT EXISTS (SELECT 1 FROM file_card_enrichment e
                      WHERE e.content_hash=f.content_hash AND e.model=? AND e.pipeline_version=?
                      AND e.status!='complete' AND {FILE_CARD_ENRICHMENT_BLOCKED})
                )"""
                phase_params = (int(self.cfg.get("file_card_max_bytes", 180000)),
                                *card_models, self._configured_preprocessing_model(),
                                self._file_card_pipeline_version(), now, now)
            elif rag_only:
                phase_filter = "phase='rag'"
            else:
                phase_params = _GPU_WORKER_PHASES
                phase_filter = "phase IN (" + ",".join("?" for _ in phase_params) + ")"
            def runnable_rows() -> list[sqlite3.Row]:
                return con.execute(
                    """SELECT * FROM projects
                       WHERE paused=0 AND retry_after<=? AND status IN ('queued','running')
                         AND """ + phase_filter + " ORDER BY " + order_sql + " LIMIT ?",
                    (now, *phase_params, *order_params, self._selection_candidate_limit()),
                ).fetchall()

            rows = runnable_rows()
            selected = self._first_unowned_project(rows)
            if rag_only or any(row["phase"] != "file_card_enrichment" for row in rows):
                return selected

            # A completed project can have due provisional cards even while
            # another project continuously enriches files. Use a spare project
            # slot, but never displace other phases or skip the normal ordering.
            if not self._file_card_enrichment_enabled():
                return selected
            if self._occupied_project_slots(con) >= self._project_limit():
                return selected
            model = self._configured_preprocessing_model()
            pipeline = self._file_card_pipeline_version()
            max_bytes = int(self.cfg.get("file_card_max_bytes", 180000))
            warm_hash_filter = "AND f.needs_hash=0" if warm_cards_only else ""
            eligible_cards = f"""EXISTS (
                       SELECT 1 FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key
                       WHERE f.root=p.root AND f.size<=? {warm_hash_filter}
                         AND c.model IN ({card_placeholders})
                         AND NOT EXISTS (
                           SELECT 1 FROM file_card_enrichment e
                           WHERE e.content_hash=f.content_hash AND e.model=? AND e.pipeline_version=?
                             AND e.status!='complete' AND {FILE_CARD_ENRICHMENT_BLOCKED}
                         )
                     )"""
            card_params = (max_bytes, *card_models, model, pipeline, now, now)
            candidate = self._first_available_completed(con.execute(
                f"""SELECT p.root FROM projects p
                   WHERE p.paused=0 AND p.retry_after<=? AND p.status='complete' AND p.phase='complete'
                     AND {eligible_cards}
                   ORDER BY p.next_check_at, p.updated_at, p.root""",
                (now, *card_params),
            ))
            if candidate is None:
                return selected
            root = str(candidate[0])
            # Give due work first claim in the same writer transaction as the
            # promotion. Only the rebalancer knows which waiting roots can run.
            con.execute("BEGIN IMMEDIATE")
            self._rebalance_processing_slots(con)
            if self._occupied_project_slots(con) >= self._project_limit():
                con.commit()
                return self._first_unowned_project(runnable_rows())
            admission_time = services_module.time.time()
            con.execute(
                f"""UPDATE projects AS p SET status='queued',phase='file_card_enrichment',
                   next_check_at=0,updated_at=? WHERE p.root=? AND p.status='complete' AND p.phase='complete'
                   AND p.paused=0 AND p.retry_after<=? AND {eligible_cards}
                   AND (SELECT COUNT(*) FROM projects WHERE paused=0
                        AND (status IN ('queued','running') OR (status='error' AND retry_after<=?))
                        AND phase<>?) < ?""",
                (admission_time, root, admission_time, *card_params, admission_time,
                 self.PHASES[-1], self._project_limit()),
            )
            con.commit()
            return self._first_unowned_project(runnable_rows())

    def _record_failure_telemetry(self, current: sqlite3.Row | dict[str, Any] | None, error: Exception) -> None:
        """Keep telemetry callback failures separate from project recovery."""
        from . import preprocess as services_module
        if self.telemetry is None:
            return
        try:
            # sqlite3.Row supports indexing and keys(), but has no dict.get().
            raw_phase = current["phase"] if current is not None else "step"
        except (KeyError, IndexError, TypeError):
            raw_phase = "step"
        phase = str(raw_phase or "step")
        if phase not in {"inventory", "files", "modules", "project", "hot_queries", "rag", "complete"}:
            phase = "step"
        try:
            error_code = getattr(error, "error_code", "")
            error_code_fields = (
                {"error_code_override": error_code}
                if isinstance(error_code, str) and error_code else {}
            )
            self.telemetry.record_error(
                "preprocess", phase, error,
                retryable=getattr(error, "retryable", True) is not False,
                recovered=False,
                **error_code_fields,
            )
        except Exception as telemetry_exc:
            # Metadata only: no exception message, repository path or payload.
            fingerprint = services_module.stable_hash(f"preprocess:{phase}:{type(telemetry_exc).__name__}")[:20]
            with self._stats_lock:
                self._stats["lost_error_count"] = self._stats.get("lost_error_count", 0) + 1
            services_module.logger.warning(
                "Preprocessing telemetry write failed (phase=%s type=%s fingerprint=%s)",
                phase, type(telemetry_exc).__name__, fingerprint,
            )

    def _cpu_loop(self, worker_index: int = 0) -> None:
        from . import preprocess as services_module
        services_module.set_current_thread_priority(self.cpu_priority)
        startup_delay = max(0.0, float(self.cfg.get("startup_delay_seconds", 2.0)))
        if startup_delay > 0:
            self._stop.wait(startup_delay)
        poll = max(0.2, float(self.cfg.get("poll_seconds", 1.0)))
        while not self._stop.is_set():
            with self._stats_lock:
                self._stats["loops"] += 1
            if worker_index and not self._exclusive_mode_active():
                self._cpu_wakeup.wait(poll)
                self._cpu_wakeup.clear()
                continue
            if self._paused.is_set():
                self._cpu_wakeup.wait(poll)
                self._cpu_wakeup.clear()
                continue
            if not self._background_work_allowed():
                self._cpu_wakeup.wait(min(0.1, poll))
                self._cpu_wakeup.clear()
                continue
            cpu_index_only = False
            if not self.cpu_runs_during_foreground and not self._scheduler_background_allowed():
                admission = getattr(getattr(self, "scheduler", None), "background_cpu_admission", None)
                acquire = getattr(getattr(self, "scheduler", None), "acquire_background_cpu", None)
                result = (admission(required_memory_bytes=self.CPU_INDEX_MEMORY_BYTES, cpu_threads=1,
                                    allow_during_foreground=self._cpu_index_allow_foreground())
                          if callable(admission) and callable(acquire) else None)
                cpu_index_only = isinstance(result, dict) and result.get("state") == "accepted"
            if not self.cpu_runs_during_foreground and not self._scheduler_background_allowed() and not cpu_index_only:
                # Foreground activity interrupts every project's recovery streak
                # even when the scheduler defers the step before _step_rag runs.
                with self._db_lock:
                    getattr(self, "_rag_batch_successes", {}).clear()
                self._cpu_wakeup.wait(poll)
                self._cpu_wakeup.clear()
                continue
            try:
                row = (self._next_cpu_project(rebalance=worker_index == 0, cpu_index_only=True)
                       if cpu_index_only else self._next_cpu_project(rebalance=worker_index == 0))
                acquire_cpu = getattr(getattr(self, "scheduler", None), "acquire_background_cpu", None)
                if (not cpu_index_only and row is not None and callable(acquire_cpu)
                        and row["phase"] in _GPU_WORKER_PHASES):
                    # Only defer work the GPU worker can select. Otherwise
                    # continuous indexing starves Serena and diagnostics.
                    index_row = self._next_cpu_project(rebalance=False, cpu_index_only=True)
                    if index_row is not None:
                        row = index_row
            except services_module._RetryablePreprocessingError as exc:
                services_module.logger.warning("CPU preprocessing project selection deferred (%s)", type(exc).__name__)
                with self._stats_lock:
                    self._stats["yields"] += 1
                self._cpu_wakeup.wait(min(max(1.0, poll), max(1.0, float(exc.retry_after_seconds))))
                self._cpu_wakeup.clear()
                continue
            except TimeoutError as exc:
                services_module.logger.warning("CPU preprocessing project selection timed out (%s)", type(exc).__name__)
                self._cpu_wakeup.wait(poll)
                self._cpu_wakeup.clear()
                continue
            except Exception as exc:
                if self._is_selection_io_error(exc):
                    services_module.logger.warning("CPU preprocessing selection deferred after SQLite I/O error")
                    self._stop.wait(min(30.0, max(1.0, poll * 5)))
                    continue
                if not self._is_locked_error(exc):
                    raise
                with self._stats_lock:
                    self._stats["yields"] += 1
                self._cpu_wakeup.wait(min(0.5, poll))
                self._cpu_wakeup.clear()
                continue
            if row is None:
                if not cpu_index_only:
                    self._run_idle_database_maintenance()
                self._cpu_wakeup.wait(poll)
                self._cpu_wakeup.clear()
                continue
            root = str(row["root"])
            try:
                acquire = getattr(getattr(self, "scheduler", None), "acquire_background_cpu", None)
                if cpu_index_only or (callable(acquire) and dict(row).get("phase") in getattr(self, "CPU_INDEX_PHASES", ())):
                    progressed = self._run_project_step(dict(row), exclusive_only=bool(worker_index), cpu_index_only=True)
                else:
                    progressed = (self._run_project_step(dict(row), exclusive_only=True) if worker_index
                                  else self._run_project_step(dict(row)))
                if progressed is None:
                    self._cpu_wakeup.wait(min(0.1, poll))
                    self._cpu_wakeup.clear()
                    continue
                if progressed:
                    with self._stats_lock:
                        self._stats["steps"] += 1
                    worker_sleep = max(0.0, float(self.cfg.get("cpu_worker_sleep_seconds", 0.0)))
                    if worker_sleep > 0 and not self._exclusive_mode_active():
                        self._stop.wait(worker_sleep)
                else:
                    with self._stats_lock:
                        self._stats["yields"] += 1
                    self.scheduler.note_background_yield()
                    self._stop.wait(min(0.5, poll))
            except services_module._RetryablePreprocessingError as exc:
                self._defer_project_step(root, exc, poll, project_registration(row))
            except Exception as exc:
                self._record_project_step_failure(root, exc, poll, project_registration(row))

    def _wait_after_state_write_failure(self, error: Exception, poll: float) -> None:
        # A full database cannot persist retry_after. Avoid immediately selecting
        # the same work again while keeping the worker interruptible on shutdown.
        delay = min(0.5, poll)
        code = error.cause_sqlite_code if isinstance(error, BatchRolledBackError) else getattr(error, "sqlite_errorcode", None)
        if isinstance(code, int) and (code & 255) == sqlite3.SQLITE_FULL:
            delay = min(30.0, max(1.0, float(self.cfg.get("max_error_backoff_seconds", 300))))
        self._stop.wait(delay)

    def _defer_project_step(
        self, root: str, exc: Any, poll: float, registration: Registration | None = None,
    ) -> None:
        from . import preprocess as services_module
        from .preprocess_status import _preprocess_error_code
        with self._stats_lock:
            self._stats["yields"] += 1
        try:
            delay = min(300.0, max(1.0, float(exc.retry_after_seconds)))
            deferred_at = services_module.time.time()
            saved_stats: dict[str, Any] | None = None
            try:
                current = self._project_row(root)
                if registration is not None and project_registration(current) != registration:
                    return
                if current:
                    parsed_stats = services_module.json.loads(current["stats_json"] or "{}")
                    if isinstance(parsed_stats, dict):
                        saved_stats = parsed_stats
            except Exception as stats_exc:
                # Safe diagnostic metadata is optional. A read/parse problem
                # must not suppress the retry state or its internal error.
                services_module.logger.warning(
                    "Deferred preprocessing diagnostics unavailable (%s)", type(stats_exc).__name__
                )
            if saved_stats is not None:
                saved_stats["last_error_class"] = type(exc).__name__
                saved_stats["last_error_code"] = _preprocess_error_code(exc)
                saved_stats["last_error_at"] = deferred_at
            updates: _DeferredUpdates = {
                "status": "waiting",
                "last_error": str(exc)[:1000],
                "retry_after": deferred_at + delay,
                "actor_priority": 0,
            }
            if saved_stats is not None:
                updates["stats_json"] = services_module.json_dumps(saved_stats)
            snapshot = getattr(exc, "denied_rag_snapshot", None)
            if snapshot is not None:
                self._set_project(root, _expected_registration=registration, _expected_snapshot=snapshot,
                                  _recheck_denied_rag=True, **updates)
            else:
                self._set_project(root, _expected_registration=registration, **updates)
        except Exception as record_exc:
            services_module.logger.error("Could not record deferred preprocessing state (%s)", type(record_exc).__name__)
            self._wait_after_state_write_failure(record_exc, poll)

    def _record_project_step_failure(
        self, root: str, exc: Exception, poll: float, registration: Registration | None = None,
    ) -> None:
        if isinstance(exc, WriteOutcomeUnknown):
            # Keep admission closed even if persisting the pause also fails.
            with self._control_lock:
                with self._step_locks_guard:
                    self._unconfirmed_writes.add(root)
                self._invalidate_status_cache()
                self._record_project_step_failure_owned(root, exc, poll, registration)
            return
        self._record_project_step_failure_owned(root, exc, poll, registration)

    def _record_project_step_failure_owned(
        self, root: str, exc: Exception, poll: float, registration: Registration | None = None,
    ) -> None:
        from . import preprocess as services_module
        from .preprocess_status import _preprocess_error_code, _safe_nomic_failure_details
        with self._stats_lock:
            self._stats["errors"] += 1
        current = None
        try:
            current = self._project_row(root)
            if registration is not None and project_registration(current) != registration:
                current = None
                return
            prev = 0
            saved_stats = {}
            if current:
                try:
                    saved_stats = services_module.json.loads(current["stats_json"] or "{}")
                    if isinstance(saved_stats, dict):
                        prev = int(saved_stats.get("consecutive_errors", 0))
                    else:
                        saved_stats = {}
                except (services_module.json.JSONDecodeError, TypeError, ValueError) as stats_exc:
                    saved_stats = {}
                    services_module.logger.warning("Preprocessing error counter reset (%s)", type(stats_exc).__name__)
            errors = prev + 1
            saved_stats["consecutive_errors"] = errors
            failed_at = services_module.time.time()
            saved_stats["last_error_class"] = type(exc).__name__
            saved_stats["last_error_code"] = _preprocess_error_code(exc)
            saved_stats["last_error_at"] = failed_at
            details = _safe_nomic_failure_details(getattr(exc, "failure_details", None))
            if saved_stats["last_error_code"] in {
                "nomic_candidate_runtime_failed", "nomic_candidate_measurement_unconfirmed",
            } and details is not None:
                saved_stats["last_failure_details"] = details
            else:
                saved_stats.pop("last_failure_details", None)
            # A timed-out running write may still commit. Never automatically
            # replay the checkpoint until its durable outcome is inspected.
            retryable = not isinstance(exc, WriteOutcomeUnknown) and getattr(exc, "retryable", True) is not False
            backoff = min(float(self.cfg.get("max_error_backoff_seconds", 300)), 2 ** min(errors, 8))
            self._set_project(
                root,
                status="error",
                _expected_registration=registration,
                paused=not retryable,
                last_error=str(exc)[:1000],
                retry_after=failed_at + backoff if retryable else 0,
                stats_json=services_module.json_dumps(saved_stats),
                actor_priority=0,
            )
        except Exception as record_exc:
            services_module.logger.exception(
                "Could not record preprocessing failure state for root %s after %s: %s",
                root,
                type(exc).__name__,
                exc,
            )
            self._wait_after_state_write_failure(record_exc, poll)
        finally:
            self._record_failure_telemetry(current, exc)


    def _gpu_loop(self) -> None:
        from . import preprocess as services_module
        startup_delay = max(0.0, float(self.cfg.get("startup_delay_seconds", 2.5)))
        if startup_delay > 0:
            self._stop.wait(startup_delay)
        poll = max(0.2, float(self.cfg.get("poll_seconds", 1.0)))
        while not self._stop.is_set():
            if self._paused.is_set():
                self._gpu_wakeup.wait(poll)
                self._gpu_wakeup.clear()
                continue
            if not self._background_work_allowed():
                self._gpu_wakeup.wait(min(0.1, poll))
                self._gpu_wakeup.clear()
                continue
            generation_ready = self.background_gpu is not None and self.background_gpu.ready()
            warm_ready = self._warm_file_card_ready()
            if not generation_ready and not warm_ready and getattr(self, "rag", None) is None:
                self._gpu_wakeup.wait(poll)
                self._gpu_wakeup.clear()
                continue
            try:
                row = self._next_gpu_project(warm_cards_only=True) if warm_ready else None
                warm_step = row is not None
                if row is None:
                    if generation_ready:
                        row = self._next_gpu_project()
                    elif getattr(self, "rag", None) is not None:
                        row = self._next_gpu_project(rag_only=True)
            except services_module._RetryablePreprocessingError as exc:
                # A busy selection writer is temporary. Keep the worker alive
                # and wake promptly for new work or shutdown.
                with self._stats_lock:
                    self._stats["yields"] += 1
                self._gpu_wakeup.wait(min(poll, max(0.1, float(exc.retry_after_seconds))))
                self._gpu_wakeup.clear()
                continue
            except TimeoutError as exc:
                services_module.logger.warning("GPU preprocessing project selection timed out (%s)", type(exc).__name__)
                self._gpu_wakeup.wait(poll)
                self._gpu_wakeup.clear()
                continue
            except Exception as exc:
                if self._is_selection_io_error(exc):
                    services_module.logger.warning("GPU preprocessing selection deferred after SQLite I/O error")
                    self._stop.wait(min(30.0, max(1.0, poll * 5)))
                    continue
                if not self._is_locked_error(exc):
                    raise
                self._gpu_wakeup.wait(min(0.5, poll))
                self._gpu_wakeup.clear()
                continue
            if row is None:
                self._gpu_wakeup.wait(poll)
                self._gpu_wakeup.clear()
                continue
            root = str(row["root"])
            try:
                progressed = self._run_project_step(dict(row), **({"warm_cards_only": True} if warm_step else {}))
                if progressed is None:
                    self._gpu_wakeup.wait(min(0.1, poll))
                    self._gpu_wakeup.clear()
                    continue
                if progressed:
                    with self._stats_lock:
                        self._stats["gpu_card_steps"] = self._stats.get("gpu_card_steps", 0) + 1
                    self._gpu_wakeup.set()
                else:
                    self._stop.wait(min(0.5, poll))
            except services_module._RetryablePreprocessingError as exc:
                self._defer_project_step(root, exc, poll, project_registration(row))
            except Exception as exc:
                self._record_project_step_failure(root, exc, poll, project_registration(row))

    def _yield(self) -> bool:
        if self._stop.is_set() or self._paused.is_set() or not self._background_work_allowed():
            return True
        owner = getattr(getattr(self, "_cpu_index_step", None), "owner", None)
        if owner:
            # Recheck shared CPU and RAM plus local foreground intent. External
            # GPU ownership remains untouched throughout this CPU-only step.
            admission = self.scheduler.acquire_background_cpu(
                owner, self.CPU_INDEX_MEMORY_BYTES, cpu_threads=1,
                allow_during_foreground=self._cpu_index_allow_foreground(),
            )
            return admission.get("state") != "accepted"
        if self.cpu_runs_during_foreground:
            return False
        return bool(self.scheduler.foreground_busy())

    def _background_work_allowed(self) -> bool:
        """Allow processing only in modes that explicitly permit it."""
        hold = getattr(self, "background_admission_hold", None)
        if hold is not None and hold.active():
            return False
        from . import preprocess as services_module
        path = self.state_dir / "operational_mode.json"
        try:
            payload = services_module.json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return True
        except (OSError, services_module.json.JSONDecodeError, UnicodeError):
            return False
        if not isinstance(payload, dict):
            return False
        mode = payload.get("mode")
        revision = payload.get("revision")
        updated_at = payload.get("updated_at")
        if (
            mode not in {"active", "gaming", "maintenance", "preprocessing"}
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 1
            or not isinstance(updated_at, str)
            or not updated_at
        ):
            return False
        if mode == "active":
            return True
        if mode == "preprocessing":
            from .operational_mode import load_operational_mode, preprocessing_mode_ready
            return preprocessing_mode_ready(self.state_dir, load_operational_mode(self.state_dir))
        return False

    def _gpu_yield(self) -> bool:
        if self._stop.is_set() or self._paused.is_set() or not self._background_work_allowed():
            return True
        if not self.scheduler.foreground_busy():
            return False
        # The worker may admit a separately configured CPU fallback while
        # foreground GPU work runs. Its readiness still checks mode and limits.
        worker = self.background_gpu
        if worker is None:
            return True
        if callable(getattr(worker, "shared_gpu_ready", None)) and worker.shared_gpu_ready():
            return False
        npu_ready = getattr(worker, "npu_background_ready", None)
        if callable(npu_ready) and npu_ready():
            return False
        return not (getattr(self, "cpu_runs_during_foreground", False) is True
                    and bool(getattr(worker, "cpu_fallback_enabled", False))
                    and worker.ready())

    def _fs_watcher_loop(self) -> None:
        """Keep one bounded watchdog observer synchronized with active projects.

        Watches are removed as soon as a project is paused/unregistered, preventing
        long-lived editors from accumulating recursive OS watch handles. Failures are
        degraded to polling and surfaced in stats; the resilience watchdog can restart
        this thread if it exits unexpectedly.
        """
        from . import preprocess as services_module
        observer: _IOCPPreprocessObserver | BaseObserver
        if _use_iocp_preprocess_watcher():
            # IOCP dispatches callbacks directly without importing watchdog.
            if not TYPE_CHECKING:
                FileSystemEventHandler = object
            observer = _IOCPPreprocessObserver()
        else:
            try:
                from watchdog.observers import Observer
                from watchdog.events import FileSystemEventHandler
            except ImportError:
                self._watcher_active = False
                return
            observer = Observer()

        class _Handler(FileSystemEventHandler):
            def __init__(self, preprocessor: PreprocessSchedulerMixin, root: str):
                self._preprocessor = preprocessor
                self._root = root

            def on_any_event(self, event: Any) -> None:
                # Watchdog also reports access/close events on some backends. They
                # are not repository mutations and treating them as edits makes
                # sync tools such as Mutagen continuously requeue preprocessing.
                event_kind = str(getattr(event, "event_type", ""))
                if event_kind not in {"created", "deleted", "modified", "moved"}:
                    return
                if not self._preprocessor._background_work_allowed():
                    # Admission can change between observer refreshes. Preserve
                    # mutations ignored during that interval for reconciliation.
                    from .preprocess_registry import ignored_watch_event
                    paths = [getattr(event, "src_path", ""), getattr(event, "dest_path", "")]
                    if not ignored_watch_event(
                        self._preprocessor, self._root, paths,
                        directory=getattr(event, "is_directory", False),
                    ):
                        self._preprocessor._defer_watch_reconciliation(self._root)
                    return
                src = str(getattr(event, "src_path", ""))
                dst = str(getattr(event, "dest_path", ""))
                if getattr(event, "is_directory", True):
                    # Directory moves/deletions need a root scan: OS watchers
                    # need not emit an event for every descendant.
                    if event_kind in {"created", "deleted", "moved"}:
                        self._preprocessor.notify_directory_changed(self._root, [src, dst])
                    return
                if src:
                    self._preprocessor.notify_path_changed(src, root_hint=self._root, watcher_event=event_kind)
                if dst and dst != src:
                    self._preprocessor.notify_path_changed(dst, root_hint=self._root, watcher_event=event_kind)

            def on_events_lost(self, event: Any) -> None:
                # Watchdog 7.1.1 emits this after Windows directory-change buffer
                # overflow. Event paths may name a subtree; reconcile whole root.
                if not self._preprocessor.request_project_inventory(self._root, content_recheck=True):
                    # A failed durable request must immediately invalidate
                    # watcher coverage and be retried by the observer loop.
                    self._preprocessor._defer_watch_reconciliation(self._root)
                    with self._preprocessor._stats_lock:
                        self._preprocessor._stats["watcher_errors"] += 1

        self._iocp_preprocess_observer = observer if isinstance(observer, _IOCPPreprocessObserver) else None
        watches: dict[str, Any] = {}
        refresh = max(1.0, float(self.cfg.get("watcher_refresh_seconds", 3.0)))
        try:
            observer.start()
            while not self._stop.is_set():
                if not self._background_work_allowed():
                    # Keep one observer thread, but detach every recursive watch.
                    # Active mode rebuilds this set from current project registry.
                    self._watched_roots = frozenset()
                    if isinstance(observer, _IOCPPreprocessObserver):
                        for root in watches:
                            self._defer_watch_reconciliation(root, content_recheck=True)
                        observer.stop()
                        observer.join(timeout=3.0)
                        watches.clear()
                    for root in list(watches):
                        # Changes while admission is closed cannot be observed.
                        # Recheck content on reattachment, including edits that
                        # preserve file size and modification time.
                        self._defer_watch_reconciliation(root, content_recheck=True)
                        watch = watches.pop(root)
                        try:
                            observer.unschedule(watch)
                        except Exception:
                            with self._stats_lock:
                                self._stats["watcher_errors"] += 1
                            raise
                    self._watched_roots = frozenset()
                    self._watcher_active = False
                    self._stop.wait(refresh)
                    continue
                try:
                    with self._db_lock, services_module.closing(self._connect()) as con:
                        rows = con.execute(
                            "SELECT root FROM projects WHERE paused=0 ORDER BY last_requested_at DESC, root ASC"
                        ).fetchall()
                    limit = min(64, max(1, services_module._safe_int(self.cfg.get("max_filesystem_watches"), 16)))
                    roots = set()
                    for row in rows:
                        root = str(row[0])
                        if services_module.Path(root).is_dir():
                            roots.add(root)
                            if len(roots) >= limit:
                                break
                    # Invalidate coverage before detaching an old watch.
                    self._watched_roots = frozenset(set(watches) & roots)

                    # Drop watches for paused, unregistered or deleted roots.
                    for root in list(watches):
                        if root not in roots:
                            observer.unschedule(watches[root])
                            del watches[root]

                    reconciled_missed: dict[str, int] = {}
                    for root in sorted(roots):
                        if isinstance(observer, _IOCPPreprocessObserver) and root in watches:
                            observer.refresh(root)
                        if (isinstance(observer, _IOCPPreprocessObserver)
                                and root in watches and not observer.covers(root)):
                            # A dead or unarmed worker cannot cover this root.
                            self._defer_watch_reconciliation(root, content_recheck=True)
                            observer.unschedule(watches.pop(root))
                        if root not in watches:
                            handler = _Handler(self, root)
                            try:
                                watches[root] = observer.schedule(handler, root, recursive=True)
                            except (OSError, RuntimeError, ValueError):
                                self._defer_watch_reconciliation(root, content_recheck=True)
                                with self._stats_lock:
                                    self._stats["watcher_errors"] += 1
                                continue
                            # A new attachment follows an unobserved interval,
                            # including process downtime or eviction from the
                            # watch budget. Metadata can remain unchanged while
                            # file content changes, so reconcile content too.
                            with self._dirty_lock:
                                missed_count = int(self._missed_watch_events.get(root, 0))
                            recheck = True
                            if self.request_project_inventory(root, content_recheck=recheck):
                                reconciled_missed[root] = missed_count
                            else:
                                self._defer_watch_reconciliation(root, content_recheck=recheck)
                    with self._dirty_lock:
                        missed = dict(self._missed_watch_events)
                        missed_content = set(self._missed_watch_content)
                    registered = {str(row[0]) for row in rows} if missed else set()
                    for root, count in missed.items():
                        recheck = root in missed_content
                        if (root in registered and (root in watches or recheck)
                                and reconciled_missed.get(root, 0) < count
                                and not self.request_project_inventory(root, content_recheck=recheck)):
                            continue
                        with self._dirty_lock:
                            if self._missed_watch_events.get(root) == count:
                                self._missed_watch_events.pop(root, None)
                                self._missed_watch_content.discard(root)
                    self._watcher_active = True
                except Exception:
                    self._watcher_active = False
                    with self._stats_lock:
                        self._stats["watcher_errors"] += 1
                finally:
                    self._watched_roots = frozenset(watches)
                self._stop.wait(refresh)
        except Exception:
            with self._stats_lock:
                self._stats["watcher_errors"] += 1
        finally:
            self._watched_roots = frozenset()
            self._watcher_active = False
            self._iocp_preprocess_observer = None
            # Watchdog stops all emitters before joining them. Unscheduling
            # one root at a time serializes Windows directory-read waits.
            watches.clear()
            try:
                observer.stop()
                observer.join(timeout=3.0)
            except Exception as cleanup_exc:
                services_module.logger.debug("Filesystem watcher stop failed (%s)", type(cleanup_exc).__name__)

    def _claim_project_step(self, root: str, phase: str,
                            snapshot: dict[str, Any] | None = None) -> bool:
        from . import preprocess as services_module
        from .preprocess_phases import _SNAPSHOT_GUARD, _snapshot_args
        from .preprocess_status import _retry_timestamp

        where = _SNAPSHOT_GUARD if snapshot is not None else "root=? AND phase=?"
        if snapshot is not None and (snapshot["root"] != root or snapshot["phase"] != phase):
            return False
        args = _snapshot_args(snapshot) if snapshot is not None else (root, phase)

        def claim(con: sqlite3.Connection) -> int:
            row = con.execute(f"SELECT stats_json,retry_after FROM projects WHERE paused=0 AND {where}",
                              args).fetchone()
            if row is None:
                return 0
            retry_at = _retry_timestamp(row[1])
            if retry_at is None:
                # Preserve the damaged timestamp for inspection and fence replay.
                con.execute("UPDATE projects SET status='error',paused=1,updated_at=? WHERE root=?",
                            (services_module.time.time(), root))
                return 2
            if retry_at > services_module.time.time():
                # A newer cooldown may have been published after selection.
                return 0
            if not self._checkpoint_stats_readable(row[0]):
                # Preserve the unreadable checkpoint for explicit inspection.
                con.execute("UPDATE projects SET status='error',paused=1,retry_after=0,updated_at=? WHERE root=?",
                            (services_module.time.time(), root))
                return 2
            return con.execute(
                "UPDATE projects SET status='running',updated_at=? WHERE root=? AND paused=0 AND phase=? "
                "AND (status IN ('queued','running') OR (status='complete' AND phase='complete'))",
                (services_module.time.time(), root, phase),
            ).rowcount

        claimed: int = self._write_retry(claim, actor_priority=0)
        if claimed:
            self._invalidate_status_cache()
        return claimed == 1

    def _step(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        # An in-flight step finishes as its existing durable checkpoint boundary.
        # The next step observes mode again; active resumes from saved phase/cursor.
        phase = row.get("phase")
        if type(phase) is not str or not phase or phase not in self.PHASES:
            raise ValueError(f"unsupported preprocessing phase: {phase}")
        from .preprocess_phases import _SNAPSHOT_GUARD, _snapshot_args
        root = str(row["root"])
        # A newer request may coexist with a publishing step, but a new
        # registration or completed inventory must select its own work.
        selected = _snapshot_args(row) if row.get("registered_at") is not None else None
        where = _SNAPSHOT_GUARD if selected is not None else "root=? AND phase=?"

        def checkpoint(**values: Any) -> bool:
            if selected is None:
                self._set_project(root, **values)
                return True
            return self._set_project(root, _expected_snapshot=row, **values)

        if not self._background_work_allowed():
            if str(row.get("status")) == "running":
                checkpoint(status="queued")
            return False
        # Re-read request generations at the step boundary. A watcher overflow
        # may arrive after the scheduler selected this row, including while its
        # current phase was finishing; redirect the next phase to one full scan.
        with self._db_lock, services_module.closing(self._connect()) as con:
            request = con.execute(
                "SELECT paused,inventory_request_generation,inventory_completed_generation,"
                "inventory_content_recheck_generation,stats_json "
                f"FROM projects WHERE {where} AND (status IN ('queued','running') "
                "OR (status='complete' AND phase='complete'))", selected or (root, phase),
            ).fetchone()
        # A pause can arrive after the scheduler selected the project but before
        # this step starts. Only an already-running step may finish its checkpoint.
        if request is None or bool(request["paused"]):
            return False
        request_generation = int(request["inventory_request_generation"] or 0)
        completed_generation = int(request["inventory_completed_generation"] or 0)
        # Publish the scanned snapshot through RAG before consuming a newer request.
        publishing = completed_generation > 0 and phase in {"hash", "code_index", "deterministic", "lexical", "rag"}
        if request_generation > completed_generation and phase != "inventory" and not publishing:
            return checkpoint(phase="inventory", status="queued", next_check_at=0)
        recheck_saved = int(request["inventory_content_recheck_generation"] or 0) > completed_generation

        def handle_dirty_paths() -> str:
            nonlocal recheck_saved
            if phase == "inventory" or not self._dirty_paths_pending(root):
                return "continue"
            if publishing:
                # Finish the selected snapshot before processing watcher edits.
                # The path queue is in memory, so persist a content recheck for
                # recovery after a crash. Existing newer rechecks suffice.
                if not recheck_saved:
                    if not self.request_project_inventory(root, content_recheck=True):
                        return "defer"
                    recheck_saved = True
                return "continue"
            return "redirect" if checkpoint(phase="inventory", status="queued", next_check_at=0) else "defer"

        dirty_action = handle_dirty_paths()
        if dirty_action != "continue":
            return dirty_action == "redirect"
        if self._defer_missing_project_root(root):
            return False
        # A slot hint can be stale if a checkout became metadata-only.
        from .preprocess_status import _metadata_only_worktree_alias
        if _metadata_only_worktree_alias(root) is True:
            checkpoint(status="waiting", retry_after=services_module.time.time() + 1)
            return False
        if self._yield():
            if str(row.get("status")) == "running":
                checkpoint(status="queued")
            return False
        if phase == "rag" and getattr(getattr(self, "_cpu_index_step", None), "owner", None):
            # A stale CPU selection must never fall through to embedding work.
            from .preprocess_rag import redirect_pending_rag_hash
            return bool(redirect_pending_rag_hash(self, row))
        # Claim the phase atomically with respect to pause and phase changes.
        # A pause after this point may let this one step reach its checkpoint.
        claimed = (self._claim_project_step(root, phase, row) if selected is not None
                   else self._claim_project_step(root, phase))
        if not claimed:
            return False
        # An event racing the claim follows the same publication/recheck rule.
        dirty_action = handle_dirty_paths()
        if dirty_action != "continue":
            return dirty_action == "redirect"
        # Per-file indexing may proceed with a known size exclusion. Do not
        # publish project-wide synthesis or run diagnostics on partial input.
        if phase in {"modules", "project", "hot_queries", "diagnostics"}:
            from .preprocess_code_index import code_index_progress_stats
            if code_index_progress_stats(request).get("inventory_size_gap"):
                retry_at = services_module.time.time() + 300.0
                checkpoint(phase="inventory", status="waiting",
                           last_error="inventory_incomplete:oversized_file",
                           retry_after=retry_at, next_check_at=retry_at,
                           _expected_inventory_generation=completed_generation)
                return False
        optional_phase = {
            "code_index": ("call_graph", "deterministic"),
            "rag": ("rag", "files"),
            "modules": ("modules", "project"),
        }.get(phase)
        if optional_phase is not None:
            project_phase, next_phase = optional_phase
            if not self._project_phase_allowed(root, project_phase):
                if phase == "code_index" and self.code_index is not None:
                    prune_result = self.code_index.prune(root, [])
                    if not isinstance(prune_result, dict) or prune_result.get("success") is not True:
                        raise RuntimeError("code index cleanup failed")
                return checkpoint(phase=next_phase)
        if phase == "inventory":
            return self._step_inventory(row)
        if phase == "hash":
            return self._step_hash(row)
        if phase == "rag":
            return self._step_rag(row)
        if phase == "lexical":
            return self._step_lexical(row)
        if phase == "code_index":
            return self._step_code_index(row)
        if phase == "deterministic":
            return self._step_deterministic(row)
        if phase == "serena_optional":
            return self._step_external_index(row, "serena", "modules")
        if phase == "files":
            return self._step_file_card(row)
        if phase == "file_card_enrichment":
            if not self._file_card_enrichment_enabled():
                if row.get("_warm_cards_only"):
                    return False
                return self._refresh_deferred_card_summaries(row)
            return self._step_file_card(row)
        if phase == "modules":
            return self._step_module(row)
        if phase == "project":
            return self._step_project(row)
        if phase == "hot_queries":
            return self._step_hot_query(row)
        if phase == "diagnostics":
            return self._step_diagnostics(row)
        if phase == "complete":
            return self._step_complete(row)
        raise ValueError(f"unsupported preprocessing phase: {phase}")

    def _step_complete(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        now = services_module.time.time()
        self._run_idle_database_maintenance()
        # A maintenance-only call has no selected registration to reschedule.
        if row.get("registered_at") is None:
            return False
        return self._set_project(
            root, status="queued", phase="inventory", next_check_at=now,
            last_error=None, retry_after=0, _expected_snapshot=row,
        )
