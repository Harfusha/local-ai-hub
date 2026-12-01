"""Opaque immutable task bindings for clients with bounded, private readbacks."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import hmac
import json
import re

from .agent_task_models import ConcurrentTaskUpdateError, TaskState, _task_scope_root


def task_binding_revision(task: TaskState) -> str:
    """Bind the entire contract and execution identity without disclosing them.

    A checkpoint revision remains a separate progress CAS. Excluding progress,
    heartbeat times and source content keeps this binding usable across owned
    checkpoints while detecting contract edits, task adoption and scope changes.
    """
    scope = task.checkpoint.state_data.get("_agent_task_scope", {})
    value = {
        "version": 1, "task_id": task.task_id, "owner": task.owner,
        "contract": task.contract.to_dict(), "context": asdict(task.context),
        "root": _task_scope_root(task),
        "scope": {key: scope.get(key) for key in ("version", "project_id", "worktree_id")},
    }
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")).hexdigest()


def validate_task_binding_revision(task: TaskState, expected: str | None) -> None:
    if expected is None:
        return
    if not isinstance(expected, str) or re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        raise ValueError("expected_binding_revision must be a lowercase SHA-256 binding digest")
    if not hmac.compare_digest(expected, task_binding_revision(task)):
        raise ConcurrentTaskUpdateError("task binding revision changed; read the current task before retrying")
