"""Canonical Git-backed project memory records.

Git is the authoritative owner of reviewed durable knowledge, facts, concepts,
and patterns. Ephemeral session context, credentials, and local execution evidence
are strictly excluded and remain in local SQLite.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from itertools import islice
from pathlib import Path
from typing import Any

from .repo_knowledge import RepoKnowledgeStore, _identifier, _text
from .evidence import _valid_portable_locator
from .repo_knowledge_privacy import contains_private_project_data
from .repo_plan.schema_validation import RepoPlanValidationError

_ALLOWED_KINDS = {"concept", "fact", "pattern", "rule", "decision", "negative_knowledge"}
_ALLOWED_SCOPES = {"project", "workspace", "branch", "task"}
_ALLOWED_SENSITIVITIES = {"low", "internal"}
_MAX_PROJECT_MEMORY_RECORDS = 10000


def _reject(message: str = "Invalid canonical project memory") -> RepoPlanValidationError:
    return RepoPlanValidationError(message)


def validate_project_memory_payload(record: Mapping[str, Any]) -> None:
    """Validate canonical project memory envelope and payload."""
    payload = record.get("payload")
    if (
        not isinstance(payload, dict)
        or not {"record_id", "kind", "scope", "key", "value"} <= set(payload)
        or set(payload) - {
            "record_id", "kind", "scope", "key", "value", "confidence",
            "scope_id", "status",
            "source", "sensitivity", "quarantine_reason", "contradicts_record_id",
            "supersedes_record_id", "expires_at", "created_at", "updated_at",
        }
        or not _identifier(payload["record_id"])
        or record.get("id") != payload["record_id"]
        or not isinstance(payload["kind"], str)
        or payload["kind"] not in _ALLOWED_KINDS
        or ("status" in payload and (
            not isinstance(payload["status"], str)
            or payload["status"] not in {"active", "confirmed", "quarantined", "superseded"}
        ))
        or not isinstance(payload["scope"], str)
        or payload["scope"] not in _ALLOWED_SCOPES
        or not _text(payload["key"], 256)
        or ("scope_id" in payload and not isinstance(payload["scope_id"], str))
        or not isinstance(record.get("provenance"), dict)
        or not isinstance(record.get("evidence"), list)
        or not isinstance(record.get("relations"), list)
    ):
        raise _reject()

    # Durable memory may be shared through Git; reject private field names and
    # recognizable credential values wherever they appear in nested content.
    if contains_private_project_data(payload):
        raise _reject("Project memory payload contains private session, receipt, or credential data")
    if contains_private_project_data(record["provenance"]) or "root" in record["provenance"]:
        raise _reject("Project memory provenance contains local or private identity")
    if len(record["evidence"]) > 16 or any(not _valid_portable_locator(ref) for ref in record["evidence"]):
        raise _reject("Project memory evidence must use bounded portable source references")

    scope = payload["scope"]
    scope_id = payload.get("scope_id", "")
    if scope in {"task", "branch"}:
        valid_scope_id = (
            _identifier(scope_id) if scope == "task"
            else _text(scope_id, 200) and not any(char.isspace() for char in scope_id)
            and ".." not in scope_id and not scope_id.startswith("/") and not scope_id.endswith("/")
        )
        expected_relations = ([{
            "type": "belongs_to", "target_kind": scope, "target_id": scope_id,
        }] if valid_scope_id else [])
        if not valid_scope_id or record["relations"] != expected_relations:
            raise _reject("Scoped project memory identity is invalid")
    elif scope_id or record["relations"]:
        raise _reject("Project memory cannot contain a task or branch identity")

    value = payload["value"]
    if not (isinstance(value, (str, dict, list)) and len(json.dumps(value, separators=(",", ":"))) <= 65536):
        raise _reject("Memory value exceeds size or type constraints")

    confidence = payload.get("confidence", 1.0)
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not (0.0 <= confidence <= 1.0):
        raise _reject("Memory confidence must be between 0.0 and 1.0")

    sensitivity = payload.get("sensitivity", "internal")
    if sensitivity == "confidential":
        raise _reject("confidential memory cannot be published in the shared Git store")
    if sensitivity not in _ALLOWED_SENSITIVITIES:
        raise _reject("Invalid memory sensitivity")

    for field in ("created_at", "updated_at", "expires_at"):
        if field not in payload:
            continue
        timestamp = payload[field]
        if field == "expires_at" and timestamp is None:
            continue
        try:
            valid = type(timestamp) in (int, float) and math.isfinite(timestamp) and timestamp >= 0
        except OverflowError:
            valid = False
        if not valid:
            raise _reject(f"Memory {field} must be a finite nonnegative timestamp")
    for field in ("contradicts_record_id", "supersedes_record_id"):
        if field in payload and not _identifier(payload[field]):
            raise _reject(f"Memory {field} must be a canonical record identifier")


def build_project_memory_record(
    store: RepoKnowledgeStore,
    memory_data: Mapping[str, Any],
    *,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a canonical memory record ready for persistence."""
    raw_kind = memory_data.get("kind", "fact")
    raw_scope = memory_data.get("scope", "project")
    kind = str(getattr(raw_kind, "value", raw_kind))
    scope = str(getattr(raw_scope, "value", raw_scope))
    scope_id = str(memory_data.get("scope_id", "")).strip()
    record_id = str(memory_data.get("record_id", "")).strip()
    if not _identifier(record_id):
        # Generate stable id from key and scope
        h = hashlib.sha256(f"{scope}:{scope_id}:{memory_data.get('key', '')}".encode()).hexdigest()[:16]
        record_id = f"mem-{h}"

    manifest, _ = store.manifest()
    if scope == "task":
        task = store.get("task", scope_id, verify_sources=False)["record"]
        if task.get("project_id") != manifest["project_id"]:
            raise _reject("Task memory belongs to another project")
    payload: dict[str, Any] = {
        "record_id": record_id,
        "kind": kind,
        "scope": scope,
        "key": str(memory_data.get("key", "")).strip(),
        "value": memory_data.get("value"),
        "confidence": memory_data.get("confidence", 1.0),
        "source": str(memory_data.get("source", "agent") or "agent"),
        "sensitivity": str(memory_data.get("sensitivity", "internal")),
        "status": str(getattr(memory_data.get("status", "active"), "value", memory_data.get("status", "active"))),
    }
    if scope in {"task", "branch"}:
        payload["scope_id"] = scope_id
    if "quarantine_reason" in memory_data and memory_data["quarantine_reason"]:
        payload["quarantine_reason"] = str(memory_data["quarantine_reason"])
    for field in ("contradicts_record_id", "supersedes_record_id"):
        if field in memory_data and memory_data[field] not in (None, ""):
            payload[field] = memory_data[field]
    for field in ("created_at", "updated_at", "expires_at"):
        if field in memory_data:
            payload[field] = memory_data[field]

    record = {
        "schema_version": 1,
        "project_id": manifest["project_id"],
        "kind": "memory",
        "id": record_id,
        "payload": payload,
        "provenance": provenance or {"origin_kind": "manual"},
        "evidence": list(memory_data.get("evidence", []) or []),
        "relations": ([{
            "type": "belongs_to", "target_kind": scope, "target_id": scope_id,
        }] if scope in {"task", "branch"} else []),
    }
    validate_project_memory_payload(record)
    return record


