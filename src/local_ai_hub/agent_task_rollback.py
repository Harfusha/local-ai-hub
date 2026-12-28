"""Guarded task rollback with recoverable source and canonical-task publication.

Source files and the task event cannot share a transaction. A private, bounded
intent retains their before-images until the event proves the outcome. Recovery
never overwrites a task, canonical record, or source changed by another writer.
"""
from __future__ import annotations

import base64
from collections.abc import Iterable
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from typing import Any, Iterator, TYPE_CHECKING

if TYPE_CHECKING:
    from .agent_tasks import TaskStore
import uuid

from .agent_events import AgentEvent
from .agent_task_models import (
    ConcurrentTaskUpdateError, TaskCheckpoint, TaskIdempotencyConflictError,
    TaskPlanCheckpointSyncError, TaskScopeSnapshot, TaskState, TaskStatus,
    _preserve_checkpoint_memory_state, _task_scope_root,
)
from .command_rollback import (
    _capture_rollback_postimages, _close_rollback_root, _open_rollback_parent_handle, _restore_rollback_scope,
    _snapshot_rollback_scope,
)
from .command_transactions import RollbackFileSnapshot, RollbackSnapshot
from .file_locks import exclusive_file_update
from .repo_plan.host_hooks import checked_root, confined_path
from .sqlite_support import connect_sqlite

_MAX_SOURCE_BYTES = 4 * 1024 * 1024
_MAX_INTENT_BYTES = 24 * 1024 * 1024
_SE_DACL_PRESENT = 0x0004
_SE_DACL_AUTO_INHERITED = 0x0400
_SE_SELF_RELATIVE = 0x8000


class TaskRollbackRecoveryError(RuntimeError):
    """An interrupted rollback needs reconciliation before further mutations."""

    def __init__(self, task_id: str, *, outcome_unknown: bool = False, mutation_applied: bool | None = None) -> None:
        self.task_id = task_id
        self.outcome_unknown = outcome_unknown
        self.mutation_applied = mutation_applied
        super().__init__(
            f"Task {task_id} rollback requires recovery; retry the same rollback "
            "after resolving the task, repository, or source conflict"
        )


def _intent_path(root: str, task_id: str) -> Path:
    repository = checked_root(Path(root))
    digest = hashlib.sha256(task_id.encode("utf-8")).hexdigest()
    return confined_path(repository, repository / ".local-ai-hub" / "local" / "task-rollbacks" / f"{digest}.json")


def assert_no_pending_rollback(task_id: str, root: str) -> None:
    if _intent_path(root, task_id).exists():
        raise TaskRollbackRecoveryError(task_id)


def assert_no_pending_rollbacks(root: str, task_ids: Iterable[str]) -> None:
    """Check the shared parent once when no recovery records exist."""
    repository = checked_root(Path(root))
    directory = confined_path(repository, repository / ".local-ai-hub" / "local" / "task-rollbacks")
    try:
        with os.scandir(directory) as entries:
            if next(entries, None) is None:
                return
    except FileNotFoundError:
        return
    for task_id in task_ids:
        assert_no_pending_rollback(task_id, root)


