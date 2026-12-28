"""Unified Git-first Agent OS state management and projection reconciliation.

Coordinates the canonical storage under `.local-ai-hub/agent-os/` with derived
local SQLite tables. Ensures clean clones without local databases can
deterministically rebuild project projections.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from .iocp_file_watcher import FileChangeEvent, IOCPFileWatcher

from .agent_incidents import _incident_scope_key
from .agent_task_models import GoalContract, TaskCheckpoint
from .repo_project_tasks import competing_project_task_attempts, task_file_path
from .repo_knowledge import RepoKnowledgeStore
from .repo_plan.storage import _git_checkout_generation
from .repo_git_identity import cached_git_checkout_generation
from .repo_plan.schema_validation import RepoPlanError, RepoPlanValidationError
from .project_identity import project_scope_id, repository_snapshot_id, worktree_scope_id
from .json_utils import dumps as json_dumps
from .projection_guards import guard_definitions, projection_guards_current

AGENT_OS_SUBDIRS = ("tasks", "memory", "incidents", "questions", "handoffs", "verification")
_MAX_PROJECT_RECORD_FILES = 10000


class _RebuildGate:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.revision = 0


_REBUILD_GATES = tuple(_RebuildGate() for _ in range(64))
_PROJECTION_GENERATION_VERSION = 7
_MAX_PROJECTION_WATCHERS = 64
_PROJECTION_MAX_CACHE_AGE_SECONDS = 10.0
_PROJECTION_WATCHERS_LOCK = threading.Lock()
_PROJECTION_WATCHERS: dict[str, "_ProjectionGenerationWatch"] = {}


def _install_projection_guards(con: sqlite3.Connection) -> None:
    """Keep a validated snapshot valid only while its required rows exist."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        for _, _, _, sql in guard_definitions():
            con.execute(sql)


def _projection_cache_clock() -> float:
    return time.monotonic()


class _ProjectionScanUnstable(RuntimeError):
    """Canonical records changed repeatedly while a generation was scanned."""


