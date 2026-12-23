"""Canonical Git-backed project tasks, goals, contracts, and checkpoints.

The Git repository is the authoritative owner for approved project tasks.
Local execution leases, private receipts, in-flight attempts, and transient
events stay local to the node's SQLite projection.
"""
from __future__ import annotations

import re
import hashlib
from copy import deepcopy
from collections.abc import Mapping
from itertools import islice
from pathlib import Path
from typing import Any

from .agent_task_models import TaskStatus
from .repo_knowledge import RepoKnowledgeStore, _identifier, _text, validate_knowledge_file
from .repo_plan.schema_validation import RepoPlanValidationError
from .verified_execution import EXECUTION_KEY, MAX_OBLIGATIONS, normalize_execution

_CONTRACT_FIELDS = {
    "goal", "description", "acceptance_criteria", "non_goals", "constraints", "risk_profile",
}
_CHECKPOINT_FIELDS = {"phase", "next_action", "blockers", "affected_paths"}
_ALLOWED_STATUSES = {status.value for status in TaskStatus} | {"needs_revalidation"}
_MAX_PROJECT_TASKS = 10000


def _reject(message: str = "Invalid canonical project task") -> RepoPlanValidationError:
    return RepoPlanValidationError(message)


def _bounded_text(value: Any, maximum: int = 1500) -> bool:
    return value == "" or _text(value, maximum)


def _safe_relative_path(value: Any) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= 512
        and not any(char in value for char in ("\\", ":"))
        and all(part not in {"", ".", ".."} and part.casefold() != ".git"
                for part in value.split("/"))
        and all(char.isprintable() for char in value)
    )