def _write_intent(path: Path, record: dict[str, Any]) -> None:
    payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > _MAX_INTENT_BYTES:
        raise ValueError("task rollback recovery record exceeds its byte limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    confined_path(checked_root(path.parents[3]), path)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _remove_intent(path: Path, expected: dict[str, Any]) -> None:
    if _read_intent(path) != expected:
        raise ValueError("rollback recovery record changed before removal")
    path.unlink()
    _sync_directory(path.parent)


def _read_intent(path: Path) -> dict[str, Any]:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_INTENT_BYTES:
            raise ValueError("invalid task rollback recovery file")
        record = json.loads(stream.read(_MAX_INTENT_BYTES + 1))
    if (not isinstance(record, dict) or record.get("version") != 1
            or not isinstance(record.get("files"), dict) or len(record["files"]) > 128):
        raise ValueError("invalid task rollback recovery record")
    return record


def _encode_file(snapshot: RollbackFileSnapshot) -> dict[str, Any]:
    record = asdict(snapshot)
    for name in ("content", "windows_dacl"):
        if record[name] is not None:
            record[name] = base64.b64encode(record[name]).decode("ascii")
    record["xattrs"] = {name: base64.b64encode(value).decode("ascii") for name, value in snapshot.xattrs.items()}
    return record


def _decode_file(record: dict[str, Any]) -> RollbackFileSnapshot:
    if not isinstance(record, dict) or set(record) != set(RollbackFileSnapshot.__dataclass_fields__):
        raise ValueError("invalid rollback file recovery record")
    fields = dict(record)
    for name in ("content", "windows_dacl"):
        if fields[name] is not None:
            fields[name] = base64.b64decode(fields[name], validate=True)
    if fields["windows_dacl"] is not None:
        _windows_dacl_image(fields["windows_dacl"])
    fields["xattrs"] = {name: base64.b64decode(value, validate=True) for name, value in fields["xattrs"].items()}
    if any(fields[key] is not None and type(fields[key]) is not int for key in ("mode", "atime_ns", "mtime_ns")):
        raise ValueError("invalid rollback file metadata")
    return RollbackFileSnapshot(**fields)


def _windows_dacl_image(descriptor: bytes) -> tuple[int, bytes | None]:
    """Read the DACL and control bits from a bounded self-relative descriptor."""
    header_size, acl_header_size = 20, 8
    error = "invalid rollback file DACL"
    if len(descriptor) < header_size or descriptor[0] != 1:
        raise ValueError(error)
    control = int.from_bytes(descriptor[2:4], "little")
    offset = int.from_bytes(descriptor[16:20], "little")
    if not control & _SE_SELF_RELATIVE or (offset and not control & _SE_DACL_PRESENT):
        raise ValueError(error)
    if not offset:
        return control, None
    if offset % 4 or not header_size <= offset <= len(descriptor) - acl_header_size:
        raise ValueError(error)
    acl_size = int.from_bytes(descriptor[offset + 2:offset + 4], "little")
    if not acl_header_size <= acl_size <= len(descriptor) - offset:
        raise ValueError(error)
    return control, descriptor[offset:offset + acl_size]


def _same_windows_dacl(current: bytes | None, expected: bytes | None, *, postimage: bool) -> bool:
    if current == expected:
        return True
    if current is None or expected is None:
        return False
    actual_control, actual_acl = _windows_dacl_image(current)
    expected_control, expected_acl = _windows_dacl_image(expected)
    # Windows can clear its inheritance-history bit when applying an explicit
    # ACL. Preserve protection, all other control bits, and the complete ACL.
    return actual_acl == expected_acl and (
        actual_control == expected_control
        or (postimage and actual_control == expected_control & ~_SE_DACL_AUTO_INHERITED)
    )


def _same_file(left: RollbackFileSnapshot, right: RollbackFileSnapshot, *, postimage: bool = False) -> bool:
    # Access time may change on a read. Every meaningful byte and metadata field
    # must still match a before-image or this operation's intended after-image.
    if left.content is None or right.content is None:
        return left.content is right.content
    return (left.content == right.content and left.mode == (right.mode if right.mode is not None else 0o600)
            and left.xattrs == right.xattrs and (right.mtime_ns is None or left.mtime_ns == right.mtime_ns)
            and _same_windows_dacl(left.windows_dacl, right.windows_dacl, postimage=postimage))


def _capture_guarded_postimages(snapshot: RollbackSnapshot) -> None:
    """Bind writes to the exact bytes and metadata read into the backup."""
    _capture_rollback_postimages(snapshot)
    for name, before in snapshot.files.items():
        postimage = snapshot.postimages[name]
        if not postimage.safe:
            raise ConcurrentTaskUpdateError("rollback source cannot be safely verified")
        if before.content is None:
            if postimage.fingerprint is not None:
                raise ConcurrentTaskUpdateError("rollback source appeared during preparation")
            continue
        metadata = hashlib.sha256()
        if os.name == "nt":
            if before.windows_dacl is not None:
                metadata.update(before.windows_dacl)
        else:
            for key, value in sorted(before.xattrs.items()):
                encoded = key.encode("utf-8", errors="surrogateescape")
                metadata.update(len(encoded).to_bytes(4, "big"))
                metadata.update(encoded)
                metadata.update(len(value).to_bytes(4, "big"))
                metadata.update(value)
        fingerprint = postimage.fingerprint
        if (fingerprint is None or fingerprint[2] != len(before.content)
                or fingerprint[3] != before.mtime_ns or fingerprint[5] != before.mode
                or fingerprint[6] != hashlib.sha256(before.content).hexdigest()
                or fingerprint[7] != metadata.hexdigest()):
            raise ConcurrentTaskUpdateError("rollback source changed during preparation")


def _sync_source_directories(snapshot: RollbackSnapshot) -> None:
    if os.name == "nt":
        return  # The Windows rollback primitive flushes the replacement file.
    for parts in {tuple(name.split("/")[:-1]) for name in snapshot.files}:
        descriptor, owned = _open_rollback_parent_handle(snapshot.root_guard, list(parts))
        try:
            os.fsync(descriptor)
        finally:
            if owned:
                _close_rollback_root(descriptor)


def _source_paths(snapshots: Any, root: str) -> dict[str, bytes | None]:
    if not isinstance(snapshots, dict) or len(snapshots) > 128 or not root:
        raise ValueError("file snapshots require a repository-scoped task and at most 128 files")
    repository = checked_root(Path(root))
    result: dict[str, bytes | None] = {}
    total = 0
    for name, content in snapshots.items():
        if not isinstance(name, str) or not Path(name).is_absolute() or (content is not None and not isinstance(content, str)):
            raise ValueError("file snapshots require absolute paths and text contents")
        path = confined_path(repository, Path(name))
        relative = path.relative_to(repository).as_posix()
        parts = relative.split("/")
        if any(part.casefold() == ".git" for part in parts) or parts[0].casefold() == ".local-ai-hub":
            raise ValueError("file snapshots cannot restore repository control files")
        if not path.parent.is_dir():
            raise ValueError("rollback parent directory is missing; restore the reviewed directory before retrying")
        if relative in result:
            raise ValueError("file snapshot paths must be unique")
        result[relative] = content.encode("utf-8") if content is not None else None
        total += len(result[relative] or b"")
    if total > _MAX_SOURCE_BYTES:
        raise ValueError("file snapshots exceed the 4 MiB capture limit")
    return result


@contextmanager
def _writer_guard(store: Any, root: str, task_id: str, paths: list[str]) -> Iterator[None]:
    from .work_fencing import FencingLeaseStore
    fencing = getattr(store, "fencing_store", None)
    if not isinstance(fencing, FencingLeaseStore):
        fencing = FencingLeaseStore(Path(store.state_store.db_path).parent / "work_fencing.sqlite3")
    work_id = f"task-rollback:{task_id}"
    # Hold the same cross-process lock as commit_guard from attempt inspection
    # through lease release. A process crash releases this OS lock but leaves
    # its longer-lived SQLite attempt active; that orphan must not block recovery.
    with exclusive_file_update(fencing.path, timeout=5.0, reentrant=True):
        previous = fencing.get_active_attempt(root, work_id)
        if previous is not None and re.fullmatch(r"task-rollback-[0-9a-f]{32}", previous.owner_id):
            fencing.release_attempt(previous)
        owner = f"task-rollback-{uuid.uuid4().hex}"
        attempt = fencing.claim_attempt(root, work_id, owner, ttl_seconds=300)
        lease = None
        try:
            lease = fencing.acquire(root, owner, paths, ttl_seconds=300, attempt=attempt)
            with fencing.commit_guard(lease, paths):
                yield
        finally:
            try:
                if lease is not None:
                    fencing.release(lease)
            finally:
                fencing.release_attempt(attempt)


def _same_identity(snapshot: TaskScopeSnapshot, record: dict[str, Any]) -> bool:
    return bool(
        snapshot.root == record["root"] and snapshot.project_id == record["project_id"]
        and snapshot.worktree_id == record["worktree_id"]
        and list(snapshot.fingerprint[:2]) == record["root_identity"]
        and (snapshot.fingerprint[2].hex() if snapshot.fingerprint[2] is not None else None) == record["manifest_digest"]
    )


def _canonical_records(store: Any, current: TaskState, updated: TaskState, event: AgentEvent, root: str) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    from .agent_task_core import _shared_project_task_store
    from .repo_project_tasks import build_project_task_record
    # This unchanged publication is read-only and validates the canonical CAS
    # baseline before any source write can happen.
    store._publish_project_task_update(current, current, event, root)
    canonical = _shared_project_task_store(root)
    before = canonical.get("task", current.task_id, verify_sources=False)["record"]
    after = {**before, "payload": {**before["payload"], **build_project_task_record(canonical, updated.to_dict())["payload"]}}
    return canonical, before, after


def _recover_locked(store: Any, current: TaskState, path: Path, record: dict[str, Any]) -> bool:
    """Keep committed source, or compensate a definitively uncommitted attempt."""
    scope = current.checkpoint.state_data.get("_agent_task_scope", {})
    if (record.get("task_id") != current.task_id or record.get("root") != _task_scope_root(current)
            or record.get("project_id") != scope.get("project_id")
            or record.get("worktree_id") != scope.get("worktree_id")
            or not _same_identity(TaskScopeSnapshot.capture(record["root"], require_current_snapshot=False), record)):
        raise TaskRollbackRecoveryError(current.task_id)
    event = store.state_store.event_by_idempotency_key(f"task:{current.task_id}", record["idempotency_key"])
    if event is not None:
        if event.kind != "task.rolled_back" or event.event_id != record["event_id"]:
            raise TaskRollbackRecoveryError(current.task_id)
        _remove_intent(path, record)
        return True
    if store._plan_sync_task_digest(current) != record["previous_task_digest"]:
        raise TaskRollbackRecoveryError(current.task_id)
    from .agent_task_core import _shared_project_task_store
    canonical = _shared_project_task_store(record["root"])
    actual = canonical.get("task", current.task_id, verify_sources=False)
    if actual["record"] not in (record["canonical_before"], record["canonical_after"]):
        raise TaskRollbackRecoveryError(current.task_id)
    snapshot = None
    try:
        if record["files"]:
            # Validate the journal's paths by the same control-path and
            # confinement rules as a new request before opening any source.
            _source_paths({str(Path(record["root"]) / name): None for name in record["files"]}, record["root"])
            snapshot, error = _snapshot_rollback_scope(record["root"], list(record["files"]))
            if snapshot is None:
                raise ValueError(error)
            before_files = {}
            for name, images in record["files"].items():
                before, after = _decode_file(images["before"]), _decode_file(images["after"])
                observed = snapshot.files[name]
                if not (_same_file(observed, before) or _same_file(observed, after, postimage=True)):
                    raise TaskRollbackRecoveryError(current.task_id)
                before_files[name] = before
            _capture_guarded_postimages(snapshot)
            _restore_rollback_scope(record["root"], replace(snapshot, files=before_files))
            _sync_source_directories(snapshot)
        recovery_scope = TaskScopeSnapshot.capture(record["root"], require_current_snapshot="verified_execution" in current.contract.slo_profile)
        if not _same_identity(recovery_scope, record):
            raise TaskRollbackRecoveryError(current.task_id)
        if actual["record"] != record["canonical_before"]:
            result = canonical.save(
                record["canonical_before"], expected_revision=actual["revision"],
                owner="task-rollback-recovery", idempotency_key=f"rollback-recovery-{record['event_id']}",
                authorize_write=recovery_scope.is_current,
            )
            if result.get("success") is not True:
                raise TaskRollbackRecoveryError(current.task_id)
        _, pending = store._plan_sync_paths(current.task_id)
        if record["plan_intent_before"] is None:
            pending.unlink(missing_ok=True)
        else:
            store._write_plan_sync_intent(pending, record["plan_intent_before"])
        _remove_intent(path, record)
        return False
    finally:
        if snapshot is not None:
            _close_rollback_root(snapshot.root_guard)


def _recover(store: Any, current: TaskState, path: Path) -> None:
    try:
        record = _read_intent(path)
        paths = list(record["files"]) + [f".local-ai-hub/agent-os/tasks/{current.task_id}.json"]
        with _writer_guard(store, _task_scope_root(current), current.task_id, paths):
            lock, _ = store._plan_sync_paths(current.task_id)
            with exclusive_file_update(store._plan_commit_lock(lock)):
                if not path.exists():
                    return
                locked_record = _read_intent(path)
                if locked_record != record:
                    raise TaskRollbackRecoveryError(current.task_id)
                _recover_locked(store, store.get(current.task_id), path, locked_record)
    except TaskRollbackRecoveryError:
        raise
    except Exception as exc:
        raise TaskRollbackRecoveryError(current.task_id, outcome_unknown=True) from exc


def _previous_checkpoint(store: Any, task_id: str) -> TaskCheckpoint:
    with closing(connect_sqlite(store.state_store.db_path)) as connection:
        rows = connection.execute(
            "SELECT payload FROM agent_events WHERE stream_id=? AND kind='task.checkpointed' ORDER BY seq DESC LIMIT 2",
            (f"task:{task_id}",),
        ).fetchall()
    return TaskCheckpoint.from_dict(json.loads(rows[1][0])) if len(rows) == 2 else TaskCheckpoint()


def _updated_state(store: Any, current: TaskState) -> TaskState:
    from .execution_problems import PROBLEM_DISPOSITION_KEY, PROBLEM_REPORT_KEY
    from .execution_steering import GRAPH_REVISION_KEY
    from .verified_execution import MUTATION_FRESHNESS_KEY
    checkpoint = _previous_checkpoint(store, current.task_id)
    data = dict(checkpoint.state_data)
    # Context can rewind; current ownership, memory decisions, issue history,
    # portable ancestry, and verification freshness cannot.
    protected = {key for key in set(data) | set(current.checkpoint.state_data)
                 if key.startswith("_") or key.startswith("memory_")}
    protected.update({"repo_root", "worktree", "adopted_owners", "contract_revision", "contract_history"})
    for key in protected:
        data.pop(key, None)
        if key in current.checkpoint.state_data:
            data[key] = current.checkpoint.state_data[key]
    for key in (PROBLEM_DISPOSITION_KEY, PROBLEM_REPORT_KEY, GRAPH_REVISION_KEY):
        data.pop(key, None)
    generation = current.checkpoint.state_data.get("mutation_generation", 0)
    if type(generation) is not int or generation < 0:
        raise ValueError("task mutation_generation must be a non-negative integer")
    data["mutation_generation"] = generation + 1
    data[MUTATION_FRESHNESS_KEY] = {"generation": generation + 1, "criteria": {
        criterion: generation + 1 for criterion in current.contract.acceptance_criteria
    }}
    checkpoint = _preserve_checkpoint_memory_state(
        current.checkpoint.state_data, replace(checkpoint, state_data=data),
        allow_server_mutation_freshness=True,
    )
    status = TaskStatus.ACTIVE if current.status in {TaskStatus.VERIFYING, TaskStatus.FAILED, TaskStatus.BLOCKED} else current.status
    now = time.time()
    return replace(current, status=status, checkpoint=checkpoint, updated_at=now,
                   heartbeat_expires_at=now + store.default_heartbeat_ttl if status == TaskStatus.ACTIVE else current.heartbeat_expires_at)


def rollback_task(store: TaskStore, task_id: str, *, actor: str, idempotency_key: str, reason: str,
                  response_budget_tokens: int | None) -> TaskState:
    for value, name in ((actor, "actor"), (reason, "reason")):
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise ValueError(f"rollback {name} must be nonempty text")
    if not isinstance(idempotency_key, str) or "\x00" in idempotency_key or idempotency_key != idempotency_key.strip():
        raise ValueError("rollback idempotency_key must be canonical text")
    current = store.get(task_id)
    if current is None:
        raise KeyError(f"Task {task_id} not found")
    root = _task_scope_root(current)
    if root and _intent_path(root, task_id).exists():
        store._preflight_response_budget(current, response_budget_tokens)
        _recover(store, current, _intent_path(root, task_id))
    if idempotency_key:
        replay = store.state_store.event_by_idempotency_key(f"task:{task_id}", idempotency_key)
        if replay is not None:
            if replay.kind != "task.rolled_back" or replay.actor != actor or replay.payload.get("reason") != reason:
                raise TaskIdempotencyConflictError("rollback idempotency key was already used for another request")
            current = store.get(task_id)
            if current is None:
                raise KeyError(f"Task {task_id} not found")
            store._preflight_response_budget(current, response_budget_tokens)
            _sync_plan(store, current)
            return current
    current = store._task_for_mutation(task_id)
    if current is None:
        raise KeyError(f"Task {task_id} not found")
    if current.status in {TaskStatus.COMPLETED, TaskStatus.CANCELLED}:
        raise ValueError("terminal tasks cannot be rolled back; create a new task attempt")
    if "_pending_fenced_work" in current.checkpoint.state_data:
        raise ValueError("pending fenced work must be recovered before task rollback")
    updated = _updated_state(store, current)
    store._preflight_response_budget(updated, response_budget_tokens)
    event = AgentEvent.create(
        stream_id=f"task:{task_id}", kind="task.rolled_back", actor=actor,
        idempotency_key=idempotency_key or f"rb_{uuid.uuid4().hex}",
        payload={"restored_checkpoint": updated.checkpoint.to_dict(), "reason": reason, "reverted_from_status": current.status.value},
    )
    root = _task_scope_root(current)
    paths = (_source_paths(updated.checkpoint.state_data["file_snapshots"], root)
             if "file_snapshots" in updated.checkpoint.state_data else {})
    if not root:
        return store._commit_update(current, updated, event, allow_server_mutation_freshness=True)
    path = _intent_path(root, task_id)
    lock, pending = store._plan_sync_paths(task_id)
    snapshot = None
    delivery_error: Exception | None = None
    with _writer_guard(store, root, task_id, [*paths, f".local-ai-hub/agent-os/tasks/{task_id}.json"]):
        with exclusive_file_update(store._plan_commit_lock(lock)):
            assert_no_pending_rollback(task_id, root)
            latest = store.get(task_id)
            if latest is None or store._plan_sync_task_digest(latest) != store._plan_sync_task_digest(current):
                raise ConcurrentTaskUpdateError("task changed before rollback; reload and retry")
            formal = "verified_execution" in current.contract.slo_profile
            scope = TaskScopeSnapshot.capture(root, require_current_snapshot=formal)
            if not scope.matches(current, require_current_snapshot=formal) or not scope.is_current():
                raise ConcurrentTaskUpdateError("repository changed before rollback; reload and retry")
            _, before, after = _canonical_records(store, current, updated, event, root)
            if pending.exists():
                previous_plan_intent = store._read_plan_sync_intent(pending)
            else:
                previous_plan_intent = None
            try:
                files = {}
                if paths:
                    snapshot, error = _snapshot_rollback_scope(root, list(paths))
                    if snapshot is None:
                        raise ValueError(error)
                    if sum(len(item.content or b"") for item in snapshot.files.values()) > _MAX_SOURCE_BYTES:
                        raise ValueError("rollback before-images exceed the 4 MiB recovery limit")
                    _capture_guarded_postimages(snapshot)
                    for name, item in snapshot.files.items():
                        desired = replace(item, content=paths[name]) if paths[name] is not None else RollbackFileSnapshot(None, None, {}, None, None, None)
                        files[name] = {"before": _encode_file(item), "after": _encode_file(desired)}
                record = {"version": 1, "task_id": task_id, "root": root, "project_id": scope.project_id,
                          "worktree_id": scope.worktree_id, "root_identity": list(scope.fingerprint[:2]),
                          "manifest_digest": scope.fingerprint[2].hex() if scope.fingerprint[2] is not None else None,
                          "idempotency_key": event.idempotency_key, "event_id": event.event_id,
                          "previous_task_digest": store._plan_sync_task_digest(current), "files": files,
                          "canonical_before": before, "canonical_after": after, "plan_intent_before": previous_plan_intent}
                if not scope.is_current():
                    raise ConcurrentTaskUpdateError("repository changed while preparing rollback")
                _write_intent(path, record)
                try:
                    if snapshot is not None:
                        _restore_rollback_scope(root, replace(snapshot, files={name: _decode_file(images["after"]) for name, images in files.items()}))
                        _sync_source_directories(snapshot)
                    changed_scope = TaskScopeSnapshot.capture(root, require_current_snapshot=formal)
                    if not _same_identity(changed_scope, record):
                        raise ConcurrentTaskUpdateError("repository identity changed during rollback")
                    result = store._commit_update(current, updated, event, allow_server_mutation_freshness=True,
                                                  _rollback_snapshot=changed_scope, _plan_commit_lock_held=True)
                except Exception as exc:
                    try:
                        recovered = store.get(task_id)
                        if recovered is None:
                            raise KeyError(f"Task {task_id} not found during recovery")
                        result = recovered
                        committed = _recover_locked(store, result, path, record)
                    except Exception as recovery_error:
                        raise TaskRollbackRecoveryError(task_id, outcome_unknown=True) from recovery_error
                    if not committed:
                        raise
                    # The event committed but its response was lost. Finish the same
                    # guarded publication as a successful write after releasing locks.
                    delivery_error = exc
                else:
                    _remove_intent(path, record)
            finally:
                if snapshot is not None:
                    _close_rollback_root(snapshot.root_guard)
    _sync_plan(store, result)
    if delivery_error is not None:
        raise TaskRollbackRecoveryError(task_id, mutation_applied=True) from delivery_error
    return result


def _sync_plan(store: Any, task: TaskState) -> None:
    try:
        store._sync_project_plan_checkpoint(task)
    except Exception as exc:
        raise TaskPlanCheckpointSyncError(task.task_id) from exc