def memory_file_path(repo_root: Path | str, record_id: str) -> Path:
    """Return filesystem path for canonical project memory file."""
    if not _identifier(record_id):
        raise _reject("Invalid memory record identifier")
    return Path(repo_root) / ".local-ai-hub" / "agent-os" / "memory" / f"{record_id}.json"


def load_project_memory(repo_root: Path | str, record_id: str) -> dict[str, Any]:
    """Read bounded canonical memory with project and filesystem identity checks."""
    record = RepoKnowledgeStore(repo_root, read_only=True).get("memory", record_id, verify_sources=False)["record"]
    if not isinstance(record, dict):
        raise _reject("Invalid memory record")
    return record


def _project_memory_files(repo_root: Path | str) -> list[Path]:
    mem_dir = Path(repo_root) / ".local-ai-hub" / "agent-os" / "memory"
    if mem_dir.is_symlink() or getattr(mem_dir, "is_junction", lambda: False)():
        raise _reject("Canonical memory directory cannot be a link")
    if not mem_dir.is_dir():
        if mem_dir.exists():
            raise _reject("Canonical memory directory is unavailable")
        return []
    entries = list(islice(mem_dir.iterdir(), _MAX_PROJECT_MEMORY_RECORDS + 1))
    if len(entries) > _MAX_PROJECT_MEMORY_RECORDS:
        raise _reject("Canonical memory inventory exceeds the record limit")
    files = sorted(entry for entry in entries if entry.suffix == ".json")
    for file in files:
        if file.is_symlink() or getattr(file, "is_junction", lambda: False)() or not file.is_file():
            raise _reject("Canonical memory record is unavailable")
        record_id = file.stem
        if not _identifier(record_id):
            raise _reject("Canonical memory filename has an invalid identifier")
    return files


def list_project_memory(repo_root: Path | str, *, kind: str = "") -> list[dict[str, Any]]:
    """Enumerate canonical memory; reject an incomplete or unsafe inventory."""
    records = []
    for file in _project_memory_files(repo_root):
        rec = load_project_memory(repo_root, file.stem)
        if not kind or rec.get("payload", {}).get("kind") == kind:
            records.append(rec)
    return records


def scan_project_memory_candidates(
    store: RepoKnowledgeStore, *, max_records: int = 128,
) -> dict[str, Any]:
    """Read a bounded context sample, explicitly reporting an incomplete scan.

    Complete authoritative reads continue to use ``list_project_memory``.
    The context sample uses the knowledge reader's byte, path and revision fences.
    """
    if type(max_records) is not int or not 1 <= max_records <= 1000:
        raise ValueError("canonical memory candidate limit must be between 1 and 1000")
    epoch = store.read_epoch()
    files = _project_memory_files(store.root)
    records = [store.get("memory", file.stem, verify_sources=False) for file in files[:max_records]]
    store.require_read_epoch(epoch)
    return {"records": records, "complete": len(files) <= max_records,
            "scanned_records": len(records), "total_records": len(files)}