def validate_project_task_payload(record: Mapping[str, Any]) -> None:
    """Validate canonical project task record envelope and payload."""
    payload = record.get("payload")
    if (
        not isinstance(payload, dict)
        or not {"task_id", "status", "contract", "checkpoint"} <= set(payload)
        or set(payload) - {
            "task_id", "status", "contract", "checkpoint",
            "historical_verification", "source_dependencies", "previous_attempt",
            "created_at", "updated_at",
        }
        or not _identifier(payload["task_id"])
        or payload["status"] not in _ALLOWED_STATUSES
        or record.get("id") != payload["task_id"]
        or not isinstance(record.get("provenance"), dict)
        or not isinstance(record.get("evidence"), list)
        or not isinstance(record.get("relations"), list)
    ):
        raise _reject()

    if "previous_attempt" in payload:
        attempt = payload["previous_attempt"]
        if (
            not isinstance(attempt, dict)
            or set(attempt) != {"attempt_id", "parent_revision"}
            or not _identifier(attempt["attempt_id"])
            or attempt["attempt_id"] == payload["task_id"]
            or not isinstance(attempt["parent_revision"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", attempt["parent_revision"])
        ):
            raise _reject("Invalid project task attempt ancestry")

    if "historical_verification" in payload:
        summaries = payload["historical_verification"]
        if not isinstance(summaries, list) or len(summaries) > 8 or any(
            not isinstance(item, dict)
            or set(item) != {
                "criterion_digest", "revision_digest", "source_snapshot_digest", "evidence_type", "reported_pass",
            }
            or not isinstance(item["criterion_digest"], str)
            or re.fullmatch(r"[0-9a-f]{64}", item["criterion_digest"]) is None
            or not isinstance(item["revision_digest"], str)
            or re.fullmatch(r"[0-9a-f]{64}", item["revision_digest"]) is None
            or not isinstance(item["source_snapshot_digest"], str)
            or re.fullmatch(r"[0-9a-f]{64}", item["source_snapshot_digest"]) is None
            or not isinstance(item["evidence_type"], str)
            or item["evidence_type"] not in {"test", "benchmark", "source_review"}
            or item["reported_pass"] is not True
            for item in summaries
        ):
            raise _reject("Invalid historical task verification summary")

    contract = payload["contract"]
    checkpoint = payload["checkpoint"]
    if (not isinstance(contract, dict) or not _CONTRACT_FIELDS <= set(contract)
            or set(contract) - (_CONTRACT_FIELDS | {"slo_profile"})):
        raise _reject("Invalid task contract schema")
    if not _text(contract["goal"], 1500) or not _bounded_text(contract["description"], 1500):
        raise _reject("Invalid task contract text bounds")
    if contract["risk_profile"] not in ("normal", "low", "medium", "high", "critical"):
        raise _reject("Invalid task contract risk profile")
    for key in ("acceptance_criteria", "constraints", "non_goals"):
        items = contract[key]
        count_limit, text_limit = (MAX_OBLIGATIONS, 512) if key == "acceptance_criteria" else (32, 300)
        if (not isinstance(items, list) or len(items) > count_limit
                or not all(_text(item, text_limit) for item in items)):
            raise _reject(f"Invalid task contract {key}")
    if "slo_profile" in contract:
        if not contract["acceptance_criteria"]:
            raise _reject("Verified task contract requires at least one acceptance criterion")
        profile = contract["slo_profile"]
        # Only the portable verification specification belongs in Git. Other
        # SLO data can contain private runtime hints or local receipt identities.
        if not isinstance(profile, dict) or set(profile) != {EXECUTION_KEY}:
            raise _reject("Invalid portable task execution profile")
        try:
            normalize_execution(contract["acceptance_criteria"], profile[EXECUTION_KEY])
        except (ValueError, TypeError, RecursionError) as exc:
            raise _reject("Invalid portable task verification graph") from exc

    if not isinstance(checkpoint, dict) or set(checkpoint) != _CHECKPOINT_FIELDS:
        raise _reject("Invalid task checkpoint schema")
    if not _bounded_text(checkpoint["phase"], 200) or not _bounded_text(checkpoint["next_action"], 500):
        raise _reject("Invalid task checkpoint text")
    for key in ("blockers", "affected_paths"):
        items = checkpoint[key]
        if not isinstance(items, list) or len(items) > 64:
            raise _reject(f"Invalid task checkpoint {key}")
        if key == "blockers" and not all(_text(item, 300) for item in items):
            raise _reject("Invalid task checkpoint blocker")
        if key == "affected_paths" and not all(_safe_relative_path(item) for item in items):
            raise _reject("Invalid task checkpoint path")


def build_project_task_record(
    store: RepoKnowledgeStore,
    task: Mapping[str, Any],
    *,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct an in-memory canonical task record ready for storage validation."""
    task_id = str(task.get("task_id", "")).strip()
    if not _identifier(task_id):
        raise _reject("Task identity must be a canonical identifier")

    contract = task.get("contract")
    checkpoint = task.get("checkpoint")
    if not isinstance(contract, dict) or not isinstance(checkpoint, dict):
        raise _reject("Task must contain contract and checkpoint objects")

    manifest, _ = store.manifest()
    payload: dict[str, Any] = {
        "task_id": task_id,
        "status": str(task.get("status", "planned")),
        "contract": {
            "goal": str(contract.get("goal", "")),
            "description": str(contract.get("description", "") or ""),
            "acceptance_criteria": list(contract.get("acceptance_criteria") or []),
            "non_goals": list(contract.get("non_goals") or []),
            "constraints": list(contract.get("constraints") or []),
            "risk_profile": str(contract.get("risk_profile", "normal")),
        },
        "checkpoint": {
            "phase": str(checkpoint.get("phase", "") or ""),
            "next_action": str(checkpoint.get("next_action", "") or ""),
            "blockers": list(checkpoint.get("blockers") or []),
            "affected_paths": sorted(set(checkpoint.get("affected_paths") or [])),
        },
    }
    profile = contract.get("slo_profile", {})
    if not isinstance(profile, dict):
        raise _reject("Invalid task execution profile")
    if EXECUTION_KEY in profile:
        payload["contract"]["slo_profile"] = {EXECUTION_KEY: deepcopy(profile[EXECUTION_KEY])}
    if "previous_attempt" in task:
        payload["previous_attempt"] = dict(task["previous_attempt"])
    if "historical_verification" in task:
        payload["historical_verification"] = task["historical_verification"]

    record = {
        "schema_version": 1,
        "project_id": manifest["project_id"],
        "kind": "task",
        "id": task_id,
        "payload": payload,
        "provenance": provenance or {"origin_kind": "manual"},
        "evidence": [],
        "relations": list(task.get("relations") or []),
    }
    validate_project_task_payload(record)
    return record


def build_historical_verification(
    task: Mapping[str, Any], receipts: list[Any], *, source_snapshot_id: str,
) -> list[dict[str, Any]]:
    """Return bounded completion summaries without publishing receipt identities or contents."""
    if task.get("status") != TaskStatus.COMPLETED.value:
        return []
    contract = task.get("contract")
    links = task.get("verification_receipts")
    criteria = contract.get("acceptance_criteria") if isinstance(contract, Mapping) else None
    if not isinstance(criteria, list) or not all(isinstance(item, str) for item in criteria):
        raise _reject("Invalid completed task verification criteria")
    profile = contract.get("slo_profile") if isinstance(contract, Mapping) else None
    if profile is None:
        return []
    if not isinstance(profile, Mapping):
        raise _reject("Invalid completed task execution profile")
    if EXECUTION_KEY not in profile:
        return []
    if set(profile) != {EXECUTION_KEY}:
        raise _reject("Invalid completed task execution profile")
    try:
        normalize_execution(criteria, profile[EXECUTION_KEY])
    except (ValueError, TypeError, RecursionError) as exc:
        raise _reject("Invalid completed task verification graph") from exc
    if len(criteria) > 8:
        return []
    if re.fullmatch(r"[0-9a-f]{64}", source_snapshot_id) is None:
        raise _reject("Completed task source snapshot is unavailable")
    if not criteria:
        return []
    if not isinstance(links, Mapping) or not isinstance(receipts, list):
        raise _reject("Completed task verification inventory is unavailable")
    if len(receipts) > 64:
        return []
    indexed: dict[str, Mapping[str, Any]] = {}
    for receipt in receipts:
        if not isinstance(receipt, Mapping):
            raise _reject("Invalid task verification receipt")
        receipt_id = receipt.get("receipt_id")
        if not isinstance(receipt_id, str) or not receipt_id or receipt_id in indexed:
            raise _reject("Invalid or duplicate task verification receipt")
        indexed[receipt_id] = receipt
    summaries = []
    for criterion in criteria:
        receipt_id = links.get(criterion)
        receipt = indexed.get(receipt_id) if isinstance(receipt_id, str) else None
        revision = receipt.get("repository_revision") if receipt else None
        if (
            receipt is None or receipt.get("task_id") != task.get("task_id")
            or receipt.get("criterion") != criterion or receipt.get("passed") is not True
            or not isinstance(revision, str) or not revision.strip()
            or not isinstance(receipt.get("evidence_type"), str)
            or receipt["evidence_type"] not in {"test", "benchmark", "source_review"}
        ):
            raise _reject("Completed task receipt is missing, stale, or mismatched")
        summaries.append({
            "criterion_digest": hashlib.sha256(criterion.encode("utf-8")).hexdigest(),
            "revision_digest": hashlib.sha256(revision.encode("utf-8")).hexdigest(),
            "source_snapshot_digest": source_snapshot_id,
            "evidence_type": receipt["evidence_type"],
            "reported_pass": True,
        })
    return summaries


def task_file_path(repo_root: Path | str, task_id: str) -> Path:
    """Return filesystem path for canonical project task file."""
    if not _identifier(task_id):
        raise _reject("Invalid task identifier")
    return Path(repo_root) / ".local-ai-hub" / "agent-os" / "tasks" / f"{task_id}.json"


def load_project_task(repo_root: Path | str, task_id: str) -> dict[str, Any]:
    """Load canonical project task from disk and validate schema."""
    path = task_file_path(repo_root, task_id)
    if not path.is_file():
        raise FileNotFoundError(f"Canonical project task '{task_id}' not found at {path}")
    data = path.read_bytes()
    rel_path = f".local-ai-hub/agent-os/tasks/{task_id}.json"
    record = validate_knowledge_file(rel_path, data)
    return record


def list_project_tasks(repo_root: Path | str) -> list[dict[str, Any]]:
    """Enumerate canonical tasks; reject an incomplete or unsafe inventory."""
    tasks_dir = Path(repo_root) / ".local-ai-hub" / "agent-os" / "tasks"
    if tasks_dir.is_symlink() or getattr(tasks_dir, "is_junction", lambda: False)():
        raise _reject("Canonical task directory cannot be a link")
    if not tasks_dir.is_dir():
        if tasks_dir.exists():
            raise _reject("Canonical task directory is unavailable")
        return []
    entries = list(islice(tasks_dir.iterdir(), _MAX_PROJECT_TASKS + 1))
    if len(entries) > _MAX_PROJECT_TASKS:
        raise _reject("Canonical task inventory exceeds the record limit")
    tasks = []
    for file in sorted(entry for entry in entries if entry.suffix == ".json"):
        if file.is_symlink() or getattr(file, "is_junction", lambda: False)() or not file.is_file():
            raise _reject("Canonical task record is unavailable")
        task_id = file.stem
        if not _identifier(task_id):
            raise _reject("Canonical task filename has an invalid identifier")
        tasks.append(load_project_task(repo_root, task_id))
    return tasks


def competing_project_task_attempts(tasks: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Find sibling attempts from one portable task lineage; this is not a lock."""
    groups: dict[str, list[str]] = {}
    for record in tasks:
        payload = record.get("payload", {})
        previous = payload.get("previous_attempt") if isinstance(payload, dict) else None
        if isinstance(previous, dict):
            groups.setdefault(previous["attempt_id"], []).append(payload["task_id"])
    return {
        task_id: sorted(siblings)
        for siblings in groups.values() if len(siblings) > 1
        for task_id in siblings
    }
