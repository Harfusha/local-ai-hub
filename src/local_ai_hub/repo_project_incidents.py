"""Canonical Git-backed project incidents and verified fixes.

Git is the authoritative owner of resolved operational incidents, signature
hashes, root causes, and verified fixes across developer nodes. Local attempts
and raw execution command outputs remain private in SQLite.
"""
from __future__ import annotations

import hashlib
import math
import re
import stat
from collections.abc import Mapping
from itertools import islice
from pathlib import Path
from typing import Any

from .evidence import _evidence_path_under_root
from .repo_knowledge import RepoKnowledgeStore, _identifier, _text, validate_knowledge_file
from .repo_knowledge_privacy import contains_private_project_data
from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError

_ALLOWED_OPERATION_CLASSES = {"agent", "command", "tool", "mcp", "verification"}
_MAX_PROJECT_INCIDENT_RECORDS = 10000
INCIDENT_PREVIEW_LIMIT = 25
_VAGUE_VERIFIED_FIXES = {
    "resolved", "resolved by operator", "manual fix applied",
    "operator cleared unresolved incidents", "operator manual resolve",
}


def canonical_project_operation_class(value: Any) -> str:
    """Keep project records in the bounded operation taxonomy."""
    normalized = str(value or "command").strip().casefold()
    return normalized if normalized in _ALLOWED_OPERATION_CLASSES else "tool"


def _reject(message: str = "Invalid canonical project incident") -> RepoPlanValidationError:
    return RepoPlanValidationError(message)


def _safe_relative_path(value: Any) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= 512
        and not any(char in value for char in ("\\", ":"))
        and all(part not in {"", ".", ".."} and part.casefold() != ".git"
                for part in value.split("/"))
        and all(char.isprintable() for char in value)
    )


def validate_project_incident_payload(record: Mapping[str, Any]) -> None:
    """Validate canonical project incident envelope and payload."""
    payload = record.get("payload")
    if (
        not isinstance(payload, dict)
        or not {"incident_id", "operation_class", "error_class", "signature_hash", "resolved"} <= set(payload)
        or set(payload) - {
            "incident_id", "operation_class", "error_class", "signature_hash",
            "resolved", "redacted_message", "root_cause", "verified_fix",
            "confidence", "affected_paths", "state_revision", "created_at", "updated_at", "ignored", "expires_at",
        }
        or not _identifier(payload["incident_id"])
        or record.get("id") != payload["incident_id"]
        or payload["operation_class"] not in _ALLOWED_OPERATION_CLASSES
        or not _text(payload["error_class"], 128)
        or not re.fullmatch(r"[0-9a-f]{16,64}", str(payload["signature_hash"]))
        or not isinstance(payload["resolved"], bool)
        or ("ignored" in payload and not isinstance(payload["ignored"], bool))
        or not isinstance(record.get("provenance"), dict)
        or not isinstance(record.get("evidence"), list)
        or not isinstance(record.get("relations"), list)
    ):
        raise _reject()

    if contains_private_project_data(payload):
        raise _reject("Project incident contains private session, receipt, or credential data")

    # Redacted message must not contain secrets or raw exception dumps
    redacted_message = payload.get("redacted_message", "")
    if redacted_message and not _text(redacted_message, 1500):
        raise _reject("Invalid redacted_message length or format")

    root_cause = payload.get("root_cause", "")
    if root_cause and not _text(root_cause, 1500):
        raise _reject("Invalid root_cause length or format")

    verified_fix = payload.get("verified_fix", "")
    if payload["resolved"] and not (verified_fix and _text(verified_fix, 1500)):
        raise _reject("Resolved incident requires a concrete verified_fix description")
    if verified_fix and " ".join(str(verified_fix).split()).casefold() in _VAGUE_VERIFIED_FIXES:
        raise _reject("verified_fix must describe the actual fix, not a resolution placeholder")

    confidence = payload.get("confidence", 1.0)
    if not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
        raise _reject("Incident confidence must be finite and between 0.0 and 1.0")
    if "state_revision" in payload and not _text(payload["state_revision"], 256):
        raise _reject("Incident state_revision must be a bounded non-empty string")
    for field in ("created_at", "updated_at", "expires_at"):
        value = payload.get(field)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0
        ):
            raise _reject(f"Incident {field} must be a finite non-negative timestamp")

    affected_paths = payload.get("affected_paths", [])
    if not isinstance(affected_paths, list) or len(affected_paths) > 64:
        raise _reject("Invalid affected_paths in incident")
    if not all(_safe_relative_path(path) for path in affected_paths):
        raise _reject("Invalid path in incident affected_paths")


