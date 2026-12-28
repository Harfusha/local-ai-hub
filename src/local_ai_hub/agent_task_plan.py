from __future__ import annotations

from typing import TYPE_CHECKING

from .agent_task_contract import TaskStoreContract

from contextlib import closing, contextmanager, ExitStack, nullcontext
from dataclasses import replace
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator, Mapping
import uuid

from .agent_events import AgentEvent
from .agent_identity import ScopeContext
from .agent_task_models import (
    _AGENT_TASK_WRITE_TIMEOUT_SECONDS,
    ConcurrentTaskUpdateError,
    GoalContract,
    TaskCheckpoint,
    TaskPlanCheckpointSyncError,
    TaskIdempotencyConflictError,
    TaskState,
    TaskStatus,
    TaskScopeSnapshot,
    TaskRepositorySnapshotUnavailableError,
    _canonical_repository_root,
    _preserve_checkpoint_memory_state,
    _task_scope_root,
)
from .json_utils import dumps as json_dumps
from .sqlite_support import connect_sqlite, write_transaction


if TYPE_CHECKING:
    from .agent_tasks import TaskStore
else:
    TaskStore = None


@contextmanager
def _task_commit_file_update(path: Path) -> Iterator[None]:
    from .file_locks import exclusive_file_update

    with ExitStack() as stack:
        try:
            stack.enter_context(exclusive_file_update(path))
        except TimeoutError as exc:
            raise ConcurrentTaskUpdateError(
                "Task commit is busy; reload the task before retrying"
            ) from exc
        yield


def _project_task_write_scope_current(
    root: str, project_id: str, worktree_id: str, source_snapshot_id: str | None,
) -> bool:
    """Check project identity and any explicitly required source snapshot."""
    from .agent_task_core import _shared_project_task_store
    from .project_identity import repository_snapshot_id, worktree_scope_id

    try:
        manifest, _ = _shared_project_task_store(root, read_only=True).manifest()
        return (
            bool(project_id and worktree_id)
            and manifest["project_id"] == project_id
            and worktree_scope_id(root) == worktree_id
            and (source_snapshot_id is None or repository_snapshot_id(root) == source_snapshot_id)
        )
    except (OSError, ValueError, RuntimeError):
        return False


def _same_task_create_request(left: dict[str, Any], right: dict[str, Any]) -> bool:
    volatile_fields = {"created_at", "updated_at"}
    return (
        {key: value for key, value in left.items() if key not in volatile_fields}
        == {key: value for key, value in right.items() if key not in volatile_fields}
    )


