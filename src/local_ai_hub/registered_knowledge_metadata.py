"""Bounded declaration metadata for one exact authorized knowledge checkout."""
from __future__ import annotations

import stat
from itertools import islice
from pathlib import Path
from typing import Any

from .business_logic_record_pages import OVERVIEW_KINDS, is_business_record
from .evidence import _evidence_path_under_root
from .repo_knowledge import RepoKnowledgeStore, _DIR, _KINDS, _MANIFEST, _identifier
from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError

RECORD_LIMIT = 12
KIND_LIMIT = 2


def preview_knowledge_metadata(repo_root: str) -> dict[str, Any]:
    """Only verified declaration envelope metadata, not content, evidence freshness or RAG."""
    if not isinstance(repo_root, str) or not Path(repo_root).is_absolute():
        raise RepoPlanValidationError("Invalid knowledge metadata scope")
    root = Path(repo_root)
    store = RepoKnowledgeStore(root, read_only=True)
    if str(store.root) != repo_root:
        raise RepoPlanConflictError("Knowledge metadata repository changed")
    epoch = store.read_epoch()
    manifest_path = root / _MANIFEST
    if _evidence_path_under_root(repo_root, _MANIFEST, strict=False) != manifest_path:
        raise RepoPlanValidationError("Knowledge metadata manifest is unsafe")
    base = {"success": True, "scope": "declared_knowledge_metadata", "root": repo_root,
            "record_limit": RECORD_LIMIT, "kind_limit": KIND_LIMIT}
    try:
        manifest, revision = store.manifest()
    except FileNotFoundError:
        store.require_read_epoch(epoch)
        if (manifest_path.exists() or _evidence_path_under_root(repo_root, _MANIFEST, strict=False) != manifest_path):
            raise RepoPlanConflictError("Knowledge metadata manifest changed")
        return {**base, "project_id": None, "mode": None, "state": "not_initialized",
                "checked_records": 0, "invalid_records": 0, "complete": False, "kinds": [],
                "business_declaration_sample": None}

    def directory_identity(directory: Path, relative: str) -> tuple[str, tuple[int, int, int, int] | None]:
        if _evidence_path_under_root(repo_root, relative, strict=False) != directory:
            return "unknown", None
        try:
            observed = directory.stat()
        except FileNotFoundError:
            return "missing", None
        except OSError:
            return "unknown", None
        if not stat.S_ISDIR(observed.st_mode):
            return "unknown", None
        return "available", (observed.st_dev, observed.st_ino, observed.st_mtime_ns, observed.st_ctime_ns)

    samples: dict[str, list[Path]] = {}
    identities: dict[str, tuple[str, tuple[int, int, int, int] | None]] = {}
    kinds: dict[str, dict[str, Any]] = {}
    for kind, name in _KINDS.items():
        relative = f"{_DIR}/{name}"
        directory = root / relative
        before = directory_identity(directory, relative)
        identities[kind] = before
        entries: list[Path] = []
        unavailable = False
        if before[0] == "available":
            try:
                entries = list(islice(directory.iterdir(), KIND_LIMIT + 1))
            except OSError:
                unavailable = True
        samples[kind] = sorted(entries[:KIND_LIMIT], key=lambda entry: entry.name)
        kinds[kind] = {"kind": kind, "state": "unknown" if unavailable else before[0],
                       "checked": 0, "invalid": 0, "capped": len(entries) > KIND_LIMIT,
                       "deferred": False, "records": []}
    remaining = RECORD_LIMIT
    business_records = 0
    review_markers_recorded = 0
    for offset in range(KIND_LIMIT):
        for kind in _KINDS:
            entries = samples[kind]
            group = kinds[kind]
            if offset >= len(entries):
                continue
            if remaining == 0:
                group["deferred"] = True
                continue
            remaining -= 1
            group["checked"] += 1
            entry = entries[offset]
            if entry.suffix != ".json" or not _identifier(entry.stem):
                group["invalid"] += 1
                continue
            try:
                record = store.get(kind, entry.stem, verify_sources=False)["record"]
                if (record["id"] != entry.stem or record["kind"] != kind
                        or record["project_id"] != manifest["project_id"]
                        or record["payload"]["layer"] not in {"intended", "observed", "interpretation"}):
                    raise RepoPlanValidationError("Foreign declaration metadata")
                group["records"].append({"record_id": record["id"], "layer": record["payload"]["layer"]})
                if is_business_record(record):
                    business_records += 1
                    provenance = record.get("provenance", {})
                    if isinstance(provenance, dict) and (provenance.get("origin_kind") == "human_review"
                            or bool(provenance.get("review_ref"))):
                        review_markers_recorded += 1
            except (OSError, KeyError, TypeError, RepoPlanValidationError):
                group["invalid"] += 1

    for kind, name in _KINDS.items():
        relative = f"{_DIR}/{name}"
        if directory_identity(root / relative, relative) != identities[kind]:
            raise RepoPlanConflictError("Knowledge metadata directory changed during read")
        group = kinds[kind]
        group["complete"] = (group["state"] != "unknown" and not group["capped"]
                             and not group["deferred"] and group["invalid"] == 0)
    if store.manifest()[1] != revision:
        raise RepoPlanConflictError("Knowledge metadata manifest changed during read")
    store.require_read_epoch(epoch)
    return {**base, "project_id": manifest["project_id"], "mode": manifest["mode"], "state": "available",
            "checked_records": RECORD_LIMIT - remaining, "invalid_records": sum(row["invalid"] for row in kinds.values()),
            "complete": all(row["complete"] for row in kinds.values()), "kinds": list(kinds.values()),
            # This is only declaration envelope metadata from the same
            # bounded sample. A review marker does not establish freshness.
            "business_declaration_sample": {
                "records": business_records, "review_markers_recorded": review_markers_recorded,
                "complete": all(kind in kinds and kinds[kind]["complete"] for kind in OVERVIEW_KINDS),
            }}
