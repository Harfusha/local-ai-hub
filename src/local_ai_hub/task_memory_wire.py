"""Pure helpers for projecting and measuring task-memory MCP responses."""

from __future__ import annotations

import copy
from typing import Any

from .json_utils import dumps as json_dumps
from .token_accounting import json_tokens


def restore_checkpoint_projection_fields(source: Any, target: Any) -> None:
    """Preserve explicit empty blockers and safe private-state omission receipts."""
    if not isinstance(source, dict) or not isinstance(target, dict):
        return
    sources = [source.get("task")]
    targets = [target.get("task")]
    if isinstance(source.get("tasks"), list) and isinstance(target.get("tasks"), list):
        by_id = {item.get("task_id"): item for item in target["tasks"] if isinstance(item, dict)}
        sources.extend(source["tasks"])
        targets.extend(
            (
                by_id.get(item.get("task_id"))
                or (
                    target["tasks"][index]
                    if index < len(target["tasks"])
                    and isinstance(target["tasks"][index], dict)
                    and not target["tasks"][index].get("task_id")
                    else None
                )
            ) if isinstance(item, dict) else None
            for index, item in enumerate(source["tasks"])
        )
    for raw_task, projected_task in zip(sources, targets):
        raw_checkpoint = raw_task.get("checkpoint") if isinstance(raw_task, dict) else None
        projected_checkpoint = projected_task.get("checkpoint") if isinstance(projected_task, dict) else None
        if (
            isinstance(raw_checkpoint, dict)
            and isinstance(projected_checkpoint, dict)
            and raw_checkpoint.get("blockers") == []
        ):
            projected_checkpoint["blockers"] = []
        if isinstance(raw_checkpoint, dict) and isinstance(projected_checkpoint, dict):
            allowed = {"memory_audit_history", "_pending_fenced_work", "file_snapshots", "raw_debug", "_agent_task_scope"}
            omitted = raw_checkpoint.get("state_data_omitted", [])
            safe_omitted = {key for key in omitted if isinstance(key, str) and key in allowed} if isinstance(omitted, list) else set()
            state_data = raw_checkpoint.get("state_data")
            if isinstance(state_data, dict):
                safe_omitted.update(key for key in allowed if key in state_data)
            if safe_omitted:
                projected_checkpoint["state_data_omitted"] = sorted(safe_omitted)


def task_memory_audit_projection(value: Any) -> Any:
    """Current usage receipt only; never expose history, prompts or source bodies."""
    if value is None:
        return None
    if not isinstance(value, dict):
        return {"invalid": True}
    out: dict[str, Any] = {}
    truncated = value.get("truncated") is True
    used = value.get("used_ids")
    if isinstance(used, (list, tuple)):
        out["used_ids"] = [item for item in used[:8] if isinstance(item, str)]
        truncated |= len(used) > 8
    reason = value.get("not_used_reason")
    if isinstance(reason, str):
        out["not_used_reason"] = reason[:512]
        truncated |= len(reason) > 512
    if isinstance(value.get("source_checked"), bool):
        out["source_checked"] = value["source_checked"]
    checks = value.get("source_checks")
    if isinstance(checks, dict):
        out["source_checks"] = {}
        for memory_id, check in list(checks.items())[:8]:
            if not isinstance(memory_id, str):
                continue
            if isinstance(check, bool):
                out["source_checks"][memory_id] = check
            elif isinstance(check, dict):
                projected = {key: check[key] for key in ("checked", "source_checked")
                             if isinstance(check.get(key), bool)}
                if isinstance(check.get("evidence_id"), str):
                    projected["evidence_id"] = check["evidence_id"]
                if isinstance(check.get("evidence_ids"), (list, tuple)):
                    projected["evidence_ids"] = [item for item in check["evidence_ids"][:8]
                                                 if isinstance(item, str)]
                    truncated |= len(check["evidence_ids"]) > 8
                out["source_checks"][memory_id] = projected
        truncated |= len(checks) > 8
    if truncated:
        out["truncated"] = True
    return out


def normalize_task_memory_response(value: Any) -> Any:
    """Apply the deterministic key ordering used by the MCP memory projection."""
    if isinstance(value, dict):
        normalized = {key: normalize_task_memory_response(value[key]) for key in sorted(value)}
        if {"phase", "affected_paths", "evidence_ids", "state_data"} <= normalized.keys():
            normalized.setdefault("blockers", [])
            normalized = {key: normalized[key] for key in sorted(normalized)}
        return normalized
    if isinstance(value, list):
        return [normalize_task_memory_response(item) for item in value]
    return value


