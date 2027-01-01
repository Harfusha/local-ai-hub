"""Small append-only store for explicitly authorized training examples.

Callers must establish source/content authorization before creating a capture
scope. This module fails closed when that scope does not bind the source.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Any, Mapping


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SENSITIVE = (
    re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA|AIPA)[A-Z0-9]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", re.I),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b(?:ghp|gho)_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bbearer\s+[A-Za-z0-9._~+/-]{20,}", re.I),
    re.compile(r"(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|aws[_-]?secret[_-]?access[_-]?key|client[_-]?secret|refresh[_-]?token)\s*[:=]\s*[^\s,;]+", re.I),
    re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----", re.I),
    re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b"),
)
_STATUSES = ("raw", "normalized", "candidate", "approved", "rejected", "train", "verification")
_TRANSITIONS = {"raw": {"normalized", "rejected"}, "normalized": {"candidate", "rejected"},
                "candidate": {"approved", "rejected"}, "approved": {"train", "verification", "rejected"}}
_LOCK = threading.Lock()


@dataclass(frozen=True)
class CaptureAuthorization:
    """Caller attestation bound to an opaque scope and verified source IDs."""

    scope_id: str
    task_types: frozenset[str]
    source_ids: frozenset[str]


def _safe(value: Any) -> bool:
    if isinstance(value, str):
        return len(value) <= 16_384 and all(ord(ch) >= 32 or ch in "\n\t" for ch in value) and not any(p.search(value) for p in _SENSITIVE)
    if isinstance(value, Mapping):
        return all(isinstance(k, str) and _safe(k) and _safe(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return len(value) <= 512 and all(_safe(item) for item in value)
    return value is None or type(value) in (bool, int) or type(value) is float and math.isfinite(value)


def capture_payload_is_safe(value: Any) -> bool:
    """Return whether a local training payload passes size, secret, and PII guards."""
    return _safe(value)


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _safe_store_path(path: Path) -> bool:
    """Reject symlink/junction components and non-regular existing store files."""
    if not path.is_absolute():
        return False
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & reparse:
            return False
        if current == path and not stat.S_ISREG(info.st_mode):
            return False
    return True


class TrainingCaptureStore:
    """Persist deduplicated observations and append-only review state changes."""

    def __init__(self, path: str | Path, *, enabled: bool = False) -> None:
        self.path = Path(path)
        self.enabled = enabled is True

    def record(
        self,
        *,
        authorization: CaptureAuthorization | None,
        task_type: str,
        relevant_input: Mapping[str, Any],
        allowed_options: Any,
        result: Any,
        contract_version: str,
        model_version: str,
        source_id: str,
        source_sha256: str,
        group_id: str,
        repair: Any = None,
        feedback: Any = None,
        provenance: Mapping[str, Any] | None = None,
    ) -> str | None:
        if (not self.enabled or not isinstance(authorization, CaptureAuthorization)
                or not authorization.scope_id or not _safe(authorization.scope_id)
                or task_type not in authorization.task_types
                or source_id not in authorization.source_ids or not isinstance(source_sha256, str)
                or not _SHA256.fullmatch(source_sha256)):
            return None
        if not _safe_store_path(self.path):
            return None
        payload = {
            "schema_version": 1, "scope_id": authorization.scope_id, "task_type": task_type,
            "input": dict(relevant_input), "allowed_options": allowed_options, "result": result,
            "repair": repair, "feedback": feedback, "contract_version": contract_version,
            "model_version": model_version, "source_id": source_id, "source_sha256": source_sha256,
            "group_id": group_id, "provenance": dict(provenance or {}),
        }
        if not all(isinstance(value, str) and value for value in (task_type, contract_version, model_version, source_id, group_id)) or not _safe(payload):
            return None
        identity = hashlib.sha256(_canonical(payload)).hexdigest()
        event = {"event": "example", "sample_id": identity, "status": "raw", "timestamp": time.time(), **payload}
        line = _canonical(event) + b"\n"
        if len(line) > 131_072:
            return None
        with _LOCK:
            if not _safe_store_path(self.path):
                return None
            seen = set()
            deleted = set()
            if self.path.is_file():
                try:
                    with self.path.open("r", encoding="utf-8") as stream:
                        for raw in stream:
                            try:
                                item = json.loads(raw)
                            except (json.JSONDecodeError, UnicodeDecodeError):
                                return None
                            if not isinstance(item, dict):
                                return None
                            if item.get("event") == "example":
                                seen.add(item.get("sample_id"))
                            elif item.get("event") == "deleted":
                                deleted.add(item.get("sample_id"))
                except OSError:
                    return None
            if identity in seen or identity in deleted:
                return None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if not _safe_store_path(self.path):
                    return None
                descriptor = os.open(self.path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
                try:
                    offset = 0
                    while offset < len(line):
                        offset += os.write(descriptor, line[offset:])
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            except OSError:
                return None
        return identity

    def delete(self, sample_id: str) -> bool:
        """Remove an example and its status events; retain only an ID tombstone."""
        if not self.enabled or not isinstance(sample_id, str) or not _SHA256.fullmatch(sample_id):
            return False
        with _LOCK:
            if not _safe_store_path(self.path):
                return False
            try:
                records = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
                if any(not isinstance(row, dict) for row in records):
                    return False
                if not any(row.get("event") == "example" and row.get("sample_id") == sample_id for row in records):
                    return False
                kept = [row for row in records if row.get("sample_id") != sample_id]
                kept.append({"event": "deleted", "sample_id": sample_id, "timestamp": time.time()})
                temporary = self.path.with_name(self.path.name + ".tmp")
                if not _safe_store_path(temporary):
                    return False
                with temporary.open("wb") as stream:
                    for row in kept:
                        stream.write(_canonical(row) + b"\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                if not _safe_store_path(self.path) or not _safe_store_path(temporary):
                    temporary.unlink(missing_ok=True)
                    return False
                os.replace(temporary, self.path)
                return True
            except (OSError, ValueError, json.JSONDecodeError):
                return False

    def set_status(self, sample_id: str, status: str, *, reviewer: str, reason: str = "") -> bool:
        """Append a status event; reject unknown IDs and unsafe review text."""
        if (not self.enabled or not isinstance(sample_id, str) or not _SHA256.fullmatch(sample_id)
                or status not in _STATUSES or not isinstance(reviewer, str) or not reviewer
                or not isinstance(reason, str) or not _safe(reviewer) or not _safe(reason)):
            return False
        with _LOCK:
            if not _safe_store_path(self.path):
                return False
            try:
                records = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
                if any(not isinstance(row, dict) for row in records):
                    return False
                if not any(row.get("event") == "example" and row.get("sample_id") == sample_id for row in records):
                    return False
                latest = next((row["status"] for row in reversed(records) if row.get("sample_id") == sample_id), "raw")
                if status not in _TRANSITIONS.get(latest, set()):
                    return False
                event = {"event": "status", "sample_id": sample_id, "status": status,
                         "reviewer": reviewer, "reason": reason, "timestamp": time.time()}
                with self.path.open("ab") as stream:
                    stream.write(_canonical(event) + b"\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                return True
            except (OSError, ValueError, json.JSONDecodeError):
                return False