class _ProjectionGenerationWatch:
    """Cache a canonical generation while a native watcher proves no record changed."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.metadata_root = root / ".local-ai-hub"
        self.lock = threading.Lock()
        self.scan_lock = threading.Lock()
        self.version = 0
        self.cached_version = -1
        self.cached_at = float("-inf")
        self.checkout: tuple[Any, ...] | None = None
        self.generation: tuple[Any, ...] | None = None
        # start() may return before the worker arms its first directory read.
        # Until the armed notification arrives, use uncached scans.
        self.failed = True
        metadata_stat = self.metadata_root.lstat()
        self.metadata_identity = (metadata_stat.st_dev, metadata_stat.st_ino)
        self.watcher = _create_projection_watcher(self.metadata_root, self._on_event)

    def _on_event(self, event: FileChangeEvent) -> None:
        action = str(getattr(event, "action", ""))
        if action == "watcher_rearmed":
            with self.lock:
                self.version += 1
                self.generation = None
                self.failed = False
            return
        if action in {"rescan_required", "watcher_error"}:
            with self.lock:
                self.version += 1
                self.generation = None
                # Notifications can be lost until the next read is armed.
                # Do not cache a scan performed in that interval.
                self.failed = True
            return
        try:
            path = Path(os.path.abspath(event.path))
            relative = path.relative_to(self.metadata_root)
        except (AttributeError, OSError, ValueError):
            return
        parts = tuple(part.casefold() for part in relative.parts)
        if parts == ("project.json",) or parts[:1] == ("agent-os",):
            with self.lock:
                self.version += 1
                self.generation = None

    def get_generation(
        self, checkout: tuple[Any, ...] | None, scan: Callable[[], tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        with self.scan_lock:
            # The first IOCP read may publish both its initial arm and a
            # queued directory notification while this scan is in progress.
            # Retry a bounded number of times so those startup events do not
            # fail an otherwise stable projection. Every retry performs a
            # complete scan and still rejects continuous concurrent changes.
            for _ in range(4):
                scan_started = _projection_cache_clock()
                with self.lock:
                    failed = self.failed
                    if (self.generation is not None and self.checkout == checkout
                            and self.cached_version == self.version and not failed
                            and scan_started - self.cached_at < _PROJECTION_MAX_CACHE_AGE_SECONDS):
                        return self.generation
                    version = self.version
                generation = scan()
                with self.lock:
                    if version == self.version:
                        if self.failed:
                            return generation
                        self.checkout = checkout
                        self.generation = generation
                        self.cached_version = version
                        # Reconcile periodically even if the OS silently lost an event.
                        # Measure from scan start so a slow scan cannot extend the window.
                        self.cached_at = scan_started
                        return generation
            raise _ProjectionScanUnstable("Canonical projection changed during generation scan")


def _projection_watching_supported() -> bool:
    return sys.platform == "win32"


def _create_projection_watcher(
    metadata_root: Path, callback: Callable[[FileChangeEvent], None],
) -> IOCPFileWatcher | None:
    if (metadata_root.is_symlink()
            or getattr(metadata_root, "is_junction", lambda: False)()
            or not metadata_root.is_dir()):
        return None
    try:
        from .iocp_file_watcher import IOCPFileWatcher

        watcher = IOCPFileWatcher(
            directory=metadata_root, recursive=True, debounce_ms=0.0, callback=callback,
            notify_initial_arm=True, queue_events=False,
        )
        watcher.start()
        return watcher
    except (OSError, RuntimeError, ValueError):
        return None


def _projection_generation_watch(root: Path) -> _ProjectionGenerationWatch | None:
    if not _projection_watching_supported():
        return None
    key = str(root.resolve(strict=False)).casefold()
    metadata_root = root / ".local-ai-hub"
    safe_metadata = not (metadata_root.is_symlink()
                         or getattr(metadata_root, "is_junction", lambda: False)()
                         or not metadata_root.is_dir())
    retired = []
    state = None
    with _PROJECTION_WATCHERS_LOCK:
        existing = _PROJECTION_WATCHERS.get(key)
        if existing is not None:
            try:
                metadata_stat = existing.metadata_root.lstat()
                current_identity = (metadata_stat.st_dev, metadata_stat.st_ino)
            except OSError:
                current_identity = None
            if safe_metadata and current_identity == existing.metadata_identity:
                return existing if existing.watcher is not None else None
            # Detach the old handle before creating a watcher for the new identity.
            with existing.lock:
                existing.version += 1
                existing.failed = True
                existing.generation = None
            _PROJECTION_WATCHERS.pop(key, None)
            if existing.watcher is not None:
                retired.append(existing.watcher)
        if safe_metadata and len(_PROJECTION_WATCHERS) < _MAX_PROJECTION_WATCHERS:
            try:
                candidate = _ProjectionGenerationWatch(root.resolve(strict=False))
            except OSError:
                candidate = None
            if candidate is not None and candidate.watcher is not None:
                if all(candidate.metadata_identity):
                    _PROJECTION_WATCHERS[key] = candidate
                    state = candidate
                else:
                    # An unidentifiable directory cannot safely cache generations.
                    retired.append(candidate.watcher)
    # Stopping can join the native worker. Do not block unrelated roots on it.
    for watcher in retired:
        try:
            watcher.stop()
        except (OSError, RuntimeError):
            pass
    return state


def _stop_projection_generation_watchers() -> None:
    with _PROJECTION_WATCHERS_LOCK:
        states = tuple(_PROJECTION_WATCHERS.values())
        _PROJECTION_WATCHERS.clear()
    for state in states:
        if state.watcher is not None:
            state.watcher.stop()


atexit.register(_stop_projection_generation_watchers)


def invalidate_local_projection_write(root: Path) -> None:
    """Fence cached generations around an in-process canonical publication."""
    key = str(root.resolve(strict=False)).casefold()
    with _PROJECTION_WATCHERS_LOCK:
        state = _PROJECTION_WATCHERS.get(key)
    if state is not None:
        with state.lock:
            state.version += 1
            state.generation = None


def _same_portable_task_checkpoint(existing: dict[str, Any], canonical: dict[str, Any]) -> bool:
    """Compare the fields Git owns without treating local evidence as portable."""
    if any(existing.get(field, "") != canonical.get(field, "") for field in ("phase", "next_action")):
        return False
    if existing.get("blockers", []) != canonical.get("blockers", []):
        return False
    paths = existing.get("affected_paths", [])
    return (
        isinstance(paths, list)
        and all(isinstance(path, str) for path in paths)
        and sorted(set(paths)) == canonical.get("affected_paths", [])
    )


def _existing_task_snapshot(
    existing: tuple[Any, ...] | None, root: Path, project_id: str, worktree_id: str,
    contract: dict[str, Any], checkpoint: dict[str, Any],
) -> str | None:
    """Keep the original evidence fence when redisplaying an unchanged task."""
    if not existing:
        return None
    try:
        saved = json.loads(existing[0])
        scope = saved["state_data"]["_agent_task_scope"]
        pin = scope["snapshot_id"]
        if (scope["version"] == 4 and scope["repo_root"] == str(root)
                and scope["project_id"] == project_id and scope["worktree_id"] == worktree_id
                and isinstance(pin, str) and len(pin) == 64
                and all(c in "0123456789abcdef" for c in pin)
                and json.loads(existing[2]) == contract
                and _same_portable_task_checkpoint(saved, checkpoint)):
            return pin
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        pass
    return None


def _projection_file_identity(path: Path) -> tuple[int, int, int, int, int]:
    stat = path.lstat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _read_task_projection_record(store: RepoKnowledgeStore, path: Path) -> tuple[dict[str, Any], str]:
    before = _projection_file_identity(path)
    record, revision = store._read(path.relative_to(store.root).as_posix())
    if _projection_file_identity(path) != before:
        raise RepoPlanValidationError("Canonical task changed while reading its projection identity")
    return record, hashlib.sha256(json_dumps((revision, before)).encode("utf-8")).hexdigest()


def _session_projection_pin(
    scope: Mapping[str, Any], checkout: tuple[str, str, str, str] | None, record_identity: str,
) -> str:
    identity = json_dumps((1, scope, checkout, record_identity), sort_keys=True)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def task_session_repair_projection_pin(root: str, task_id: str, scope: Mapping[str, Any]) -> str:
    """Bind a server-authorized session repair to the current canonical task file."""
    store = RepoKnowledgeStore(root)
    _, record_identity = _read_task_projection_record(store, task_file_path(store.root, task_id))
    return _session_projection_pin(scope, store._checkout_identity, record_identity)


def _repaired_projection_session(
    con: sqlite3.Connection, current_context: dict[str, str], stored_context: str, expected_pin: str,
) -> str:
    try:
        existing_context = json.loads(stored_context)
        session_id = existing_context.get("session_id")
        if (not isinstance(session_id, str) or not session_id or session_id.strip() != session_id
                or "\x00" in session_id or existing_context != {**current_context, "session_id": session_id}):
            return ""
        task_id = current_context["task_id"]
        event = con.execute(
            "SELECT payload FROM agent_events WHERE stream_id=? AND idempotency_key=? "
            "AND kind='task.session_repaired' AND actor='canonical-git'",
            (f"task:{task_id}", f"session_repair:{task_id}:{session_id}"),
        ).fetchone()
        payload = json.loads(event[0]) if event else {}
        if (payload.get("session_id") == session_id and payload.get("authorization_actor") == "local"
                and payload.get("projection_pin") == expected_pin):
            return session_id
    except (AttributeError, TypeError, ValueError):
        pass
    return ""


def _read_projection_records(
    store: RepoKnowledgeStore, project_id: str,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """Require a complete canonical inventory before replacing derived rows.

    The user-facing listing helpers intentionally return valid records only.
    Their omissions must never become deletions in the SQLite projection.
    Read through the knowledge store for path, byte and schema validation, and
    bind every record to the manifest instead of trusting an embedded project ID.
    """
    records: dict[str, list[dict[str, Any]]] = {}
    task_identities: dict[str, str] = {}
    count = 0
    for directory in ("tasks", "memory", "incidents", "questions"):
        records[directory] = []
        parent = store.root / ".local-ai-hub" / "agent-os" / directory
        if not parent.exists():
            continue
        for path in sorted(parent.iterdir()):
            if path.suffix != ".json":
                continue
            count += 1
            if count > _MAX_PROJECT_RECORD_FILES:
                raise RepoPlanValidationError("Agent OS canonical record inventory exceeds the projection limit")
            relative = path.relative_to(store.root).as_posix()
            try:
                if directory == "tasks":
                    record, identity = _read_task_projection_record(store, path)
                    task_identities[record["id"]] = identity
                else:
                    record, _ = store._read(relative)
            except (OSError, ValueError, RepoPlanError) as exc:
                raise RepoPlanValidationError(f"Canonical inventory record is invalid or unavailable: {relative}") from exc
            if record["project_id"] != project_id:
                raise RepoPlanValidationError(f"Canonical record belongs to another project: {relative}")
            records[directory].append(record)
    return records, task_identities


def _projection_generation(root: Path) -> tuple[Any, ...]:
    """Fence projections on both Git checkout identity and current record files."""
    checkout = cached_git_checkout_generation(root, _git_checkout_generation)
    digest = hashlib.sha256()
    count = 0
    metadata_root = root / ".local-ai-hub"
    if (metadata_root.is_symlink()
            or getattr(metadata_root, "is_junction", lambda: False)()):
        raise ValueError("Agent OS metadata directory is a link")
    agent_root = metadata_root / "agent-os"
    if agent_root.is_symlink() or getattr(agent_root, "is_junction", lambda: False)():
        raise ValueError("Agent OS canonical record directory is a link: agent-os")
    manifest = metadata_root / "project.json"
    candidates = [manifest] if manifest.is_file() else []
    for name in AGENT_OS_SUBDIRS:
        directory = root / ".local-ai-hub" / "agent-os" / name
        if directory.is_symlink() or getattr(directory, "is_junction", lambda: False)():
            raise ValueError(f"Agent OS record directory is a link: {name}")
        if directory.is_dir():
            candidates.extend(path for path in directory.iterdir() if path.suffix == ".json")
    for path in sorted(candidates, key=lambda value: value.relative_to(root).as_posix().casefold()):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError(f"Agent OS canonical record is a link: {path.relative_to(root).as_posix()}")
        count += 1
        if count > _MAX_PROJECT_RECORD_FILES:
            raise ValueError("Agent OS canonical record inventory exceeds the projection limit")
        item = (path.relative_to(root).as_posix(), *_projection_file_identity(path))
        digest.update(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        digest.update(b"\n")
    return (
        (_PROJECTION_GENERATION_VERSION, *checkout, count, digest.hexdigest())
        if checkout is not None else
        (_PROJECTION_GENERATION_VERSION, None, count, digest.hexdigest())
    )


def _projection_generation_for_projection(root: Path) -> tuple[Any, ...]:
    checkout = cached_git_checkout_generation(root, _git_checkout_generation)
    watcher = _projection_generation_watch(root)
    if watcher is None:
        return _projection_generation(root)
    return watcher.get_generation(checkout, lambda: _projection_generation(root))


def _projection_generation_checkout(generation: tuple[Any, ...]) -> tuple[str, str, str, str] | None:
    if len(generation) < 2:
        raise ValueError("Invalid projection generation")
    if generation[1] is None:
        return None
    if len(generation) < 5 or not all(isinstance(value, str) for value in generation[1:5]):
        raise ValueError("Invalid projection checkout identity")
    return generation[1], generation[2], generation[3], generation[4]


def _projection_cache_key(
    generation: tuple[Any, ...], records: Iterable[tuple[str, str, int]],
) -> str:
    coverage = hashlib.sha256(json_dumps(sorted(records)).encode("utf-8")).hexdigest()
    return json_dumps((generation, coverage, _projection_key_checksum(generation, coverage)))


def _projection_key_checksum(generation: tuple[Any, ...], coverage: str) -> str:
    return hashlib.sha256(json_dumps((generation, coverage)).encode("utf-8")).hexdigest()


def _projection_records_with_presence(con: sqlite3.Connection, root: Path) -> sqlite3.Cursor:
    return con.execute(
        """SELECT record_kind, record_id, (
            (record_kind='task' AND EXISTS (
                SELECT 1 FROM agent_tasks_projection WHERE task_id=r.record_id)) OR
            (record_kind='memory' AND EXISTS (
                SELECT 1 FROM agent_memory_records WHERE record_id=r.record_id)) OR
            (record_kind='incident' AND EXISTS (
                SELECT 1 FROM agent_incidents WHERE incident_id=r.record_id))
        ) FROM agent_project_projection_records AS r WHERE repo_root=?""",
        (str(root),),
    )


def _retained_snapshot(con: sqlite3.Connection, key: str, task_ids: list[str]) -> str | None:
    """Pin the runtime rows we deliberately left to a different worktree.

    Never add these to this checkout's owned inventory. Deletion, reassignment
    or a changed checkpoint must go through the full collision checks again.
    """
    digest = hashlib.sha256()
    for task_id in task_ids:
        row = con.execute(
            "SELECT owner, checkpoint FROM agent_tasks_projection WHERE task_id=?", (task_id,)
        ).fetchone()
        if not row or row[0] == "canonical-git":
            return None
        digest.update(json_dumps([task_id, *row]).encode("utf-8"))
    return json_dumps({"key": key, "retained": task_ids, "identity": digest.hexdigest()})


def ensure_agent_os_layout(repo_root: Path | str) -> None:
    """Ensure directory structure exists under `.local-ai-hub/agent-os/`."""
    base = Path(repo_root) / ".local-ai-hub" / "agent-os"
    for subdir in AGENT_OS_SUBDIRS:
        (base / subdir).mkdir(parents=True, exist_ok=True)


def is_agent_state_git_canonical(repo_root: Path | str) -> bool:
    """Return True if the repository is configured for canonical Git-first Agent OS."""
    base = Path(repo_root) / ".local-ai-hub" / "agent-os"
    manifest_path = Path(repo_root) / ".local-ai-hub" / "project.json"
    return base.is_dir() and manifest_path.is_file()


def rebuild_agent_state_projection(
    repo_root: Path | str,
    state_dir: Path | str,
) -> dict[str, Any]:
    """Rebuild SQLite projection tables from canonical Git-backed records.

    Allows a fresh clone without an existing database to immediately execute
    queries against canonical tasks, memory, and incidents.
    """
    return _rebuild_agent_state_projection(repo_root, state_dir)


def _rebuild_agent_state_projection(
    repo_root: Path | str,
    state_dir: Path | str,
    *,
    preflight: tuple[tuple[Any, ...], RepoKnowledgeStore, str] | None = None,
) -> dict[str, Any]:
    """Rebuild, optionally reusing validated preflight local to one request."""
    root = Path(repo_root).resolve(strict=True)
    if preflight is None:
        try:
            checkout_generation = _projection_generation(root)
        except (OSError, ValueError, RuntimeError, RepoPlanError) as exc:
            return {"success": False, "error": f"Git checkout snapshot is unavailable: {exc}"}
        try:
            store = RepoKnowledgeStore(root)
            publication_epoch = store.read_epoch()
        except (OSError, ValueError, RuntimeError, RepoPlanError) as exc:
            return {"success": False, "error": f"Canonical project state is unavailable: {exc}"}
    else:
        checkout_generation, store, publication_epoch = preflight
        try:
            if (
                store.root != root
                or (not store._read_only
                    and store._checkout_identity != _projection_generation_checkout(checkout_generation))
            ):
                return {"success": False, "error": "Projection rebuild preflight identity is invalid"}
            store.require_read_epoch(publication_epoch)
        except (OSError, ValueError, RuntimeError, RepoPlanError) as exc:
            return {"success": False, "error": f"Canonical records changed before projection rebuild: {exc}"}
    try:
        manifest, _ = store.manifest()
        project_id = project_scope_id(root, reuse_git_config=True)
        worktree_id = worktree_scope_id(root)
        if manifest["project_id"] != project_id:
            raise RepoPlanValidationError("Project identity changed during projection rebuild")
        records, task_identities = _read_projection_records(store, project_id)
        try:
            needs_task_snapshot = any(
                "verified_execution" in record.get("payload", {}).get("contract", {}).get("slo_profile", {})
                for record in records["tasks"]
            )
            # Explicit restore and cold bootstrap still bind imports before
            # opening a write transaction. Refreshes can reuse existing pins.
            bootstrap = preflight is None or not (Path(state_dir) / "agent_state.sqlite").is_file()
            task_source_snapshot = repository_snapshot_id(root) if needs_task_snapshot and bootstrap else None
        except (OSError, RepoPlanValidationError) as exc:
            return {
                "success": False,
                "error": f"Git source snapshot is unavailable: {exc}",
                "error_code": "task_snapshot_unavailable",
            }
        store.require_read_epoch(publication_epoch)
    except (OSError, ValueError, RuntimeError, RepoPlanError) as exc:
        return {"success": False, "error": f"Canonical project state is unavailable: {exc}"}
    repository_key = _incident_scope_key("repository", project_id)
    if not repository_key:
        return {"success": False, "error": "Repository incident scope could not be derived"}
    tasks = records["tasks"]
    memory_records = records["memory"]
    incidents = records["incidents"]
    db_path = Path(state_dir).resolve() / "agent_state.sqlite"
    competing_attempts = competing_project_task_attempts(tasks)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if not db_path.exists():
        from .agent_events import AgentStateStore
        from .agent_memory import MemoryStore
        from .agent_incidents import IncidentStore

        local_state = AgentStateStore(db_path)
        MemoryStore(local_state)
        IncidentStore(local_state)
    counts = {"tasks": 0, "memory": 0, "incidents": 0}
    retained_runtime_tasks: set[str] = set()
    preserved_runtime_memories: set[str] = set()
    now = time.time()

    with closing(sqlite3.connect(str(db_path))) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        _ensure_projection_schema(con)
        # A checkout change requires new pins even if the portable record
        # is byte-identical (e.g. the first commit publishing a planned task).
        reuse_pins = False
        if preflight is not None:
            previous = con.execute(
                "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?", (str(root),)
            ).fetchone()
            if previous:
                try:
                    prior = json.loads(previous[0])
                    if isinstance(prior, dict):
                        prior = json.loads(prior["key"])
                    reuse_pins = prior[0][:-2] == list(checkout_generation[:-2])
                except (KeyError, TypeError, IndexError, ValueError, RecursionError):
                    pass
        # An attempted rebuild must not leave a previous success cached when
        # validation of the replacement rows fails or a runtime collision occurs.
        con.execute("DELETE FROM agent_project_projection_snapshots WHERE repo_root=?", (str(root),))
        con.commit()
        con.execute("BEGIN IMMEDIATE")

        # 1. Rebuild tasks projection
        from .agent_task_rollback import assert_no_pending_rollbacks
        assert_no_pending_rollbacks(str(root), (rec["payload"]["task_id"] for rec in tasks))
        for task_rec in tasks:
            payload = task_rec.get("payload", {})
            task_id = payload.get("task_id")
            if not task_id:
                continue
            task_contract = GoalContract.from_dict(payload.get("contract", {}))
            contract_json = json_dumps(task_contract.to_dict())
            existing = con.execute(
                "SELECT checkpoint, owner, contract, context FROM agent_tasks_projection WHERE task_id=?", (task_id,)
            ).fetchone()
            owned = None
            if existing:
                try:
                    existing_checkpoint = json.loads(existing[0] or "{}")
                    existing_scope = existing_checkpoint.get("state_data", {}).get("_agent_task_scope", {})
                    if not isinstance(existing_scope, dict):
                        existing_scope = {}
                except (AttributeError, TypeError, ValueError):
                    existing_scope = {}
                existing_root = existing_scope.get("repo_root")
                existing_project_id = existing_scope.get("project_id")
                if existing_root and existing_root != str(root) and existing_project_id != project_id:
                    con.rollback()
                    return {"success": False, "error": f"Task ID is already projected from another repository: {task_id}"}
                owned = con.execute(
                    "SELECT 1 FROM agent_project_projection_records WHERE repo_root=? AND record_kind='task' AND record_id=?",
                    (str(root), task_id),
                ).fetchone()
                if not owned and existing[1] != "canonical-git":
                    existing_worktree_id = existing_scope.get("worktree_id")
                    if (
                        type(existing_scope.get("version")) is int
                        and existing_scope["version"] == 4
                        and existing_project_id == project_id
                        and isinstance(existing_root, str)
                        and Path(existing_root).is_absolute()
                        and Path(existing_root) != root
                        and isinstance(existing_worktree_id, str)
                        and existing_worktree_id
                        and existing_worktree_id != worktree_id
                    ):
                        retained_runtime_tasks.add(task_id)
                        continue
                    con.rollback()
                    return {"success": False, "error": f"Task ID belongs to live runtime state and cannot be overwritten: {task_id}"}

            checkpoint_data = dict(payload.get("checkpoint", {}))
            task_snapshot = None
            if "verified_execution" in task_contract.slo_profile:
                if reuse_pins:
                    task_snapshot = _existing_task_snapshot(
                        existing, root, project_id, worktree_id, json.loads(contract_json), checkpoint_data,
                    )
                if task_snapshot is None:
                    try:
                        if task_source_snapshot is None:
                            task_source_snapshot = repository_snapshot_id(root)
                    except (OSError, RepoPlanValidationError) as exc:
                        con.rollback()
                        return {"success": False, "error_code": "task_snapshot_unavailable",
                                "error": f"Git source snapshot is unavailable: {exc}"}
                    task_snapshot = task_source_snapshot
            checkpoint_data["state_data"] = {
                "_agent_task_scope": {
                    "version": 4,
                    "project_id": project_id,
                    "worktree_id": worktree_id,
                    "repo_root": str(root),
                    "snapshot_id": task_snapshot,
                }
            }
            if task_id in competing_attempts:
                checkpoint_data["state_data"]["_agent_task_lineage"] = {
                    "schema_version": 1,
                    "competing_attempt_ids": competing_attempts[task_id],
                }
            checkpoint_projection = TaskCheckpoint.from_dict(checkpoint_data).to_dict()
            checkpoint_json = json_dumps(checkpoint_projection)
            branch = (
                checkout_generation[4]
                if len(checkout_generation) > 4 and isinstance(checkout_generation[4], str)
                else ""
            )
            context = {
                "repository_id": project_id,
                "clone_id": "",
                "worktree_id": worktree_id,
                "branch": branch,
                "task_id": task_id,
                "session_id": "",
            }
            status = payload.get("status", "planned")
            # Canonical project records accept the plan-facing spelling, while
            # the runtime TaskStore uses TaskStatus.ACTIVE.
            if status == "in_progress":
                status = "active"

            if existing:
                if existing_root and existing_root != str(root):
                    existing_checkpoint["state_data"]["_agent_task_scope"]["repo_root"] = str(root)
                    existing_checkpoint["state_data"]["_agent_task_scope"]["worktree_id"] = worktree_id
                    existing_checkpoint["state_data"]["_agent_task_scope"]["snapshot_id"] = task_snapshot
                    try:
                        existing_checkpoint_fields = {
                            key: value for key, value in existing_checkpoint.items() if key != "state_data"
                        }
                        canonical_checkpoint_fields = {
                            key: value for key, value in checkpoint_projection.items() if key != "state_data"
                        }
                        same_content = (
                            existing_project_id == project_id
                            and json.loads(existing[2] or "{}") == json.loads(contract_json)
                            and existing_checkpoint_fields == canonical_checkpoint_fields
                        )
                    except (TypeError, ValueError):
                        same_content = False
                    if not same_content:
                        con.rollback()
                        return {"success": False, "error": f"Conflicting task revision across checkouts: {task_id}"}
                if owned and existing_project_id == project_id:
                    local_state_data = existing_checkpoint.get("state_data", {})
                    if isinstance(local_state_data, dict):
                        refreshed_state_data = dict(local_state_data)
                        current_scope = checkpoint_data["state_data"]["_agent_task_scope"]
                        if existing[1] == "canonical-git" and existing_root == str(root) and existing_scope == current_scope:
                            pin = _session_projection_pin(
                                current_scope, _projection_generation_checkout(checkout_generation), task_identities[task_id],
                            )
                            context["session_id"] = _repaired_projection_session(con, context, existing[3], pin)
                        # Source IDs belong to this physical checkout's evidence
                        # store. Retain them across a projection refresh of the
                        # same task meaning, never import them into another
                        # checkout or attach them to a changed Git checkpoint.
                        # A retained reference can be stale: proof consumers must
                        # still validate its current source hash independently.
                        local_evidence = existing_checkpoint.get("evidence_ids")
                        if (
                            existing_root == str(root)
                            and type(existing_scope.get("version")) is int
                            and existing_scope["version"] == 4
                            and existing_scope.get("worktree_id") == worktree_id
                            and isinstance(existing_scope.get("snapshot_id"), str)
                            and existing_scope["snapshot_id"]
                            and _same_portable_task_checkpoint(existing_checkpoint, checkpoint_data)
                            and isinstance(local_evidence, list)
                            and all(isinstance(item, str) for item in local_evidence)
                        ):
                            try:
                                same_contract = json.loads(existing[2] or "{}") == json.loads(contract_json)
                            except (TypeError, ValueError):
                                same_contract = False
                            if same_contract:
                                checkpoint_data["evidence_ids"] = list(local_evidence)
                        if (
                            existing_root == str(root)
                            and status in {"active", "waiting", "verifying"}
                            and existing_scope.get("snapshot_id")
                            and existing_scope.get("snapshot_id") != current_scope["snapshot_id"]
                        ):
                            current_scope = existing_scope
                        refreshed_state_data["_agent_task_scope"] = current_scope
                        if "repo_root" in refreshed_state_data:
                            refreshed_state_data["repo_root"] = str(root)
                        checkpoint_data["state_data"] = refreshed_state_data
                        checkpoint_projection = TaskCheckpoint.from_dict(checkpoint_data).to_dict()
                        checkpoint_json = json_dumps(checkpoint_projection)
            con.execute(
                """INSERT INTO agent_tasks_projection (
                    task_id, status, contract, checkpoint, context, owner, lease_id, receipts,
                    created_at, updated_at, heartbeat_expires_at
                ) VALUES (?, ?, ?, ?, ?, 'canonical-git', '', '{}', ?, ?, 0)
                ON CONFLICT(task_id) DO UPDATE SET
                    status=excluded.status,
                    contract=excluded.contract,
                    checkpoint=excluded.checkpoint,
                    context=CASE WHEN agent_tasks_projection.owner='canonical-git'
                                 THEN excluded.context ELSE agent_tasks_projection.context END,
                    updated_at=excluded.updated_at
                """,
                (task_id, status, contract_json, checkpoint_json, json_dumps(context), now, now),
            )
            counts["tasks"] += 1

        # 2. Rebuild memory records
        for mem_rec in memory_records:
            payload = mem_rec.get("payload", {})
            record_id = payload.get("record_id")
            if not record_id:
                continue
            canonical_scope = payload.get("scope", "project")
            if canonical_scope in {"task", "branch"}:
                scope = canonical_scope
                scope_id = str(payload.get("scope_id", ""))
            else:
                scope = "repository"
                scope_id = project_id
            runtime_kind = {
                "concept": "fact",
                "fact": "fact",
                "pattern": "convention",
                "rule": "convention",
                "decision": "decision",
                "negative_knowledge": "rejected_approach",
            }.get(payload.get("kind", "fact"))
            if runtime_kind is None:
                con.rollback()
                return {"success": False, "error": f"Unsupported canonical memory kind: {record_id}"}
            value_val = payload.get("value")
            # Unmarked projection rows are adopted only when their stored value text matches.
            value_str = json.dumps(value_val, ensure_ascii=False, separators=(", ", ": "))
            canonical_digest = hashlib.sha256(
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            runtime_sensitivity = "normal"
            provenance = json.dumps({
                "repository_id": project_id,
                "root": str(root),
                **({"task_id": scope_id} if scope == "task" else {}),
                **({"branch": scope_id} if scope == "branch" else {}),
                "_agent_project_scope": {
                    "version": 2, "repo_root": str(root), "project_id": project_id,
                },
            }, separators=(",", ":"))
            existing = con.execute(
                """SELECT kind, scope, scope_id, key, value, provenance
                   FROM agent_memory_records WHERE record_id=?""",
                (record_id,),
            ).fetchone()
            if existing:
                try:
                    existing_provenance = json.loads(existing[5] or "{}")
                    existing_scope = existing_provenance.get("_agent_project_scope", {})
                    existing_root = existing_scope.get("repo_root")
                    existing_project_id = existing_scope.get("project_id")
                except (TypeError, ValueError, AttributeError):
                    existing_provenance = {}
                    existing_scope = {}
                    existing_root = None
                    existing_project_id = None
                if existing_root and existing_root != str(root) and existing_project_id != project_id:
                    con.rollback()
                    return {"success": False, "error": f"Memory ID is already projected from another repository: {record_id}"}
                owned = con.execute(
                    "SELECT 1 FROM agent_project_projection_records WHERE repo_root=? AND record_kind='memory' AND record_id=?",
                    (str(root), record_id),
                ).fetchone()
                matches_canonical = (
                    existing_project_id == project_id
                    and existing[0] == runtime_kind
                    and existing[1] == scope
                    and existing[2] == scope_id
                    and existing[3] == payload.get("key", "")
                    and existing[4] == value_str
                    and existing_scope.get("version") == 2
                )
                same_project_runtime = (
                    existing_root == str(root)
                    and existing_project_id == project_id
                    and existing_scope.get("version") == 2
                )
                conflict_digest = existing_provenance.get("_agent_canonical_conflict_hash")
                if same_project_runtime and not matches_canonical:
                    if conflict_digest == canonical_digest:
                        preserved_runtime_memories.add(record_id)
                        continue
                    if conflict_digest is None and not owned:
                        existing_provenance["_agent_canonical_conflict_hash"] = canonical_digest
                        con.execute(
                            "UPDATE agent_memory_records SET provenance=? WHERE record_id=?",
                            (json.dumps(existing_provenance, ensure_ascii=False, separators=(",", ":")), record_id),
                        )
                        preserved_runtime_memories.add(record_id)
                        continue
                if not owned and not matches_canonical and not same_project_runtime:
                    con.rollback()
                    return {"success": False, "error": f"Memory ID belongs to unmarked runtime state and cannot be overwritten: {record_id}"}
            con.execute(
                """INSERT INTO agent_memory_records (
                    record_id, kind, scope, scope_id, key, value, status, confidence,
                    source, evidence_ids, sensitivity, contradicts_record_id,
                    supersedes_record_id, quarantine_reason, provenance, created_at,
                    updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(record_id) DO UPDATE SET
                    kind=excluded.kind,
                    scope=excluded.scope,
                    value=excluded.value,
                    confidence=excluded.confidence,
                    key=excluded.key,
                    source=excluded.source,
                    sensitivity=excluded.sensitivity,
                    quarantine_reason=excluded.quarantine_reason,
                    scope_id=excluded.scope_id,
                    provenance=excluded.provenance,
                    contradicts_record_id=excluded.contradicts_record_id,
                    supersedes_record_id=excluded.supersedes_record_id,
                    expires_at=excluded.expires_at,
                    created_at=COALESCE(?, agent_memory_records.created_at),
                    updated_at=excluded.updated_at
                """,
                (
                    record_id,
                    runtime_kind,
                    scope,
                    scope_id,
                    payload.get("key", ""),
                    value_str,
                    "quarantined" if payload.get("quarantine_reason") else "active",
                    payload.get("confidence", 1.0),
                    payload.get("source", "agent"),
                    "[]",
                    runtime_sensitivity,
                    payload.get("contradicts_record_id", ""),
                    payload.get("supersedes_record_id", ""),
                    payload.get("quarantine_reason", ""),
                    provenance,
                    float(payload.get("created_at", now)),
                    float(payload.get("updated_at", now)),
                    float(payload["expires_at"]) if payload.get("expires_at") is not None else None,
                    float(payload["created_at"]) if "created_at" in payload else None,
                ),
            )
            counts["memory"] += 1

        # 3. Rebuild incidents
        for inc_rec in incidents:
            payload = inc_rec.get("payload", {})
            incident_id = payload.get("incident_id")
            if not incident_id:
                continue
            existing = con.execute(
                "SELECT operation_class, error_class, signature_hash, repository_key, redacted_message, resolved, verified_fix, ignored, expires_at, created_at, updated_at "
                "FROM agent_incidents WHERE incident_id=?",
                (incident_id,),
            ).fetchone()
            if existing:
                owned = con.execute(
                    "SELECT 1 FROM agent_project_projection_records WHERE repo_root=? AND record_kind='incident' AND record_id=?",
                    (str(root), incident_id),
                ).fetchone()
                matches_canonical = (
                    existing[0] == payload.get("operation_class", "agent")
                    and existing[1] == payload.get("error_class", "RuntimeError")
                    and existing[2] == payload.get("signature_hash", "")
                    and existing[3] == repository_key
                    and existing[4] == payload.get("redacted_message", "")
                    and existing[5] == (1 if payload.get("resolved") else 0)
                    and (existing[6] or "") == (payload.get("verified_fix") or "")
                    and existing[7] == (1 if payload.get("ignored") is True else 0)
                    and existing[8] == payload.get("expires_at")
                    and (payload.get("created_at") is None or existing[9] == payload["created_at"])
                    and (payload.get("updated_at") is None or existing[10] == payload["updated_at"])
                )
                if not owned and not matches_canonical:
                    con.rollback()
                    return {"success": False, "error": f"Incident ID belongs to unmarked runtime state and cannot be overwritten: {incident_id}"}
            con.execute(
                """INSERT INTO agent_incidents (
                    incident_id, operation_class, error_class, signature_hash, resolved,
                    redacted_message, root_cause, verified_fix, confidence,
                    affected_paths, created_at, updated_at, state_revision, attempts,
                    evidence_ids, repository_key, ignored, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '[]', ?, ?, ?)
                ON CONFLICT(incident_id) DO UPDATE SET
                    operation_class=excluded.operation_class,
                    error_class=excluded.error_class,
                    signature_hash=excluded.signature_hash,
                    redacted_message=excluded.redacted_message,
                    resolved=excluded.resolved,
                    verified_fix=excluded.verified_fix,
                    root_cause=excluded.root_cause,
                    confidence=excluded.confidence,
                    affected_paths=excluded.affected_paths,
                    state_revision=excluded.state_revision,
                    repository_key=excluded.repository_key,
                    ignored=excluded.ignored,
                    expires_at=excluded.expires_at,
                    created_at=excluded.created_at,
                    updated_at=excluded.updated_at
                """,
                (
                    incident_id, payload.get("operation_class", "agent"),
                    payload.get("error_class", "RuntimeError"), payload.get("signature_hash", ""),
                    1 if payload.get("resolved") else 0,
                    payload.get("redacted_message", ""), payload.get("root_cause", ""),
                    payload.get("verified_fix", ""), payload.get("confidence", 1.0),
                    json.dumps(payload.get("affected_paths", []), ensure_ascii=False, separators=(",", ":")),
                    payload.get("created_at", now),
                    payload.get("updated_at", now),
                    payload.get("state_revision", ""),
                    repository_key,
                    1 if payload.get("ignored") is True else 0,
                    payload.get("expires_at"),
                ),
            )
            counts["incidents"] += 1

        # Remove stale projections only after the final local checkout owner
        # releases them; another checkout of this project may still need the row.
        task_ids = {str(row.get("payload", {}).get("task_id")) for row in tasks}
        memory_ids = {str(row.get("payload", {}).get("record_id")) for row in memory_records}
        incident_ids = {str(row.get("payload", {}).get("incident_id")) for row in incidents}
        current_ids = {"task": task_ids - retained_runtime_tasks, "memory": memory_ids, "incident": incident_ids}
        indexed_ids = current_ids["task"].copy()
        for record_kind, record_id in con.execute(
            "SELECT record_kind, record_id FROM agent_project_projection_records WHERE repo_root=?",
            (str(root),),
        ).fetchall():
            if record_id in current_ids.get(record_kind, set()):
                continue
            other_owner = con.execute(
                """SELECT 1 FROM agent_project_projection_records
                   WHERE record_kind=? AND record_id=? AND repo_root<>? LIMIT 1""",
                (record_kind, record_id, str(root)),
            ).fetchone()
            if other_owner:
                con.execute(
                    "DELETE FROM agent_project_projection_records WHERE repo_root=? AND record_kind=? AND record_id=?",
                    (str(root), record_kind, record_id),
                )
                continue
            if record_kind == "task":
                removed = con.execute(
                    "DELETE FROM agent_tasks_projection WHERE task_id=? AND owner='canonical-git'",
                    (record_id,),
                )
                if removed.rowcount:
                    indexed_ids.add(record_id)
            elif record_kind == "memory":
                con.execute(
                    """DELETE FROM agent_memory_records
                       WHERE record_id=?
                         AND json_valid(provenance)
                         AND json_extract(provenance, '$._agent_project_scope.project_id')=?""",
                    (record_id, project_id),
                )
            elif record_kind == "incident":
                con.execute(
                    "DELETE FROM agent_incidents WHERE incident_id=? AND repository_key=?",
                    (record_id, repository_key),
                )
            con.execute(
                "DELETE FROM agent_project_projection_records WHERE repo_root=? AND record_kind=? AND record_id=?",
                (str(root), record_kind, record_id),
            )
        for record_kind, record_ids in current_ids.items():
            for record_id in record_ids:
                con.execute(
                "INSERT OR IGNORE INTO agent_project_projection_records (repo_root, record_kind, record_id) VALUES (?, ?, ?)",
                    (str(root), record_kind, record_id),
                )

        # Keep the canonical task text and its search index in one transaction.
        from .agent_tasks import TaskStore

        TaskStore._backfill_task_search_index(con, task_ids=indexed_ids)
        assert_no_pending_rollbacks(str(root), (rec["payload"]["task_id"] for rec in tasks))
        try:
            current_generation = _projection_generation(root)
            store.require_read_epoch(publication_epoch)
        except (OSError, ValueError, RuntimeError, RepoPlanError) as exc:
            con.rollback()
            return {"success": False, "error": f"Canonical records changed during projection rebuild: {exc}"}
        if current_generation != checkout_generation:
            con.rollback()
            return {"success": False, "error": "Git checkout changed during projection rebuild"}
        expected_records = (
            (record_kind, record_id, 1)
            for record_kind, record_ids in current_ids.items()
            for record_id in record_ids
        )
        key = _projection_cache_key(checkout_generation, expected_records)
        if _projection_cache_key(checkout_generation, _projection_records_with_presence(con, root)) != key:
            con.rollback()
            return {"success": False, "error": "Projection coverage could not be confirmed"}
        retained_key = _retained_snapshot(con, key, sorted(retained_runtime_tasks)) if retained_runtime_tasks else key
        if retained_key is not None:
            con.execute(
                "INSERT OR REPLACE INTO agent_project_projection_snapshots (repo_root, generation) VALUES (?, ?)",
                (str(root), retained_key),
            )

        con.commit()

    return {
        "success": True,
        "rebuilt": counts,
        "retained_runtime_tasks": len(retained_runtime_tasks),
        "preserved_runtime_memories": sorted(preserved_runtime_memories),
        "repo_root": str(root),
        "state_dir": str(state_dir),
    }


def ensure_agent_state_projection_current(
    repo_root: Path | str, state_dir: Path | str,
) -> dict[str, Any]:
    """Refresh canonical projections, including lost derived rows or databases."""
    root = Path(repo_root).resolve(strict=True)
    for _ in range(2):
        result = _check_projection(root, state_dir)
        if result is not None:
            return result
    # Bound retries if a busy checkout keeps changing while we validate.
    db = Path(state_dir).resolve() / "agent_state.sqlite"
    gate = _REBUILD_GATES[hash((root, db)) % len(_REBUILD_GATES)]
    with gate.lock:
        result = _check_projection(root, state_dir, locked=True)
    if result is None:
        return {"success": False, "error": "Projection changed during locked validation", "retryable": True}
    return result


def _check_projection(root: Path, state_dir: Path | str, *, locked: bool = False) -> dict[str, Any] | None:
    projection_db = Path(state_dir).resolve() / "agent_state.sqlite"
    gate = _REBUILD_GATES[hash((root, projection_db)) % len(_REBUILD_GATES)]
    revision = gate.revision
    try:
        store = RepoKnowledgeStore(root, read_only=True)
        publication_epoch = store.read_epoch()
        generation = _projection_generation_for_projection(root)
    except _ProjectionScanUnstable as exc:
        return {"success": False, "error_code": "projection_generation_unstable",
                "retryable": True, "error": str(exc)}
    except (OSError, ValueError, RuntimeError, RepoPlanError) as exc:
        return {"success": False, "error": f"Git checkout snapshot is unavailable: {exc}"}

    def miss() -> dict[str, Any] | None:
        if locked:
            try:
                return _rebuild_after_projection_miss(root, state_dir, generation, publication_epoch, store)
            finally:
                gate.revision += 1
        # A waiter must still validate its own checkout and publication epoch.
        # Do that outside the writer lock so a burst doesn't serialize N Git probes.
        with gate.lock:
            if revision != gate.revision:
                return None
            try:
                return _rebuild_after_projection_miss(root, state_dir, generation, publication_epoch, store)
            finally:
                gate.revision += 1

    if not projection_db.is_file():
        return miss()
    try:
        with closing(sqlite3.connect(str(projection_db), timeout=2.0)) as con:
            con.execute("BEGIN")
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required = {
                "agent_project_projection_snapshots", "agent_project_projection_records",
                "agent_tasks_projection", "agent_memory_records", "agent_incidents",
            }
            if required <= tables:
                row = con.execute(
                    "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?", (str(root),)
                ).fetchone()
                if row:
                    if projection_guards_current(con):
                        try:
                            pin = json.loads(row[0])
                            key = pin.get("key") if isinstance(pin, dict) else row[0]
                            decoded = json.loads(key) if isinstance(key, str) else None
                            valid = (isinstance(decoded, list) and len(decoded) == 3
                                     and decoded[0] == list(generation)
                                     and isinstance(decoded[1], str) and len(decoded[1]) == 64
                                     and decoded[2] == _projection_key_checksum(generation, decoded[1]))
                            if valid and not isinstance(pin, dict):
                                store.require_read_epoch(publication_epoch)
                                return {"success": True, "rebuilt": False, "repo_root": str(root)}
                            if valid and isinstance(pin, dict):
                                ids = pin.get("retained")
                                if (isinstance(key, str) and isinstance(ids, list) and 0 < len(ids) <= _MAX_PROJECT_RECORD_FILES
                                        and all(isinstance(item, str) for item in ids)
                                        and _retained_snapshot(con, key, ids) == row[0]):
                                    from .agent_task_rollback import assert_no_pending_rollback
                                    for task_id in ids:
                                        assert_no_pending_rollback(task_id, str(root))
                                    store.require_read_epoch(publication_epoch)
                                    return {"success": True, "rebuilt": False, "repo_root": str(root),
                                            "retained_runtime_tasks": len(ids)}
                        except (TypeError, ValueError, RecursionError):
                            pass
                    # Older databases without the complete guard set retain
                    # the original full coverage verification.
                    records = _projection_records_with_presence(con, root)
                    key = _projection_cache_key(generation, records)
                    if row[0] == key:
                        store.require_read_epoch(publication_epoch)
                        return {"success": True, "rebuilt": False, "repo_root": str(root)}
                    if isinstance(row[0], str) and row[0].startswith("{"):
                        try:
                            pin = json.loads(row[0])
                        except (ValueError, RecursionError):
                            pin = {}
                        ids = pin.get("retained")
                        if (pin.get("key") == key and isinstance(ids, list)
                                and 0 < len(ids) <= _MAX_PROJECT_RECORD_FILES
                                and all(isinstance(item, str) for item in ids)
                                and _retained_snapshot(con, key, ids) == row[0]):
                            from .agent_task_rollback import assert_no_pending_rollback

                            for task_id in ids:
                                assert_no_pending_rollback(task_id, str(root))
                            store.require_read_epoch(publication_epoch)
                            return {"success": True, "rebuilt": False, "repo_root": str(root),
                                    "retained_runtime_tasks": len(ids)}
    except (sqlite3.Error, OSError, ValueError, RuntimeError, RepoPlanError) as exc:
        return {"success": False, "error": f"Projection snapshot lookup failed: {exc}"}
    return miss()


def _rebuild_after_projection_miss(
    root: Path, state_dir: Path | str, generation: tuple[Any, ...], publication_epoch: str,
    store: RepoKnowledgeStore | None = None,
) -> dict[str, Any]:
    try:
        # Reuse the read-only request store. The generation already carries
        # the checkout identity and is rechecked inside the transaction.
        if store is None:
            store = RepoKnowledgeStore(root)
    except (OSError, ValueError, RuntimeError, RepoPlanError) as exc:
        return {"success": False, "error": f"Canonical project state is unavailable: {exc}"}
    from .sqlite_support import retry_busy

    return retry_busy(
        lambda: _rebuild_agent_state_projection(
            root, state_dir, preflight=(generation, store, publication_epoch),
        ),
        retries=5,
        base_delay_seconds=0.05,
    )


def _ensure_projection_schema(con: sqlite3.Connection) -> None:
    """Create the projection tables when rebuilding a clean clone."""
    # Publish the memory table group atomically to concurrent state initializers.
    try:
        con.executescript(
            """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS agent_tasks_projection (
            task_id TEXT PRIMARY KEY, status TEXT NOT NULL, owner TEXT NOT NULL,
            lease_id TEXT NOT NULL, contract TEXT NOT NULL, context TEXT NOT NULL,
            checkpoint TEXT NOT NULL, receipts TEXT NOT NULL,
            heartbeat_expires_at REAL NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS agent_memory_records (
            record_id TEXT PRIMARY KEY, kind TEXT NOT NULL, scope TEXT NOT NULL,
            scope_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
            status TEXT NOT NULL, confidence REAL NOT NULL, source TEXT NOT NULL,
            evidence_ids TEXT NOT NULL, sensitivity TEXT NOT NULL, contradicts_record_id TEXT,
            supersedes_record_id TEXT, quarantine_reason TEXT, provenance TEXT NOT NULL,
            created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL
        );
        CREATE TABLE IF NOT EXISTS agent_entity_relations (
            relation_id TEXT PRIMARY KEY, source_entity TEXT NOT NULL,
            relation TEXT NOT NULL, target_entity TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0, metadata TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL, updated_at REAL NOT NULL,
            repository_id TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS agent_incidents (
            incident_id TEXT PRIMARY KEY, operation_class TEXT NOT NULL, error_class TEXT NOT NULL,
            signature_hash TEXT NOT NULL, redacted_message TEXT NOT NULL, state_revision TEXT NOT NULL,
            attempts INTEGER NOT NULL, evidence_ids TEXT NOT NULL, root_cause TEXT, verified_fix TEXT,
            confidence REAL NOT NULL, resolved INTEGER NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, expires_at REAL, affected_paths TEXT NOT NULL DEFAULT '[]',
            ignored INTEGER NOT NULL DEFAULT 0, repository_key TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS agent_project_projection_records (
            repo_root TEXT NOT NULL, record_kind TEXT NOT NULL, record_id TEXT NOT NULL,
            PRIMARY KEY (repo_root, record_kind, record_id)
        );
        CREATE TABLE IF NOT EXISTS agent_project_projection_snapshots (
            repo_root TEXT PRIMARY KEY, generation TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_tasks_status
            ON agent_tasks_projection (status, heartbeat_expires_at);
        CREATE INDEX IF NOT EXISTS idx_agent_tasks_updated
            ON agent_tasks_projection (updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_agent_tasks_status_updated
            ON agent_tasks_projection (status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_agent_tasks_project_updated
            ON agent_tasks_projection (
                json_extract(CASE WHEN json_valid(checkpoint) THEN checkpoint ELSE '{}' END,
                             '$.state_data._agent_task_scope.project_id'),
                updated_at DESC, task_id DESC
            );
        CREATE INDEX IF NOT EXISTS idx_agent_memory_scope_key
            ON agent_memory_records (scope, key, status);
        CREATE INDEX IF NOT EXISTS idx_agent_memory_scope_identity
            ON agent_memory_records (scope, scope_id, status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_root
            ON agent_memory_records (
                scope,
                json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.root'),
                status, updated_at DESC
            );
        CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_repository
            ON agent_memory_records (
                scope,
                json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.repository_id'),
                status, updated_at DESC
            );
        CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_clone_id
            ON agent_memory_records (
                scope,
                json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.clone_id'),
                status, updated_at DESC
            );
        CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_worktree_id
            ON agent_memory_records (
                scope,
                json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.worktree_id'),
                status, updated_at DESC
            );
        CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_branch
            ON agent_memory_records (
                scope,
                json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.branch'),
                status, updated_at DESC
            );
        CREATE INDEX IF NOT EXISTS idx_agent_memory_updated
            ON agent_memory_records (updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_agent_memory_expires
            ON agent_memory_records (expires_at) WHERE expires_at IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_agent_incidents_fp
            ON agent_incidents (error_class, operation_class, signature_hash, state_revision);
        CREATE INDEX IF NOT EXISTS idx_agent_incidents_lookup
            ON agent_incidents (operation_class, signature_hash, state_revision, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_agent_incidents_recent
            ON agent_incidents (operation_class, signature_hash, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_agent_incidents_scope
            ON agent_incidents (repository_key, ignored, updated_at DESC);
        COMMIT;
        """
        )
        _install_projection_guards(con)
    except BaseException:
        con.rollback()
        raise