def task_private_state_projection(value: Any) -> Any:
    """Withhold server-only checkpoint history and fencing credentials."""
    projected = copy.deepcopy(value)
    if not isinstance(projected, dict):
        return projected
    tasks = [projected.get("task")]
    if isinstance(projected.get("tasks"), list):
        tasks.extend(projected["tasks"])
    for task in tasks:
        if not isinstance(task, dict):
            continue
        checkpoint = task.get("checkpoint")
        if not isinstance(checkpoint, dict):
            continue
        state = checkpoint.get("state_data")
        if not isinstance(state, dict):
            continue
        memory_projection = task_memory_projection({"task": task})
        if memory_projection is not None:
            task["checkpoint"] = memory_projection["task"]["checkpoint"]
            continue
        private_keys = {"memory_audit_history", "_pending_fenced_work", "file_snapshots", "raw_debug", "_agent_task_scope"}
        omitted = {key for key in private_keys if key in state}
        previous = checkpoint.get("state_data_omitted", [])
        if isinstance(previous, list):
            omitted.update(key for key in previous if isinstance(key, str) and key in private_keys)
        for key in private_keys:
            state.pop(key, None)
        if "memory_audit" in state:
            state["memory_audit"] = task_memory_audit_projection(state["memory_audit"])
        if omitted:
            checkpoint["state_data_omitted"] = sorted(omitted)
        else:
            checkpoint.pop("state_data_omitted", None)
    return projected


def task_memory_projection(value: Any) -> dict[str, Any] | None:
    """Carry the adoption bundle and resumable checkpoint without silent loss."""
    if not isinstance(value, dict):
        return None
    task = value.get("task")
    if not isinstance(task, dict):
        return None
    checkpoint = task.get("checkpoint")
    if not isinstance(checkpoint, dict):
        return None
    state = checkpoint.get("state_data")
    if not isinstance(state, dict):
        return None
    memory = state.get("memory_context")
    if not isinstance(memory, dict):
        return None
    context = memory.get("context")
    if (type(memory.get("schema_version")) is not int or memory.get("schema_version") != 2
            or "tenant_key" in memory or "tenant" in memory or not isinstance(context, dict)
            or "tenant" in context or "tenant_key" in context):
        raise ValueError("unsupported retired memory snapshot contract")
    bundle = {key: copy.deepcopy(memory[key]) for key in (
        "schema_version", "context", "instruction", "items", "warnings", "estimated_tokens",
    ) if key in memory}
    projected_task = {key: copy.deepcopy(task[key]) for key in (
        "task_id", "status", "owner", "lease_id", "created_at", "updated_at",
        "heartbeat_expires_at", "stale", "checkpoint_revision", "binding_revision",
    ) if key in task}
    # The producer owns relevance and bounded content. Preserve item wrappers
    # and metadata exactly; do not rerank or truncate advice here.
    if isinstance(task.get("context"), dict):
        projected_task["context"] = {
            key: task["context"][key] for key in (
                "repository_id", "clone_id", "worktree_id", "branch", "task_id", "session_id",
            ) if isinstance(task["context"].get(key), str)
        }
    private_state_keys = {"memory_audit_history", "_pending_fenced_work", "file_snapshots", "raw_debug", "_agent_task_scope"}
    projected_state = {
        key: copy.deepcopy(item) for key, item in state.items()
        if key not in {"memory_context", "memory_audit"} | private_state_keys
    }
    projected_state["memory_context"] = bundle
    if "memory_audit" in state:
        projected_state["memory_audit"] = task_memory_audit_projection(state["memory_audit"])
    checkpoint_fields: tuple[str, ...] = ("phase", "affected_paths", "evidence_ids", "blockers")
    if task.get("status") != "failed":
        checkpoint_fields = ("phase", "next_action", "affected_paths", "evidence_ids", "blockers")
    projected_task["checkpoint"] = {
        key: copy.deepcopy(checkpoint[key]) for key in checkpoint_fields if key in checkpoint
    }
    projected_task["checkpoint"].setdefault("blockers", [])
    projected_task["checkpoint"]["state_data"] = projected_state
    prior_omissions = checkpoint.get("state_data_omitted", [])
    omitted = {key for key in private_state_keys if key in state}
    if isinstance(prior_omissions, list):
        omitted.update(key for key in prior_omissions if isinstance(key, str) and key in private_state_keys)
    if omitted:
        projected_task["checkpoint"]["state_data_omitted"] = sorted(omitted)
    projected = {key: copy.deepcopy(value[key]) for key in (
        "success", "status", "status_code", "error", "terminal", "retryable",
        "context_id", "task_id", "request_id", "artifact_id", "evidence_ids",
        "stale", "degraded", "partial", "supported", "unsupported", "outcome_unknown",
        "request_not_sent", "in_progress", "cancelled", "timed_out", "fallback_used",
        "mutation_applied", "operation_not_started", "has_more", "next_offset", "offset", "limit", "next_cursor",
        "attempt_fence",
    ) if key in value}
    if isinstance(value.get("tasks"), list):
        projected["tasks"] = task_private_state_projection({"tasks": value["tasks"]})["tasks"]
    projected["task"] = projected_task
    if "task_id" in projected_task:
        projected["task_id"] = projected_task["task_id"]
    return projected