def build_project_incident_record(
    store: RepoKnowledgeStore,
    incident_data: Mapping[str, Any],
    *,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a canonical project incident record."""
    incident_id = str(incident_data.get("incident_id", "")).strip()
    if not _identifier(incident_id):
        h = hashlib.sha256(str(incident_data.get("signature_hash", "")).encode()).hexdigest()[:16]
        incident_id = f"inc-{h}"

    resolved = incident_data.get("resolved", False)
    if not isinstance(resolved, bool):
        raise _reject("Incident resolved flag must be a boolean")

    manifest, _ = store.manifest()
    payload: dict[str, Any] = {
        "incident_id": incident_id,
        "operation_class": canonical_project_operation_class(incident_data.get("operation_class", "agent")),
        "error_class": str(incident_data.get("error_class", "RuntimeError")),
        "signature_hash": str(incident_data.get("signature_hash", "")),
        "resolved": resolved,
        "ignored": incident_data.get("ignored", False),
        "redacted_message": str(incident_data.get("redacted_message", "") or ""),
        "root_cause": str(incident_data.get("root_cause", "") or ""),
        "verified_fix": str(incident_data.get("verified_fix", "") or ""),
        "confidence": float(incident_data.get("confidence", 1.0)),
        "affected_paths": sorted(set(incident_data.get("affected_paths") or [])),
    }
    if incident_data.get("state_revision"):
        payload["state_revision"] = str(incident_data["state_revision"])
    for field in ("created_at", "updated_at", "expires_at"):
        if incident_data.get(field) is not None:
            payload[field] = incident_data[field]

    record = {
        "schema_version": 1,
        "project_id": manifest["project_id"],
        "kind": "incident",
        "id": incident_id,
        "payload": payload,
        "provenance": provenance or {"origin_kind": "manual"},
        "evidence": [],
        "relations": [],
    }
    validate_project_incident_payload(record)
    return record


def incident_file_path(repo_root: Path | str, incident_id: str) -> Path:
    """Return filesystem path for canonical project incident file."""
    if not _identifier(incident_id):
        raise _reject("Invalid incident identifier")
    return Path(repo_root) / ".local-ai-hub" / "agent-os" / "incidents" / f"{incident_id}.json"


def load_project_incident(repo_root: Path | str, incident_id: str) -> dict[str, Any]:
    """Load canonical project incident from disk and validate schema."""
    path = incident_file_path(repo_root, incident_id)
    if not path.is_file():
        raise FileNotFoundError(f"Canonical project incident '{incident_id}' not found at {path}")
    data = path.read_bytes()
    rel_path = f".local-ai-hub/agent-os/incidents/{incident_id}.json"
    record = validate_knowledge_file(rel_path, data)
    return record


def list_project_incidents(repo_root: Path | str, *, resolved_only: bool = False) -> list[dict[str, Any]]:
    """Enumerate canonical incidents; reject an incomplete or unsafe inventory."""
    inc_dir = Path(repo_root) / ".local-ai-hub" / "agent-os" / "incidents"
    if inc_dir.is_symlink() or getattr(inc_dir, "is_junction", lambda: False)():
        raise _reject("Canonical incident directory cannot be a link")
    if not inc_dir.is_dir():
        if inc_dir.exists():
            raise _reject("Canonical incident directory is unavailable")
        return []
    entries = list(islice(inc_dir.iterdir(), _MAX_PROJECT_INCIDENT_RECORDS + 1))
    if len(entries) > _MAX_PROJECT_INCIDENT_RECORDS:
        raise _reject("Canonical incident inventory exceeds the record limit")
    records = []
    for file in sorted(entry for entry in entries if entry.suffix == ".json"):
        if file.is_symlink() or getattr(file, "is_junction", lambda: False)() or not file.is_file():
            raise _reject("Canonical incident record is unavailable")
        inc_id = file.stem
        if not _identifier(inc_id):
            raise _reject("Canonical incident filename has an invalid identifier")
        rec = load_project_incident(repo_root, inc_id)
        if not resolved_only or rec.get("payload", {}).get("resolved") is True:
            records.append(rec)
    return records


def preview_project_incidents(repo_root: Path | str, *, limit: int = INCIDENT_PREVIEW_LIMIT) -> dict[str, Any]:
    """Bounded, unordered metadata sample; existing canonical inventory remains separate."""
    if not isinstance(repo_root, (str, Path)):
        raise _reject("Invalid incident preview scope")
    root = Path(repo_root)
    if type(limit) is not int or limit != INCIDENT_PREVIEW_LIMIT or not root.is_absolute():
        raise _reject("Invalid incident preview scope")
    store = RepoKnowledgeStore(root, read_only=True)
    if str(store.root) != str(root):
        raise RepoPlanConflictError("Incident preview repository identity changed")
    epoch = store.read_epoch()
    manifest_rel = ".local-ai-hub/project.json"
    manifest_path = root / manifest_rel
    if _evidence_path_under_root(str(root), manifest_rel, strict=False) != manifest_path:
        raise _reject("Incident preview project manifest is unsafe")
    try:
        manifest, manifest_revision = store.manifest()
    except FileNotFoundError:
        store.require_read_epoch(epoch)
        if (manifest_path.exists()
                or _evidence_path_under_root(str(root), manifest_rel, strict=False) != manifest_path):
            raise RepoPlanConflictError("Incident preview project manifest changed")
        return {"success": True, "scope": "repository", "root": str(root), "project_id": None,
                "state": "not_initialized", "limit": limit, "checked_entries": 0,
                "returned_count": 0, "invalid_count": 0, "capped": False,
                "complete": False, "incidents": []}

    relative_dir = ".local-ai-hub/agent-os/incidents"
    directory = root / relative_dir

    def directory_identity() -> tuple[int, int, int, int] | None:
        if _evidence_path_under_root(str(root), relative_dir, strict=False) != directory:
            raise _reject("Incident preview directory is unsafe")
        try:
            observed = directory.stat()
        except FileNotFoundError:
            return None
        if not stat.S_ISDIR(observed.st_mode):
            raise _reject("Incident preview directory is unavailable")
        return observed.st_dev, observed.st_ino, observed.st_mtime_ns, observed.st_ctime_ns

    before = directory_identity()
    # Read no more than one bounded directory sample plus one lookahead.
    # Sorting only the observed subset is for presentation, not newest/order coverage.
    entries = list(islice(directory.iterdir(), limit + 1)) if before is not None else []
    capped = len(entries) > limit
    selected = sorted(entries[:limit], key=lambda item: item.name)
    rows: list[dict[str, Any]] = []
    invalid = 0
    for entry in selected:
        if entry.suffix != ".json" or not _identifier(entry.stem):
            invalid += 1
            continue
        try:
            record = store.get("incident", entry.stem, verify_sources=False)["record"]
            if record["id"] != entry.stem or record["project_id"] != manifest["project_id"]:
                raise _reject("Incident belongs to a different project")
            payload = record["payload"]
            rows.append({"incident_id": record["id"], "project_id": record["project_id"],
                         "operation_class": payload["operation_class"], "error_class": payload["error_class"],
                         "resolved": payload["resolved"], "ignored": payload.get("ignored", False),
                         "updated_at": payload.get("updated_at")})
        except (OSError, RepoPlanValidationError):
            invalid += 1
    if (directory_identity() != before or store.manifest()[1] != manifest_revision):
        raise RepoPlanConflictError("Incident preview changed during read")
    store.require_read_epoch(epoch)
    return {"success": True, "scope": "repository", "root": str(root),
            "project_id": manifest["project_id"], "state": "available", "limit": limit,
            "checked_entries": len(selected), "returned_count": len(rows),
            "invalid_count": invalid, "capped": capped, "complete": not capped and invalid == 0,
            "incidents": rows}


def find_project_incidents(
    repo_root: Path | str, *, query: str = "", affected_paths: list[str] | tuple[str, ...] = (),
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Find canonical project incidents by bounded text and changed-path matches."""
    store = RepoKnowledgeStore(repo_root)
    manifest, _ = store.manifest()
    query_tokens = set(re.findall(r"[a-z0-9]+", query.casefold().replace("_", " "))) - {
        "test", "tests", "pytest", "python", "command", "run", "error", "failed",
    }
    changed = {str(path).replace("\\", "/").casefold() for path in affected_paths}
    ranked = []
    for record in list_project_incidents(repo_root):
        if record.get("project_id") != manifest.get("project_id"):
            continue
        payload = record.get("payload", {})
        searchable = " ".join(str(payload.get(field, "")) for field in (
            "error_class", "redacted_message", "root_cause", "verified_fix",
        )).casefold().replace("_", " ")
        shared_terms = query_tokens & set(re.findall(r"[a-z0-9]+", searchable))
        path_match = bool(changed.intersection(
            str(path).replace("\\", "/").casefold() for path in payload.get("affected_paths", [])
        ))
        query_match = bool(shared_terms)
        if (query_tokens or changed) and not (query_match or path_match):
            continue
        ranked.append((len(shared_terms) + int(path_match), str(record.get("id", "")), record))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    return [record for _, _, record in ranked[:max(1, min(100, limit))]]