class TaskPlanSyncMixin(TaskStoreContract):
    def preview_missing_task_projection_recovery(
        self, repo_root: str, *, limit: int = 100, offset: int = 0,
    ) -> dict[str, Any]:
        """Return bounded, root-owned recovery candidates without task payloads."""
        try:
            canonical_root = _canonical_repository_root(repo_root)
        except (OSError, ValueError):
            return {"success": False, "error": "invalid_repository_root"}
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            return {"success": False, "error": "limit_must_be_between_1_and_100"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"success": False, "error": "offset_must_be_nonnegative"}
        with closing(connect_sqlite(self.state_store.db_path)) as con:
            rows = con.execute(
                """SELECT DISTINCT e.stream_id
                   FROM agent_events AS e
                   WHERE e.kind = 'task.created'
                     AND e.stream_id LIKE 'task:%'
                     AND json_extract(
                         CASE WHEN json_valid(e.payload) THEN e.payload ELSE '{}' END,
                         '$.checkpoint.state_data._agent_task_scope.repo_root'
                     ) = ?
                     AND NOT EXISTS (
                         SELECT 1 FROM agent_tasks_projection AS p
                         WHERE p.task_id = substr(e.stream_id, 6)
                     )
                   ORDER BY e.stream_id
                   LIMIT ? OFFSET ?""",
                (canonical_root, limit, offset),
            ).fetchall()
        entries: list[dict[str, Any]] = []
        skipped: dict[str, int] = {}
        for (stream_id,) in rows:
            task_id = str(stream_id)[5:]
            result = self.preview_task_projection_restore(task_id, canonical_root)
            if result.get("reason") == "repository_scope_mismatch":
                continue
            if result.get("reason") in {"invalid_event_history", "event_history_unavailable"}:
                skipped["unverified_scope"] = skipped.get("unverified_scope", 0) + 1
                continue
            if result.get("eligible") is True:
                entries.append({"task_id": task_id, "event_digest": result["event_digest"]})
            else:
                reason = str(result.get("reason", "not_eligible"))
                skipped[reason] = skipped.get(reason, 0) + 1
        return {
            "success": True,
            "entries": entries,
            "eligible_count": len(entries),
            "skipped": skipped,
            "scanned": len(rows),
            "offset": offset,
            "next_offset": offset + len(rows),
            "has_more": len(rows) == limit,
        }

    def restore_task_projections(self, repo_root: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
        """Restore a bounded reviewed batch; each stream commits independently."""
        if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
            return {"success": False, "error": "entries_must_contain_1_to_100_items"}
        task_ids: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"task_id", "event_digest"}:
                return {"success": False, "error": "invalid_recovery_entry"}
            task_id = entry["task_id"]
            digest = entry["event_digest"]
            if (
                not isinstance(task_id, str) or not task_id.strip() or "\x00" in task_id
                or task_id in task_ids or not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)
            ):
                return {"success": False, "error": "invalid_or_duplicate_task_id"}
            task_ids.add(task_id)
        results = []
        for entry in entries:
            try:
                result = self.restore_task_projection(entry["task_id"], repo_root, entry["event_digest"])
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                result = {"success": False, "restored": False, "reason": "storage_write_failed", "task_id": str(entry["task_id"])}
            results.append(result)
        restored = [item["task_id"] for item in results if item.get("restored") is True]
        skipped: dict[str, int] = {}
        for item in results:
            if item.get("restored") is not True:
                reason = str(item.get("reason", "restore_failed"))
                skipped[reason] = skipped.get(reason, 0) + 1
        return {"success": not any(item.get("success") is False for item in results), "restored": restored, "restored_count": len(restored), "skipped": skipped}

    def preview_task_projection_restore(self, task_id: str, repo_root: str) -> dict[str, Any]:
        """Preview restore only when a task's complete history is its creation event."""
        task_id = str(task_id or "").strip()
        try:
            canonical_root = _canonical_repository_root(repo_root)
        except (OSError, ValueError):
            return {"success": False, "eligible": False, "reason": "invalid_repository_root"}
        if not task_id or "\x00" in task_id:
            return {"success": False, "eligible": False, "reason": "invalid_task_id"}
        with closing(connect_sqlite(self.state_store.db_path)) as con:
            row = con.execute(
                "SELECT * FROM agent_tasks_projection WHERE task_id = ?", (task_id,)
            ).fetchone()
        existing = self._row_to_state(row) if row else None
        if existing is not None:
            if _task_scope_root(existing) == canonical_root:
                return {"success": True, "eligible": False, "reason": "projection_exists", "task_id": task_id}
            return {"success": False, "eligible": False, "reason": "task_not_found"}
        try:
            page = self.state_store.event_page(f"task:{task_id}", after_seq=0, limit=2)
            if page.get("success") is not True:
                return {"success": False, "eligible": False, "reason": "event_history_unavailable", "task_id": task_id}
            events = page.get("events", [])
            if (
                page.get("has_more") is True
                or page.get("gap_ranges")
                or page.get("first_retained_seq") != 1
                or page.get("last_seq") != 1
                or len(events) != 1
            ):
                return {"success": True, "eligible": False, "reason": "history_not_creation_only", "task_id": task_id}
            event = AgentEvent.from_dict(events[0])
            if event.seq != 1 or event.stream_id != f"task:{task_id}" or event.kind != "task.created":
                return {"success": True, "eligible": False, "reason": "invalid_creation_event", "task_id": task_id}
            state = TaskState.from_dict(event.payload)
            if (
                state.task_id != task_id
                or state.status is not TaskStatus.PLANNED
                or state.lease_id
                or state.verification_receipts
                or state.heartbeat_expires_at != 0
                or state.checkpoint.state_data.get("worktree") is not None
            ):
                return {"success": True, "eligible": False, "reason": "invalid_initial_state", "task_id": task_id}
            if _task_scope_root(state) != canonical_root:
                return {"success": True, "eligible": False, "reason": "repository_scope_mismatch", "task_id": task_id}
            canonical_event = json.dumps(event.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            digest = hashlib.sha256(canonical_event.encode("utf-8")).hexdigest()
            return {"success": True, "eligible": True, "reason": "complete_creation_only_history", "task_id": task_id, "event_digest": digest}
        except (KeyError, TypeError, ValueError, RuntimeError, OSError, sqlite3.Error):
            return {"success": True, "eligible": False, "reason": "invalid_event_history", "task_id": task_id}

    def restore_task_projection(self, task_id: str, repo_root: str, event_digest: str) -> dict[str, Any]:
        """Restore one creation-only task through the task store's ordered write path."""
        preview = self.preview_task_projection_restore(task_id, repo_root)
        if preview.get("reason") == "projection_exists":
            return {"success": True, "restored": False, "reason": "projection_exists", "task_id": task_id}
        if preview.get("eligible") is not True:
            return {"success": False, "restored": False, "reason": preview.get("reason", "not_eligible"), "task_id": task_id}
        if not isinstance(event_digest, str) or event_digest != preview.get("event_digest"):
            return {"success": False, "restored": False, "reason": "preview_changed", "task_id": task_id}
        self._init_projection_table()
        event_page = self.state_store.event_page(f"task:{task_id}", after_seq=0, limit=2)
        event = AgentEvent.from_dict(event_page["events"][0])
        state = TaskState.from_dict(event.payload)
        context = json_dumps({
            "repository_id": state.context.repository_id,
            "clone_id": state.context.clone_id,
            "worktree_id": state.context.worktree_id,
            "branch": state.context.branch,
            "task_id": state.context.task_id,
            "session_id": state.context.session_id,
        })

        def _write(con: sqlite3.Connection) -> tuple[dict[str, Any], list[AgentEvent]]:
            with write_transaction(con, rollback_label="Agent task projection recovery"):
                if con.execute("SELECT 1 FROM agent_tasks_projection WHERE task_id = ?", (task_id,)).fetchone():
                    return {"success": True, "restored": False, "reason": "projection_exists", "task_id": task_id}, []
                rows = con.execute(
                    """SELECT stream_id, seq, event_id, kind, payload, idempotency_key,
                              correlation_id, actor, created_at
                       FROM agent_events WHERE stream_id = ? ORDER BY seq LIMIT 2""",
                    (f"task:{task_id}",),
                ).fetchall()
                if len(rows) != 1:
                    return {"success": False, "restored": False, "reason": "preview_changed", "task_id": task_id}, []
                current_event = AgentEvent.from_row(rows[0])
                current_digest = hashlib.sha256(json.dumps(
                    current_event.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")).hexdigest()
                if current_digest != event_digest or current_event.kind != "task.created" or current_event.seq != 1:
                    return {"success": False, "restored": False, "reason": "preview_changed", "task_id": task_id}, []
                con.execute(
                    """INSERT INTO agent_tasks_projection (
                        task_id, status, owner, lease_id, contract, context, checkpoint, receipts,
                        heartbeat_expires_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (state.task_id, state.status.value, state.owner, state.lease_id,
                     json_dumps(state.contract.to_dict()), context,
                     json_dumps(state.checkpoint.to_dict()), json_dumps(state.verification_receipts),
                     state.heartbeat_expires_at, state.created_at, state.updated_at),
                )
                self._refresh_task_search_index(con, task_id)
                return {"success": True, "restored": True, "reason": "restored", "task_id": task_id}, []

        try:
            return self._run_ordered_task_write(_write)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            return {"success": False, "restored": False, "reason": "storage_write_failed", "task_id": task_id}


    def _plan_sync_paths(self, task_id: str) -> tuple[Path, Path]:
        import hashlib

        digest = hashlib.sha256(task_id.encode("utf-8")).hexdigest()
        db_path = Path(self.state_store.db_path)
        return (db_path.parent / f".{db_path.name}.plan-sync-{int(digest[:8], 16) % 64}",
                db_path.parent / f".{db_path.name}.plan-sync-pending-{digest}.json")

    @staticmethod
    def _plan_commit_lock(lock_target: Path) -> Path:
        return lock_target.with_name(lock_target.name + "-commit")

    def _read_plan_sync_intent(self, pending: Path) -> dict[str, Any]:
        if pending.is_symlink() or getattr(pending, "is_junction", lambda: False)():
            raise ValueError("checkpoint recovery record is a link")
        if pending.stat().st_size > 65536:
            raise ValueError("checkpoint recovery record is too large")
        record = json.loads(pending.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError("checkpoint recovery record is invalid")
        return record

    def _committed_plan_intents(self, record: dict[str, Any]) -> list[dict[str, Any]]:
        entries = record.get("entries")
        if not isinstance(entries, list) or not entries or len(entries) > 64:
            raise ValueError("checkpoint recovery entries are invalid")
        committed: list[dict[str, Any]] = []
        seen = set()
        with closing(connect_sqlite(self.state_store.db_path)) as con:
            for index, entry in enumerate(entries):
                if (not isinstance(entry, dict) or not isinstance(entry.get("event_id"), str)
                        or not isinstance(entry.get("stream_id"), str)
                        or not isinstance(entry.get("previous_task_digest"), str)
                        or not isinstance(entry.get("next_task_digest"), str)
                        or not isinstance(entry.get("after"), dict)):
                    raise ValueError("checkpoint recovery entry is invalid")
                if (entry["event_id"] in seen or (index and
                        entry["previous_task_digest"] != entries[index - 1]["next_task_digest"])):
                    raise ValueError("checkpoint recovery chain is invalid")
                seen.add(entry["event_id"])
                found = con.execute(
                    "SELECT 1 FROM agent_events WHERE stream_id = ? AND event_id = ?",
                    (entry["stream_id"], entry["event_id"]),
                ).fetchone() is not None
                if found:
                    if len(committed) != index:
                        raise ValueError("checkpoint recovery events are out of order")
                    committed.append(entry)
                elif index != len(entries) - 1:
                    raise ValueError("checkpoint recovery has a missing event")
        return committed

    @staticmethod
    def _plan_sync_task_digest(state: TaskState) -> str:
        import hashlib

        data = state.to_dict()
        data.pop("stale", None)
        data.pop("stale_reason", None)
        return hashlib.sha256(json_dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    @staticmethod
    def _write_plan_sync_intent(path: Path, record: dict[str, Any]) -> None:
        payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(payload) > 65536:
            raise ValueError("checkpoint recovery record is too large")
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            if os.name != "nt":
                descriptor = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)

    def _sync_plan_intents(self, state: TaskState, lock_target: Path, pending: Path) -> str:
        from .file_locks import exclusive_file_update
        from .repo_plan.agent_bridge import TaskBindingManager, project_checkpoint_fields, sync_checkpoint_to_plan
        from .repo_plan.schema_validation import RepoPlanConflictError
        from .repo_plan.storage import RepoPlanStorage

        root = _task_scope_root(state)
        commit_lock = self._plan_commit_lock(lock_target)
        with exclusive_file_update(commit_lock):
            record = self._read_plan_sync_intent(pending)
            latest = self.get(state.task_id)
            binding = TaskBindingManager(root).get_binding(state.task_id)
            if (record.get("version") != 3 or latest is None or binding is None
                    or _task_scope_root(latest) != root or record.get("task_id") != state.task_id
                    or record.get("root") != root or record.get("plan_id") != binding.plan_id
                    or record.get("plan_task_id") != binding.plan_task_id):
                raise ValueError("checkpoint recovery record identity is invalid")
            entries = record["entries"]
            committed = self._committed_plan_intents(record)
            digest = self._plan_sync_task_digest(latest)
            if not committed:
                if digest != entries[0]["previous_task_digest"]:
                    raise RepoPlanConflictError("task changed since checkpoint intent; reconcile the conflict")
                pending.unlink()
                return "not_pending"
            if digest != committed[-1]["next_task_digest"]:
                raise RepoPlanConflictError("task changed since checkpoint intent; reconcile the conflict")
            storage = RepoPlanStorage(root)
            plan, revision = storage.read_plan_file(binding.plan_rel_path)
            task = plan.get("tasks", {}).get(binding.plan_task_id)
            if not isinstance(task, dict) or not isinstance(record.get("baseline"), dict):
                raise ValueError("bound plan task or checkpoint baseline is unavailable")
            fields = ("work_status", "work_phase", "next_action", "blocker")
            before = {name: task.get(name) for name in fields}
            if before != record["baseline"] and not any(before == item["after"] for item in committed):
                raise RepoPlanConflictError("plan changed since checkpoint intent; reconcile the conflict")
            projected = dict(task)
            project_checkpoint_fields(
                projected, latest.status.value, latest.checkpoint.phase, latest.checkpoint.next_action,
                latest.checkpoint.blockers[0] if latest.checkpoint.blockers else "",
            )
            after = {name: projected.get(name) for name in fields}
            committed[-1]["after"] = after
            record["entries"] = committed
            self._write_plan_sync_intent(pending, record)
            selected = [entry["event_id"] for entry in committed]

        for entry in committed:
            project_update = entry.get("project_update")
            if project_update is not None:
                self._apply_project_task_update(root, project_update)

        # Even an unchanged projection needs the plan CAS. A concurrent edit
        # may arrive while the canonical task update is being recovered.
        sync_checkpoint_to_plan(
            storage=storage, binding=binding, agent_status=latest.status.value,
            phase=latest.checkpoint.phase, next_action=latest.checkpoint.next_action,
            blocker=latest.checkpoint.blockers[0] if latest.checkpoint.blockers else "",
            owner=latest.owner or "agent", expected_plan_revision=revision,
        )
        with exclusive_file_update(commit_lock):
            record = self._read_plan_sync_intent(pending)
            entries = record.get("entries")
            if (record.get("version") != 3 or not isinstance(entries, list)
                    or [entry.get("event_id") for entry in entries[:len(selected)]] != selected):
                raise RepoPlanConflictError("checkpoint intents changed during projection")
            remaining = entries[len(selected):]
            if remaining:
                record["baseline"] = after
                record["entries"] = remaining
                self._write_plan_sync_intent(pending, record)
            else:
                pending.unlink()
        return "reconciled"

    def _sync_unbound_project_intents(self, state: TaskState, root: str,
                                      lock_target: Path, pending: Path) -> str:
        from .file_locks import exclusive_file_update
        from .repo_plan.agent_bridge import TaskBindingManager
        from .repo_plan.schema_validation import RepoPlanConflictError

        commit_lock = self._plan_commit_lock(lock_target)
        with exclusive_file_update(commit_lock):
            record = self._read_plan_sync_intent(pending)
            latest = self.get(state.task_id)
            if (record.get("version") != 4 or latest is None
                    or _task_scope_root(latest) != root or record.get("root") != root
                    or record.get("task_id") != state.task_id
                    or TaskBindingManager(root).get_binding(state.task_id) is not None):
                raise ValueError("unbound project recovery record identity is invalid")
            entries = record.get("entries")
            committed = self._committed_plan_intents(record)
            digest = self._plan_sync_task_digest(latest)
            if not committed:
                if not entries or digest != entries[0]["previous_task_digest"]:
                    raise RepoPlanConflictError("task changed since project intent; reconcile the conflict")
                pending.unlink()
                return "not_pending"
            if digest != committed[-1]["next_task_digest"]:
                raise RepoPlanConflictError("task changed since project intent; reconcile the conflict")
            record["entries"] = committed
            self._write_plan_sync_intent(pending, record)
            selected = [entry["event_id"] for entry in committed]

        for entry in committed:
            project_update = entry.get("project_update")
            if project_update is not None:
                self._apply_project_task_update(root, project_update)

        with exclusive_file_update(commit_lock):
            record = self._read_plan_sync_intent(pending)
            entries = record.get("entries")
            if (record.get("version") != 4 or not isinstance(entries, list)
                    or [entry.get("event_id") for entry in entries] != selected):
                raise RepoPlanConflictError("project task intents changed during publication")
            pending.unlink()
        return "reconciled"

    def _sync_project_plan_checkpoint(self, state: TaskState, *, only_if_pending: bool = False,
                                      _lock_held: bool = False) -> str:
        """Serialize projection writes and project the latest persisted checkpoint."""
        from .file_locks import exclusive_file_update

        root = _task_scope_root(state)
        if not root:
            return "not_bound"
        lock_target, pending = self._plan_sync_paths(state.task_id)
        with nullcontext() if _lock_held else exclusive_file_update(lock_target):
            if pending.is_symlink() or getattr(pending, "is_junction", lambda: False)():
                raise ValueError("checkpoint recovery record is a link")
            if only_if_pending and not pending.exists():
                return "not_pending"
            if pending.exists():
                version = self._read_plan_sync_intent(pending).get("version")
                if version == 3:
                    return self._sync_plan_intents(state, lock_target, pending)
                if version == 4:
                    return self._sync_unbound_project_intents(state, root, lock_target, pending)
            latest = self.get(state.task_id)
            if latest is None or _task_scope_root(latest) != root:
                raise RuntimeError("persisted task or repository scope changed during plan sync")
            from local_ai_hub.repo_plan.agent_bridge import TaskBindingManager, sync_checkpoint_to_plan
            from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError
            from local_ai_hub.repo_plan.storage import RepoPlanStorage
            binding = TaskBindingManager(root).get_binding(latest.task_id)
            if binding is None and pending.exists():
                raise ValueError("checkpoint recovery record has no matching plan binding")
            if binding:
                storage = RepoPlanStorage(root)
                before = None
                try:
                    plan, revision = storage.read_plan_file(binding.plan_rel_path)
                    task = plan.get("tasks", {}).get(binding.plan_task_id)
                    if not isinstance(task, dict):
                        raise ValueError("bound plan task is unavailable")
                    fields = ("work_status", "work_phase", "next_action", "blocker")
                    before = {field: task.get(field) for field in fields}
                    if pending.exists():
                        if pending.stat().st_size > 65536:
                            raise ValueError("checkpoint recovery record is too large")
                        record = json.loads(pending.read_text(encoding="utf-8"))
                        if (not isinstance(record, dict) or record.get("task_id") != latest.task_id
                                or record.get("root") != root or record.get("plan_id") != binding.plan_id
                                or record.get("plan_task_id") != binding.plan_task_id):
                            raise ValueError("checkpoint recovery record identity is invalid")
                        if record.get("version") == 2:
                            with closing(connect_sqlite(self.state_store.db_path)) as con:
                                committed = con.execute(
                                    "SELECT 1 FROM agent_events WHERE stream_id = ? AND event_id = ?",
                                    (record.get("stream_id"), record.get("event_id")),
                                ).fetchone() is not None
                            digest = self._plan_sync_task_digest(latest)
                            if not committed:
                                if digest != record.get("previous_task_digest"):
                                    raise RepoPlanConflictError("task changed since checkpoint intent; reconcile the conflict")
                                pending.unlink()
                                return "not_pending"
                            if digest != record.get("next_task_digest"):
                                raise RepoPlanConflictError("task changed since checkpoint intent; reconcile the conflict")
                            if record.get("after") == before:
                                pending.unlink()
                                return "reconciled"
                        if record.get("before") != before:
                            raise RepoPlanConflictError("plan changed since failed checkpoint sync; reconcile the conflict")
                    sync_checkpoint_to_plan(
                        storage=storage, binding=binding, agent_status=latest.status.value,
                        phase=latest.checkpoint.phase, next_action=latest.checkpoint.next_action,
                        blocker=latest.checkpoint.blockers[0] if latest.checkpoint.blockers else "",
                        owner=latest.owner or "agent", expected_plan_revision=revision,
                    )
                except Exception:
                    if not pending.exists():
                        record = {"task_id": latest.task_id, "root": root, "plan_id": binding.plan_id,
                                  "plan_task_id": binding.plan_task_id, "before": before}
                        self._write_plan_sync_intent(pending, record)
                    raise
                if pending.exists():
                    pending.unlink()
                return "reconciled"
            return "not_bound"

    def _notify_projection_warmup(self, state: TaskState) -> None:
        target = getattr(self, "_projection_warmup", None)
        if target is not None:
            scope = state.checkpoint.state_data.get("_agent_task_scope")
            if isinstance(scope, Mapping) and scope.get("repo_root") == target[0]:
                target[1].set()

    def _commit_create(
        self, state: TaskState, event: AgentEvent, *, canonical_project_root: str = "",
    ) -> TaskState:
        """Atomically create initial projection, sequence cursor, and task event."""
        if not self.state_store.enabled:
            return state
        self._init_projection_table()
        context = json_dumps({
            "repository_id": state.context.repository_id,
            "clone_id": state.context.clone_id,
            "worktree_id": state.context.worktree_id,
            "branch": state.context.branch,
            "task_id": state.context.task_id,
            "session_id": state.context.session_id,
        })
        published: list[AgentEvent] = []

        def _do_commit(con: sqlite3.Connection) -> tuple[TaskState, list[AgentEvent]]:
            published.clear()
            with write_transaction(
                con, max_duration_seconds=_AGENT_TASK_WRITE_TIMEOUT_SECONDS,
                rollback_label="Agent task create"
            ):
                existing = con.execute(
                    """
                    SELECT stream_id, seq, event_id, kind, payload, idempotency_key,
                           correlation_id, actor, created_at
                    FROM agent_events WHERE stream_id = ? AND idempotency_key = ?
                    """,
                    (event.stream_id, event.idempotency_key),
                ).fetchone()
                if existing:
                    existing_event = AgentEvent.from_row(existing)
                    if (existing_event.kind != event.kind
                            or not _same_task_create_request(
                                dict(existing_event.payload), dict(event.payload)
                            )):
                        if canonical_project_root:
                            current = con.execute(
                                "SELECT * FROM agent_tasks_projection WHERE task_id = ?",
                                (state.task_id,),
                            ).fetchone()
                            owner = con.execute(
                                "SELECT 1 FROM agent_project_projection_records "
                                "WHERE repo_root = ? AND record_kind = 'task' AND record_id = ?",
                                (canonical_project_root, state.task_id),
                            ).fetchone()
                            if (current and owner
                                    and self._row_to_state(current).contract.to_dict() == state.contract.to_dict()):
                                return self._row_to_state(current), []
                        raise TaskIdempotencyConflictError(
                            "task create idempotency key conflicts with a different event"
                        )
                    current = con.execute(
                        "SELECT * FROM agent_tasks_projection WHERE task_id = ?",
                        (state.task_id,),
                    ).fetchone()
                    if current:
                        if canonical_project_root:
                            con.execute(
                                "INSERT OR IGNORE INTO agent_project_projection_records "
                                "(repo_root, record_kind, record_id) VALUES (?, 'task', ?)",
                                (canonical_project_root, state.task_id),
                            )
                        return self._row_to_state(current), []
                    if str(existing_event.payload.get("task_id", "")) != state.task_id:
                        raise TaskIdempotencyConflictError(
                            "task create event conflicts with requested task identity"
                        )

                con.execute(
                    """
                    INSERT INTO agent_tasks_projection (
                        task_id, status, owner, lease_id, contract, context, checkpoint, receipts,
                        heartbeat_expires_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        state.task_id,
                        state.status.value,
                        state.owner,
                        state.lease_id,
                        json_dumps(state.contract.to_dict()),
                        context,
                        json_dumps(state.checkpoint.to_dict()),
                        json_dumps(state.verification_receipts),
                        state.heartbeat_expires_at,
                        state.created_at,
                        state.updated_at,
                    ),
                )
                if canonical_project_root:
                    con.execute(
                        "INSERT OR IGNORE INTO agent_project_projection_records "
                        "(repo_root, record_kind, record_id) VALUES (?, 'task', ?)",
                        (canonical_project_root, state.task_id),
                    )
                self._refresh_task_search_index(con, state.task_id)
                if not existing:
                    appended = self.state_store.append_in_transaction(
                        con, event, strict_idempotency=True
                    )
                    if appended.error or appended.event is None:
                        raise RuntimeError(appended.error or "task creation append returned no persisted event")
                    if appended.duplicate:
                        raise RuntimeError("task projection/event idempotency mismatch")
                    if appended.event:
                        published.append(appended.event)
                return state, published
        res = self._run_ordered_task_write(
            _do_commit, timeout_seconds=_AGENT_TASK_WRITE_TIMEOUT_SECONDS
        )
        try:
            self._sync_project_plan_checkpoint(res)
        except Exception as exc:
            raise TaskPlanCheckpointSyncError(res.task_id) from exc
        self._notify_projection_warmup(res)
        return res

    def _commit_update(
        self,
        current: TaskState,
        updated: TaskState,
        event: AgentEvent,
        *,
        allow_server_memory_refresh: bool = False,
        allow_server_work_update: bool = False,
        expected_revision: float | None = None,
        allow_server_execution_update: bool = False,
        allow_server_mutation_freshness: bool = False,
        allow_server_scope_snapshot_update: bool = False,
        _rollback_snapshot: TaskScopeSnapshot | None = None,
        _plan_commit_lock_held: bool = False,
        _expected_verification_receipts: tuple[tuple[Any, ...], ...] | None = None,
    ) -> TaskState:
        """CAS-update projection and append its event/cursor in one transaction."""
        if updated.updated_at <= current.updated_at:
            # updated_at is also the external checkpoint revision; wall-clock ties must not reuse it.
            updated = replace(updated, updated_at=math.nextafter(current.updated_at, math.inf))
        checkpoint = _preserve_checkpoint_memory_state(
            current.checkpoint.state_data,
            updated.checkpoint,
            allow_server_memory_refresh=allow_server_memory_refresh,
            allow_server_work_update=allow_server_work_update,
            allow_server_execution_update=allow_server_execution_update,
            allow_server_mutation_freshness=allow_server_mutation_freshness,
            allow_server_scope_snapshot_update=allow_server_scope_snapshot_update,
            allow_server_contract_update=event.kind == "task.contract_revised",
        )
        if checkpoint != updated.checkpoint:
            updated = replace(updated, checkpoint=checkpoint)
        work_snapshot = None
        root = _task_scope_root(current)
        if _rollback_snapshot is not None:
            if event.kind != "task.rolled_back" or not _plan_commit_lock_held or not root:
                raise ValueError("rollback snapshot requires the guarded task rollback lifecycle")
            work_snapshot = _rollback_snapshot
        elif (event.kind == "task.contract_revised" and root
              and "verified_execution" not in current.contract.slo_profile
              and "verified_execution" in updated.contract.slo_profile):
            # First verified revision needs a snapshot just like verified creation.
            # Never refresh an existing verified task through contract edits.
            work_snapshot = TaskScopeSnapshot.capture(root, require_current_snapshot=True)
        elif allow_server_work_update and "_pending_fenced_work" in current.checkpoint.state_data and root:
            # Only the fenced work lifecycle may advance the source snapshot
            # after its own writes. Ordinary stale task mutations stay rejected.
            work_snapshot = TaskScopeSnapshot.capture(root, require_current_snapshot="verified_execution" in current.contract.slo_profile)
        if work_snapshot is not None:
            scope = current.checkpoint.state_data.get("_agent_task_scope", {})
            if (scope.get("project_id") != work_snapshot.project_id
                    or scope.get("worktree_id") != work_snapshot.worktree_id
                    or scope.get("repo_root") != work_snapshot.root or not work_snapshot.is_current()):
                raise ConcurrentTaskUpdateError("fenced work repository identity changed")
            updated_data = dict(updated.checkpoint.state_data)
            updated_data["_agent_task_scope"] = {**scope, "snapshot_id": work_snapshot.snapshot_id}
            updated = replace(updated, checkpoint=replace(updated.checkpoint, state_data=updated_data))
            if _rollback_snapshot is not None:
                event = replace(event, payload={
                    **event.payload, "restored_checkpoint": updated.checkpoint.to_dict(),
                })
        if not self._db_path_available():
            raise RuntimeError("agent task storage is unavailable")
        expected_context = json_dumps({
            "repository_id": current.context.repository_id,
            "clone_id": current.context.clone_id,
            "worktree_id": current.context.worktree_id,
            "branch": current.context.branch,
            "task_id": current.context.task_id,
            "session_id": current.context.session_id,
        })
        context = json_dumps({
            "repository_id": updated.context.repository_id,
            "clone_id": updated.context.clone_id,
            "worktree_id": updated.context.worktree_id,
            "branch": updated.context.branch,
            "task_id": updated.context.task_id,
            "session_id": updated.context.session_id,
        })
        values = (
            updated.status.value,
            updated.owner,
            updated.lease_id,
            json_dumps(updated.contract.to_dict()),
            context,
            json_dumps(updated.checkpoint.to_dict()),
            json_dumps(updated.verification_receipts),
            updated.heartbeat_expires_at,
            updated.updated_at,
        )
        expected_values = (
            current.task_id,
            current.status.value,
            current.owner,
            current.lease_id,
            json_dumps(current.contract.to_dict()),
            expected_context,
            json_dumps(current.checkpoint.to_dict()),
            json_dumps(current.verification_receipts),
            current.heartbeat_expires_at,
            current.updated_at,
        )
        published: list[AgentEvent] = []

        def _do_task_db_commit(con: sqlite3.Connection) -> tuple[TaskState, list[AgentEvent]]:
            published.clear()
            with write_transaction(
                con, max_duration_seconds=_AGENT_TASK_WRITE_TIMEOUT_SECONDS,
                rollback_label="Agent task update"
            ):
                if _expected_verification_receipts is not None:
                    actual_verification_receipts = tuple(
                        tuple(row)
                        for row in con.execute(
                            """SELECT receipt_id, task_id, criterion, change_intent_id, evidence_id,
                                      command_id, repository_revision, observed_at, expires_at, passed, details
                               FROM agent_verification_receipts
                               WHERE task_id = ? ORDER BY receipt_id""",
                            (current.task_id,),
                        ).fetchall()
                    )
                    if actual_verification_receipts != _expected_verification_receipts:
                        raise ConcurrentTaskUpdateError(
                            f"Task {current.task_id} verification receipts changed during transition; reload and retry"
                        )
                if event.idempotency_key:
                    existing = con.execute(
                        "SELECT stream_id, seq, event_id, kind, payload, idempotency_key, "
                        "correlation_id, actor, created_at FROM agent_events "
                        "WHERE stream_id = ? AND idempotency_key = ?",
                        (event.stream_id, event.idempotency_key),
                    ).fetchone()
                    if existing:
                        existing_event = AgentEvent.from_row(existing)
                        if existing_event.actor != event.actor:
                            raise ValueError("idempotency key was already used")
                        if (
                            existing_event.kind != event.kind
                            or dict(existing_event.payload) != dict(event.payload)
                            or existing_event.correlation_id != event.correlation_id
                        ):
                            raise ValueError(
                                "idempotency key was already used for a different event payload"
                            )
                        current_row = con.execute(
                            "SELECT * FROM agent_tasks_projection WHERE task_id = ?",
                            (current.task_id,),
                        ).fetchone()
                        if not current_row:
                            raise RuntimeError("task event exists without its durable projection")
                        replayed = self._row_to_state(current_row)
                        return replayed, []

                if expected_revision is not None and current.updated_at != expected_revision:
                    raise ConcurrentTaskUpdateError(
                        f"Task {current.task_id} checkpoint revision changed; reload and retry"
                    )

                con.execute(
                    """
                    UPDATE agent_tasks_projection SET
                        status = ?, owner = ?, lease_id = ?, contract = ?, context = ?, checkpoint = ?,
                        receipts = ?, heartbeat_expires_at = ?, updated_at = ?
                    WHERE task_id = ? AND status = ? AND owner = ? AND lease_id = ? AND contract = ?
                      AND context = ? AND checkpoint = ? AND receipts = ? AND heartbeat_expires_at = ?
                      AND updated_at = ?
                    """,
                    (*values, *expected_values),
                )
                if con.execute("SELECT changes()").fetchone()[0] != 1:
                    current_row = con.execute(
                        "SELECT task_id, status, owner, lease_id, contract, context, checkpoint, receipts, "
                        "heartbeat_expires_at, updated_at FROM agent_tasks_projection WHERE task_id = ?",
                        (current.task_id,),
                    ).fetchone()
                    columns = (
                        "task_id", "status", "owner", "lease_id", "contract", "context",
                        "checkpoint", "receipts", "heartbeat_expires_at", "updated_at",
                    )
                    changed_fields = [
                        name for name, actual, expected in zip(columns, current_row or (), expected_values)
                        if actual != expected
                    ]
                    raise ConcurrentTaskUpdateError(
                        f"Task {current.task_id} changed during transition; fields changed: "
                        f"{', '.join(changed_fields) or 'projection unavailable'}; reload and retry"
                    )
                if (
                    updated.owner != current.owner
                    or updated.contract != current.contract
                    or updated.context != current.context
                    or updated.checkpoint != current.checkpoint
                ):
                    self._refresh_task_search_index(con, updated.task_id)
                appended = self.state_store.append_in_transaction(
                    con, event, strict_idempotency=True
                )
                if appended.error or appended.event is None:
                    raise RuntimeError(appended.error or "task transition append returned no persisted event")
                if appended.duplicate:
                    raise RuntimeError("task projection/event idempotency mismatch")
                if appended.event:
                    published.append(appended.event)
                return updated, published

        def _do_commit(con: sqlite3.Connection) -> tuple[TaskState, list[AgentEvent]]:
            requires_completion_lease = (
                current.status is not TaskStatus.COMPLETED
                and updated.status is TaskStatus.COMPLETED
                and isinstance(updated.contract.slo_profile, Mapping)
                and "verified_execution" in updated.contract.slo_profile
            )
            if not requires_completion_lease:
                return _do_task_db_commit(con)

            verification_store = getattr(self, "verification_store", None)
            artifact_store = getattr(verification_store, "artifact_store", None)
            lease_factory = getattr(artifact_store, "completion_evidence_lease", None)
            if not callable(lease_factory):
                raise RuntimeError("verified execution completion artifact lease is unavailable")
            verify_completion = getattr(type(self), "_verify_completion", None)
            if not callable(verify_completion):
                raise RuntimeError("verified execution completion evaluator is unavailable")
            state_data = updated.checkpoint.state_data
            with lease_factory():
                verify_completion(
                    self,
                    updated,
                    current_revision=str(state_data.get("repository_revision", "")),
                    _operator_waiver=event.payload.get("operator_waiver"),
                )
                return _do_task_db_commit(con)
        root = _task_scope_root(current)
        if not root:
            return self._run_ordered_task_write(
                _do_commit, timeout_seconds=_AGENT_TASK_WRITE_TIMEOUT_SECONDS
            )

        from .repo_plan.agent_bridge import TaskBindingManager, project_checkpoint_fields
        from .repo_plan.storage import RepoPlanStorage

        lock_target, pending = self._plan_sync_paths(current.task_id)
        if pending.exists() and not _plan_commit_lock_held:
            self._sync_project_plan_checkpoint(current, only_if_pending=True)
        with nullcontext() if _plan_commit_lock_held else _task_commit_file_update(self._plan_commit_lock(lock_target)):
            if not _plan_commit_lock_held:
                from .agent_task_rollback import assert_no_pending_rollback

                assert_no_pending_rollback(current.task_id, root)
            if pending.is_symlink() or getattr(pending, "is_junction", lambda: False)():
                raise ValueError("checkpoint recovery record is a link")
            latest = self.get(current.task_id)
            if latest is None or self._plan_sync_task_digest(latest) != self._plan_sync_task_digest(current):
                raise ConcurrentTaskUpdateError(f"Task {current.task_id} changed during transition; reload and retry")
            replayed_event = (
                self.state_store.event_by_idempotency_key(event.stream_id, event.idempotency_key)
                if event.idempotency_key else None
            )
            binding = TaskBindingManager(root).get_binding(current.task_id)
            if pending.exists():
                pending_record = self._read_plan_sync_intent(pending)
                committed_pending = self._committed_plan_intents(pending_record)
                if any(entry.get("project_update") is not None for entry in committed_pending):
                    raise ConcurrentTaskUpdateError(
                        "canonical task update recovery is pending; retry transition"
                    )
            project_update = None
            if replayed_event is None:
                if expected_revision is not None and current.updated_at != expected_revision:
                    raise ConcurrentTaskUpdateError(
                        f"Task {current.task_id} checkpoint revision changed; reload and retry"
                    )
                slo_profile = getattr(current.contract, "slo_profile", None)
                if (
                    current.status is not TaskStatus.COMPLETED
                    and updated.status is TaskStatus.COMPLETED
                    and isinstance(slo_profile, Mapping)
                    and "verified_execution" in slo_profile
                ):
                    if _expected_verification_receipts is not None:
                        with closing(connect_sqlite(
                            self.state_store.db_path,
                            isolation_level=None,
                            timeout_seconds=5.0,
                        )) as receipt_con:
                            actual_verification_receipts = tuple(
                                tuple(row)
                                for row in receipt_con.execute(
                                    """SELECT receipt_id, task_id, criterion, change_intent_id, evidence_id,
                                              command_id, repository_revision, observed_at, expires_at, passed, details
                                       FROM agent_verification_receipts
                                       WHERE task_id = ? ORDER BY receipt_id""",
                                    (current.task_id,),
                                ).fetchall()
                            )
                        if actual_verification_receipts != _expected_verification_receipts:
                            raise ConcurrentTaskUpdateError(
                                f"Task {current.task_id} verification receipts changed during transition; reload and retry"
                            )
                    # Completion evidence is stored outside this task database.
                    # Re-evaluate it at the project publication boundary so a
                    # proof purged after the lifecycle check cannot publish a
                    # completed project record or leave a pending plan intent.
                    verify_completion = getattr(type(self), "_verify_completion", None)
                    if not callable(verify_completion):
                        raise RuntimeError("verified execution completion evaluator is unavailable")
                    state_data = updated.checkpoint.state_data
                    verify_completion(
                        self,
                        updated,
                        current_revision=str(state_data.get("repository_revision", "")),
                        _operator_waiver=event.payload.get("operator_waiver"),
                    )
                project_update = self._publish_project_task_update(
                    current, updated, event, root, work_snapshot=work_snapshot, prepare_only=True,
                )
            intent_written = False
            if binding is None and pending.exists():
                raise ConcurrentTaskUpdateError("project task recovery is pending; retry transition")
            if binding is not None:
                storage = RepoPlanStorage(root)
                plan, _revision = storage.read_plan_file(binding.plan_rel_path)
                task = plan.get("tasks", {}).get(binding.plan_task_id)
                if not isinstance(task, dict):
                    raise ValueError("bound plan task is unavailable")
                fields = ("work_status", "work_phase", "next_action", "blocker")
                before = {name: task.get(name) for name in fields}
                projected = dict(task)
                project_checkpoint_fields(
                    projected, updated.status.value, updated.checkpoint.phase,
                    updated.checkpoint.next_action,
                    updated.checkpoint.blockers[0] if updated.checkpoint.blockers else "",
                )
                if pending.exists():
                    record = self._read_plan_sync_intent(pending)
                    if (record.get("version") != 3 or record.get("task_id") != current.task_id
                            or record.get("root") != root or record.get("plan_id") != binding.plan_id
                            or record.get("plan_task_id") != binding.plan_task_id):
                        raise ValueError("checkpoint recovery requires reconciliation before another update")
                    committed = self._committed_plan_intents(record)
                    entries = record["entries"]
                    expected = committed[-1]["next_task_digest"] if committed else entries[0]["previous_task_digest"]
                    if expected != self._plan_sync_task_digest(current):
                        raise ConcurrentTaskUpdateError("checkpoint recovery task state changed")
                    record["entries"] = committed
                else:
                    record = {"version": 3, "task_id": current.task_id, "root": root,
                              "plan_id": binding.plan_id, "plan_task_id": binding.plan_task_id,
                              "baseline": before, "entries": []}
                record["entries"].append({
                    "stream_id": event.stream_id, "event_id": event.event_id,
                    "previous_task_digest": self._plan_sync_task_digest(current),
                    "next_task_digest": self._plan_sync_task_digest(updated),
                    "after": {name: projected.get(name) for name in fields},
                    **({"project_update": project_update} if project_update is not None else {}),
                })
                if len(record["entries"]) > 64:
                    raise ValueError("too many pending checkpoint updates")
                self._write_plan_sync_intent(pending, record)
                intent_written = True
            elif project_update is not None:
                record = {"version": 4, "task_id": current.task_id, "root": root, "entries": []}
                record["entries"].append({
                    "stream_id": event.stream_id, "event_id": event.event_id,
                    "previous_task_digest": self._plan_sync_task_digest(current),
                    "next_task_digest": self._plan_sync_task_digest(updated),
                    "after": {}, "project_update": project_update,
                })
                self._write_plan_sync_intent(pending, record)
                intent_written = True
            try:
                res = self._run_ordered_task_write(
                    _do_commit, timeout_seconds=_AGENT_TASK_WRITE_TIMEOUT_SECONDS
                )
            except Exception:
                if intent_written and pending.exists():
                    record = self._read_plan_sync_intent(pending)
                    committed = self._committed_plan_intents(record)
                    if committed:
                        record["entries"] = committed
                        self._write_plan_sync_intent(pending, record)
                    else:
                        pending.unlink()
                raise
        if _plan_commit_lock_held:
            return res
        try:
            self._sync_project_plan_checkpoint(res)
        except Exception as exc:
            raise TaskPlanCheckpointSyncError(res.task_id) from exc
        self._notify_projection_warmup(res)
        return res

    def _publish_project_task_update(
        self, current: TaskState, updated: TaskState, event: AgentEvent, root: str,
        *, work_snapshot: TaskScopeSnapshot | None = None, prepare_only: bool = False,
    ) -> dict[str, Any] | None:
        """Prepare a bound project update or CAS-publish an unbound update."""
        from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError
        from .repo_project_tasks import (
            build_historical_verification, build_project_task_record, validate_project_task_payload,
        )
        from .agent_task_core import _shared_project_task_store

        store = _shared_project_task_store(root)
        manifest, _ = store.manifest()
        scope = updated.checkpoint.state_data.get(
            "_agent_task_scope", current.checkpoint.state_data.get("_agent_task_scope", {})
        )
        if scope.get("project_id") != manifest["project_id"]:
            raise ValueError("Task project identity no longer matches its repository manifest")
        from .project_identity import repository_snapshot_id, worktree_scope_id

        project_id = manifest["project_id"]
        worktree_id = worktree_scope_id(root)
        needs_snapshot = "verified_execution" in current.contract.slo_profile or work_snapshot is not None
        try:
            source_snapshot_id = repository_snapshot_id(root) if needs_snapshot else None
        except (OSError, RepoPlanValidationError) as exc:
            raise TaskRepositorySnapshotUnavailableError(
                "repository snapshot unavailable; task update was not started"
            ) from exc
        if work_snapshot is not None:
            if not work_snapshot.is_current():
                raise ConcurrentTaskUpdateError("fenced work source changed during task update")
        elif ("verified_execution" in current.contract.slo_profile
              and scope.get("snapshot_id") != source_snapshot_id):
            raise ConcurrentTaskUpdateError("repository snapshot changed; reload task before updating")

        try:
            existing = store.get("task", current.task_id, verify_sources=False)
        except FileNotFoundError as exc:
            raise RepoPlanConflictError(
                "Canonical project task is missing; complete the one-time project migration before updating it"
            ) from exc
        existing_record = existing["record"]
        if existing_record.get("project_id") != manifest["project_id"]:
            raise RepoPlanConflictError("Canonical task belongs to a different project")

        def durable_projection(state: TaskState) -> dict[str, Any]:
            task_data: dict[str, Any] = {
                "task_id": state.task_id,
                "status": state.status.value,
                "contract": state.contract.to_dict(),
                "checkpoint": state.checkpoint.to_dict(),
            }
            if (
                state.status is TaskStatus.COMPLETED
                and "verified_execution" in state.contract.slo_profile
                and "completion_waiver" not in state.checkpoint.state_data
            ):
                export = self.verification_store.export_receipts(state.task_id, format="json")
                if export.get("success") is not True:
                    raise RuntimeError("Completed task verification receipts are unavailable for canonical publication")
                task_data["verification_receipts"] = dict(state.verification_receipts)
                if source_snapshot_id is None:
                    raise RuntimeError("Verified task requires a source snapshot")
                task_data["historical_verification"] = build_historical_verification(
                    task_data, export.get("receipts", []), source_snapshot_id=source_snapshot_id,
                )
            candidate = build_project_task_record(store, task_data)
            payload = candidate.get("payload")
            if not isinstance(payload, dict):
                raise RuntimeError("Canonical task payload is invalid")
            return payload

        current_payload = durable_projection(current)
        updated_payload = durable_projection(updated)
        actual_payload = existing_record.get("payload", {})
        durable_fields = ("task_id", "status", "contract", "checkpoint", "historical_verification")

        def has_payload(payload: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
            return all(
                (key in payload) == (key in expected)
                and (key not in expected or payload[key] == expected[key])
                for key in durable_fields
            )

        if has_payload(actual_payload, updated_payload):
            if prepare_only and not has_payload(actual_payload, current_payload):
                raise ConcurrentTaskUpdateError(
                    f"Canonical task {current.task_id} is ahead of its committed task event"
                )
            return None
        if not has_payload(actual_payload, current_payload):
            raise ConcurrentTaskUpdateError(
                f"Canonical task {current.task_id} changed in Git; reload before retrying"
            )

        candidate_record = dict(existing_record)
        candidate_payload = dict(actual_payload)
        for key in durable_fields:
            if key in updated_payload:
                candidate_payload[key] = updated_payload[key]
            else:
                candidate_payload.pop(key, None)
        candidate_record["payload"] = candidate_payload
        validate_project_task_payload(candidate_record)
        idempotency_key = (f"rollback-{event.event_id}" if event.kind == "task.rolled_back"
                           else event.idempotency_key)
        if prepare_only:
            # Check authority before committing the local projection. Publication
            # repeats the fence because checkout identity can change afterward.
            store.save(
                candidate_record, expected_revision=existing["revision"],
                owner=event.actor or "agent-task-update", idempotency_key=idempotency_key,
                authorize_write=lambda: _project_task_write_scope_current(
                    root, project_id, worktree_id, source_snapshot_id
                ) and (work_snapshot is None or work_snapshot.is_current()), validate_only=True,
            )
            return {
                "version": 1,
                "task_id": current.task_id,
                "source_snapshot_id": source_snapshot_id,
                "project_id": project_id,
                "worktree_id": worktree_id,
                "expected_before_revision": existing["revision"],
                "before_payload": {key: actual_payload[key] for key in durable_fields if key in actual_payload},
                "after_payload": {key: updated_payload[key] for key in durable_fields if key in updated_payload},
                "owner": event.actor or "agent-task-update",
                "idempotency_key": idempotency_key,
            }
        self._apply_project_task_update(root, {
            "version": 1,
            "task_id": current.task_id,
            "source_snapshot_id": source_snapshot_id,
            "project_id": project_id,
            "worktree_id": worktree_id,
            "expected_before_revision": existing["revision"],
            "before_payload": {key: actual_payload[key] for key in durable_fields if key in actual_payload},
            "after_payload": {key: updated_payload[key] for key in durable_fields if key in updated_payload},
            "owner": event.actor or "agent-task-update",
            "idempotency_key": idempotency_key,
        }, work_snapshot=work_snapshot)
        return None

    def _apply_project_task_update(
        self, root: str, prepared: dict[str, Any], *,
        work_snapshot: TaskScopeSnapshot | None = None,
    ) -> None:
        from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError
        from .repo_project_tasks import validate_project_task_payload
        from .agent_task_core import _shared_project_task_store

        task_id = prepared.get("task_id")
        before_payload = prepared.get("before_payload")
        after_payload = prepared.get("after_payload")
        expected_revision = prepared.get("expected_before_revision")
        durable_fields = ("task_id", "status", "contract", "checkpoint", "historical_verification")
        if (prepared.get("version") != 1 or not isinstance(task_id, str)
                or not isinstance(before_payload, dict) or not isinstance(after_payload, dict)
                or not isinstance(expected_revision, (str, int, float))
                or isinstance(expected_revision, bool)
                or any(key not in before_payload or key not in after_payload
                       for key in ("task_id", "status", "contract", "checkpoint"))
                or any(key not in durable_fields for key in (*before_payload, *after_payload))):
            raise ValueError("canonical task recovery intent is invalid")
        from .project_identity import repository_snapshot_id

        source_snapshot_id = prepared.get("source_snapshot_id")
        if not _project_task_write_scope_current(
            root, prepared.get("project_id", ""), prepared.get("worktree_id", ""), None
        ):
            raise ConcurrentTaskUpdateError(
                "repository identity changed; canonical task update remains pending"
            )
        store = _shared_project_task_store(root)
        existing = store.get("task", task_id, verify_sources=False)
        existing_record = existing["record"]
        actual_payload = existing_record.get("payload", {})

        def has_payload(payload: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
            return all(
                (key in payload) == (key in expected)
                and (key not in expected or payload[key] == expected[key])
                for key in durable_fields
            )

        if has_payload(actual_payload, after_payload):
            # Recovery may replay after publication but before intent removal.
            # An unrelated source change must not prevent acknowledging a
            # write that already happened in this same project and worktree.
            return None
        if source_snapshot_id is not None:
            try:
                scope_current = repository_snapshot_id(root) == source_snapshot_id
            except (OSError, RepoPlanValidationError) as exc:
                raise TaskRepositorySnapshotUnavailableError(
                    "repository snapshot unavailable; canonical task update remains pending"
                ) from exc
            if not scope_current:
                raise ConcurrentTaskUpdateError(
                    "repository scope changed; canonical task update remains pending"
                )
        if work_snapshot is not None and not work_snapshot.is_current():
            raise ConcurrentTaskUpdateError(
                "repository scope changed; canonical task update remains pending"
            )
        if existing["revision"] != expected_revision or not has_payload(actual_payload, before_payload):
            raise ConcurrentTaskUpdateError(
                f"Canonical task {task_id} changed in Git; reconcile pending task update"
            )
        candidate_record = dict(existing_record)
        candidate_payload = dict(actual_payload)
        for key in durable_fields:
            if key in after_payload:
                candidate_payload[key] = after_payload[key]
            else:
                candidate_payload.pop(key, None)
        candidate_record["payload"] = candidate_payload
        validate_project_task_payload(candidate_record)
        try:
            saved = store.save(
                candidate_record,
                expected_revision=expected_revision,
                owner=prepared.get("owner") or "agent-task-update",
                idempotency_key=prepared.get("idempotency_key"),
                authorize_write=lambda: (
                    _project_task_write_scope_current(
                        root, prepared.get("project_id", ""), prepared.get("worktree_id", ""), None
                    ) if source_snapshot_id is None else repository_snapshot_id(root) == source_snapshot_id
                ) and (work_snapshot is None or work_snapshot.is_current()),
            )
        except RepoPlanConflictError as exc:
            expected_target = f".local-ai-hub/agent-os/tasks/{task_id}.json"
            if str(exc).startswith(f"Content revision conflict on {expected_target}:"):
                raise ConcurrentTaskUpdateError(
                    f"Canonical task {task_id} changed in Git; reload before retrying"
                ) from exc
            raise
        if saved.get("success") is True:
            return

        # A same-checkout agent may have published the identical safe state
        # after our read. Only that exact result counts as an idempotent retry.
        try:
            latest_record = store.get("task", task_id, verify_sources=False)["record"]
        except FileNotFoundError:
            latest_record = None
        if latest_record is not None and has_payload(latest_record.get("payload", {}), after_payload):
            return
        raise ConcurrentTaskUpdateError(
            f"Canonical task {task_id} changed in Git; reload before retrying"
        )

    def _row_to_state(self, row: tuple[Any, ...]) -> TaskState:
        (
            task_id,
            status_val,
            owner,
            lease_id,
            contract_raw,
            context_raw,
            checkpoint_raw,
            receipts_raw,
            heartbeat_expires_at,
            created_at,
            updated_at,
        ) = row
        # Projection rows are reconstructed directly; event/API parsing stays canonical.
        contract_data = json.loads(contract_raw)
        if (type(contract_data) is not dict
                or set(contract_data) != set(GoalContract.__dataclass_fields__)):
            raise ValueError("task contract fields are not canonical")
        contract = GoalContract.from_dict(contract_data)
        context = ScopeContext(**json.loads(context_raw))
        checkpoint_data = json.loads(checkpoint_raw)
        if not isinstance(checkpoint_data, dict) or set(checkpoint_data) != {
            "phase", "next_action", "affected_paths", "evidence_ids", "blockers", "state_data",
        }:
            raise ValueError("task checkpoint fields are not canonical")
        return TaskState(
            task_id=task_id,
            status=status_val,
            owner=owner,
            lease_id=lease_id,
            contract=contract,
            context=context,
            checkpoint=TaskCheckpoint.from_dict(checkpoint_data),
            verification_receipts=json.loads(receipts_raw),
            heartbeat_expires_at=heartbeat_expires_at,
            created_at=created_at,
            updated_at=updated_at,
        )