def task_memory_essential_response(value: dict[str, Any]) -> dict[str, Any]:
    """Return the success/error envelope used as the MCP memory fallback."""
    essential = {key: copy.deepcopy(value[key]) for key in (
        "success", "status", "status_code", "error", "terminal", "retryable",
        "context_id", "task_id", "request_id", "stale", "degraded", "partial", "task",
        "supported", "unsupported", "outcome_unknown", "request_not_sent",
        "in_progress", "cancelled", "timed_out", "fallback_used",
        "mutation_applied", "operation_not_started", "tasks", "has_more", "next_offset", "offset", "limit", "next_cursor",
        "attempt_fence",
    ) if key in value}
    task = essential.get("task")
    if isinstance(task, dict):
        essential["task"] = {
            key: task[key] for key in ("task_id", "status", "checkpoint_revision", "binding_revision", "checkpoint")
            if key in task
        }
    return essential


def task_minimal_response(value: dict[str, Any]) -> dict[str, Any]:
    """Keep task identity and active mutation credentials in a bounded summary."""
    minimal = {key: copy.deepcopy(value[key]) for key in (
        "success", "status", "task_id", "request_id", "mutation_applied", "operation_not_started",
        "attempt_fence", "checkpoint_revision", "binding_revision",
    ) if key in value}
    task = value.get("task")
    if isinstance(task, dict):
        for key in ("task_id", "status", "checkpoint_revision", "binding_revision"):
            if key in task:
                minimal.setdefault(key, task[key])
    minimal.update(partial=True, truncated=True, complete=False, omitted_fields=["task.checkpoint"])
    return minimal


def task_minimal_wire_tokens(value: dict[str, Any], requested: int) -> int:
    """Bound the final success fallback, including optional diagnostic accounting."""
    payload = task_minimal_response(value)
    payload["response_budget"] = {
        "requested_tokens": requested,
        # A persisted task/receipt cannot reach this count, but reserving a
        # complete integer keeps the same preflight valid for debug responses.
        "original_tokens": 2**63 - 1,
        "returned_tokens": 0,
        "unit": "estimated_tokens",
    }
    for _ in range(16):
        returned = mcp_wire_tokens(payload)
        payload["response_budget"]["returned_tokens"] = returned
        measured = mcp_wire_tokens(payload)
        if measured == returned:
            return measured
    return measured


def mcp_wire_tokens(payload: dict[str, Any], *, text_payload: Any = None) -> int:
    """Measure the serialized MCP text-plus-structured response envelope."""
    visible = payload if text_payload is None else text_payload
    return json_tokens({
        "content": [{"type": "text", "text": json_dumps(visible)}],
        "structuredContent": payload,
        "isError": False,
    })


def task_memory_original_tokens(value: Any) -> int:
    """Measure the canonical complete-adoption wire, excluding optional wrappers.

    `original_tokens` has this stable meaning even when callers add delta,
    reuse, debug, or private accounting metadata around the same memory bundle.
    """
    sanitized = task_private_state_projection(value)
    if isinstance(sanitized, dict):
        sanitized.pop("request_id", None)
    projection = task_memory_projection(sanitized)
    canonical = normalize_task_memory_response(projection if projection is not None else sanitized)
    return mcp_wire_tokens(canonical)


def task_memory_wire_tokens(value: dict[str, Any], requested: int) -> int:
    """Measure the smallest successful MCP wire candidate with full adoption advice."""
    sanitized = task_private_state_projection(value)
    projection = task_memory_projection(sanitized)
    canonical = normalize_task_memory_response(projection if projection is not None else sanitized)
    original = task_memory_original_tokens(canonical)
    minimum: int | None = None
    for source in (canonical, task_memory_essential_response(canonical)):
        payload = copy.deepcopy(source)
        payload["response_budget"] = {
            "requested_tokens": requested,
            "original_tokens": original,
            "returned_tokens": 0,
            "unit": "estimated_tokens",
        }
        for _ in range(16):
            returned = mcp_wire_tokens(payload, text_payload=payload)
            payload["response_budget"]["returned_tokens"] = returned
            measured = mcp_wire_tokens(payload, text_payload=payload)
            if measured == returned:
                minimum = measured if minimum is None else min(minimum, measured)
                break
        else:
            minimum = measured if minimum is None else min(minimum, measured)
    return minimum if minimum is not None else 0
