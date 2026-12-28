"""Preview and publish portable Git attributes for an existing project."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Callable
from typing import Any
from pathlib import Path

from .repo_knowledge import (
    RepoKnowledgeStore, _MANIFEST, _PROJECT_ATTRIBUTES, _PROJECT_ATTRIBUTES_DATA,
    _require_portable_project_attributes, _require_safe_project_attributes,
)
from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError

_LIMIT = 16 * 1024
_APPEND = b"\n# Local AI Hub portable metadata\n" + _PROJECT_ATTRIBUTES_DATA


def _sha(data: bytes | None) -> str:
    return "" if data is None else hashlib.sha256(data).hexdigest()


def _read_attributes(root: Path) -> bytes | None:
    parent = root / ".local-ai-hub"
    path = root / _PROJECT_ATTRIBUTES
    for part in (parent, path):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise RepoPlanValidationError("Project attributes cannot use links or junctions")
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(before.st_mode) or before.st_size > _LIMIT + len(_APPEND):
        raise RepoPlanValidationError("Project attributes must be a bounded regular file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        data = stream.read(_LIMIT + len(_APPEND) + 1)
        after = os.fstat(stream.fileno())
    current = path.lstat()
    def identity(s: os.stat_result) -> tuple[int, int, int, int]:
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns
    if not (identity(before) == identity(opened) == identity(after) == identity(current)):
        raise RepoPlanConflictError("Project attributes changed while reading")
    if len(data) > _LIMIT + len(_APPEND):
        raise RepoPlanValidationError("Project attributes exceed the size limit")
    return data


def validate_attributes_candidate(data: bytes, expected: str) -> None:
    if data == _PROJECT_ATTRIBUTES_DATA and expected in ("", _sha(data)):
        return
    if not data.endswith(_APPEND):
        raise RepoPlanValidationError("Invalid portable attributes candidate")
    original = data[:-len(_APPEND)]
    if len(original) > _LIMIT or _sha(original) != expected or b"\0" in original:
        raise RepoPlanValidationError("Portable attributes do not preserve the reviewed original")
    try:
        original.decode("utf-8")
    except UnicodeError as exc:
        raise RepoPlanValidationError("Project attributes must be UTF-8") from exc


def prepare_portability(store: RepoKnowledgeStore, expected: str | None = None) -> dict[str, Any]:
    if not (store.root / ".git").exists():
        raise RepoPlanValidationError("Portable attributes require a Git checkout")
    _require_safe_project_attributes(store.root)
    manifest, manifest_revision = store.manifest()
    raw_manifest, raw_revision = store._read_raw(_MANIFEST)
    if raw_revision != manifest_revision:
        raise RepoPlanConflictError("Project manifest changed during preview")
    current = _read_attributes(store.root)
    current_revision = _sha(current)
    if expected is not None and expected != current_revision:
        # Reconstruct the original preview after a successful idempotent save.
        if expected == "" and current == _PROJECT_ATTRIBUTES_DATA:
            original = None
        elif current is not None and current.endswith(_APPEND):
            original = current[:-len(_APPEND)]
        else:
            raise RepoPlanConflictError("Project attributes changed since preview")
        if _sha(original) != expected:
            raise RepoPlanConflictError("Project attributes changed since preview")
    else:
        original = current
    if expected is None and (current == _PROJECT_ATTRIBUTES_DATA or
                             current is not None and current.endswith(_APPEND)):
        _require_portable_project_attributes(store.root)
        return {"status": "already_portable", "path": _PROJECT_ATTRIBUTES,
                "attribute_revision": current_revision}
    if original is not None and (len(original) > _LIMIT or original.endswith(_APPEND)):
        raise RepoPlanValidationError("Project attributes cannot be extended automatically")
    candidate = _PROJECT_ATTRIBUTES_DATA if original is None else original + _APPEND
    revision = _sha(original)
    validate_attributes_candidate(candidate, revision)
    candidate_revision = _sha(candidate)
    digest = hashlib.sha256(
        f"{manifest['project_id']}:{manifest_revision}:{revision}:{candidate_revision}".encode()
    ).hexdigest()
    return {
        "status": "review_required", "path": _PROJECT_ATTRIBUTES, "attribute_revision": revision,
        "candidate_revision": candidate_revision, "preview_digest": digest,
        "append": (_PROJECT_ATTRIBUTES_DATA if original is None else _APPEND).decode(),
        "_manifest": raw_manifest, "_manifest_revision": manifest_revision, "_candidate": candidate,
    }


def preview_portability(store: RepoKnowledgeStore) -> dict[str, Any]:
    result = prepare_portability(store)
    return {"success": True, **{key: value for key, value in result.items() if not key.startswith("_")}}


def save_portability(
    store: RepoKnowledgeStore, *, expected: str, preview_digest: str, operation_id: str,
    authorize_write: Callable[[], bool],
) -> dict[str, Any]:
    if not callable(authorize_write) or authorize_write() is not True:
        raise RepoPlanConflictError("Project attributes write is not authorized")
    if not isinstance(operation_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", operation_id):
        raise RepoPlanValidationError("Invalid project attributes operation ID")
    if not isinstance(expected, str) or not re.fullmatch(r"(?:[0-9a-f]{64})?", expected):
        raise RepoPlanValidationError("Invalid project attributes revision")
    result = prepare_portability(store, expected)
    if result.get("preview_digest") != preview_digest:
        raise RepoPlanConflictError("Portable attributes preview changed")
    saved = store.storage.save_project_attributes(
        result["_manifest"], result["_manifest_revision"], result["_candidate"], expected,
        owner="local-operator", idempotency_key=operation_id, lease_check_fn=authorize_write,
    )
    try:
        _require_portable_project_attributes(store.root)
    except RepoPlanValidationError as exc:
        return {**saved, "success": False, "mutation_applied": True,
                "status": "attributes_shadowed", "error": str(exc)}
    return {**saved, "attribute_revision": result["candidate_revision"]}
