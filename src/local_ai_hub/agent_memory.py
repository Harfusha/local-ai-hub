from __future__ import annotations

from .json_utils import dumps as json_dumps

import hashlib
import heapq
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Collection, Iterator, Mapping

from .agent_events import AgentEvent, AgentStateStore
from .agent_identity import AgentScope, MemoryKind, MemoryStatus
from .sqlite_support import connect_sqlite, retry_busy, write_transaction

_RETIRED_TENANT_IDENTITY_FIELDS = frozenset({"tenant", "tenant_id", "tenant_key", "tenant_scope"})

try:
    import numpy as np
    _NUMPY_AVAILABLE = True
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]
    _NUMPY_AVAILABLE = False

_logger = logging.getLogger(__name__)
_MAX_GRAPH_EDGES = 1000
_CANONICAL_PROJECT_MEMORY_KINDS = ("fact", "decision", "convention", "gotcha", "playbook")
_CANONICAL_PROJECT_MEMORY_STATUSES = ("active", "confirmed", "stale", "quarantined", "superseded")

_TASK_MEMORY_QUERY: ContextVar[tuple[Any, tuple[str, str], frozenset[str]] | None] = ContextVar(
    "agent_task_memory_query", default=None,
)
_GOAL_STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "is", "it", "of", "on", "or", "the", "this", "to", "with", "fix",
    "change", "implement", "improve", "update", "task", "goal", "feature",
    "a", "ale", "do", "je", "na", "pro", "se", "to", "v", "ve", "z", "ze",
    "oprav", "upravit", "implementuj", "změň",
})


def _goal_words(value: str, *, max_words: int | None = 24) -> frozenset[str]:
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    words = re.findall(r"[^\W_]+", value.casefold(), flags=re.UNICODE)
    words = [word for word in words if len(word) >= 2 and word not in _GOAL_STOP_WORDS]
    # An English plural is also a useful match for singular task keywords.
    selected = words if max_words is None else words[:max_words]
    expanded = [part for word in selected for part in (word, word[:-1] if len(word) > 4 and word.endswith("s") else word)]
    return frozenset(expanded)


def _task_memory_relevance(kind: str, scope: str, scope_id: str, key: str, value: str | None,
                           terms: frozenset[str], task_id: str) -> int:
    base_score = 400 if scope == AgentScope.TASK.value and scope_id == task_id else 1 if kind == "convention" else 0
    try:
        decoded = json.loads(value) if value else ""
    except (TypeError, ValueError):
        return base_score
    text = decoded if isinstance(decoded, str) else json_dumps(decoded, ensure_ascii=False)
    return base_score + 10 * len(terms.intersection(_goal_words(f"{key} {text}", max_words=None)))


class ApprovalRequiredError(PermissionError):
    """Raised when an unapproved promotion is attempted (e.g. global scope without user approval)."""


def _memory_event_stream_id(scope: AgentScope, scope_id: str | None, key: str) -> str:
    parts = (scope.value, scope_id or "", key)
    return "memory:" + "".join(f"{len(part)}:{part}" for part in parts)




def _normalise_scope_root(value: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.normpath(str(value).replace("\\", "/")))).replace("\\", "/")


def _canonical_relation_root(root: str) -> str:
    if not isinstance(root, str) or not root or root != root.strip() or "\x00" in root or not os.path.isabs(root):
        raise ValueError("relation root must be a canonical absolute path")
    return _normalise_scope_root(root)


def _canonical_relation_repository_id(repository_id: str) -> str:
    if not isinstance(repository_id, str) or not repository_id or repository_id != repository_id.strip() or "\x00" in repository_id:
        raise ValueError("relation repository_id must be a canonical non-empty string")
    return repository_id


def _relation_event_stream_id(repository_id: str, root: str, source: str, target: str) -> str:
    return "relation:" + "".join(f"{len(part)}:{part}" for part in (repository_id, root, source, target))


def _memory_deletion_event(con: Any, *, record_id: str) -> AgentEvent | None:
    rows = con.execute(
        """
        SELECT stream_id, seq, event_id, kind, payload, idempotency_key,
               correlation_id, actor, created_at
        FROM agent_events
        WHERE kind = 'memory.deleted' AND idempotency_key = ?
        """,
        (f"deleted_{record_id}",),
    ).fetchall()
    for row in rows:
        event = AgentEvent.from_row(row)
        if str(event.payload.get("record_id", "")) != record_id:
            raise ValueError("memory deletion idempotency key collision")
        return event
    return None


def _memory_matches_request_scope(
    *, scope: Any, scope_id: str, provenance: Mapping[str, Any] | None,
    root: str, task_id: str, session_id: str = "", clone_id: str = "",
    worktree_id: str = "", branch: str = "",
) -> bool:
    if not isinstance(scope, AgentScope) or not isinstance(provenance, Mapping):
        return False
    if "tenant" in provenance or "tenant_key" in provenance:
        raise ValueError("retired memory identity field requires offline conversion")
    if scope is AgentScope.GLOBAL:
        return True
    record_root = provenance.get("root", "")
    if not isinstance(root, str) or not isinstance(record_root, str):
        return False
    if scope is AgentScope.REPOSITORY:
        return bool(root and record_root) and _normalise_scope_root(root) == _normalise_scope_root(record_root)
    identity = {
        AgentScope.TASK: task_id, AgentScope.SESSION: session_id,
        AgentScope.CLONE: clone_id, AgentScope.WORKTREE: worktree_id, AgentScope.BRANCH: branch,
    }.get(scope)
    if not isinstance(identity, str) or not identity or scope_id != identity:
        return False
    if scope is not AgentScope.SESSION and not (root and record_root):
        return False
    return _normalise_scope_root(root) == _normalise_scope_root(record_root)



def _memory_conflict_context_matches(left: MemoryRecord, right: MemoryRecord) -> bool:
    """Keep contradiction detection inside the same identity context."""
    left_scope = left.scope.value if hasattr(left.scope, "value") else str(left.scope)
    right_scope = right.scope.value if hasattr(right.scope, "value") else str(right.scope)
    if left_scope != right_scope or left.scope_id != right.scope_id:
        return False
    left_provenance = left.provenance or {}
    right_provenance = right.provenance or {}
    left_root = str(left_provenance.get("root") or "")
    right_root = str(right_provenance.get("root") or "")
    if bool(left_root) != bool(right_root):
        return False
    if left_root and _normalise_scope_root(left_root) != _normalise_scope_root(right_root):
        return False
    for identity_key in ("repository_id", "task_id", "session_id", "clone_id", "worktree_id", "branch"):
        left_value = str(left_provenance.get(identity_key) or "")
        right_value = str(right_provenance.get(identity_key) or "")
        if bool(left_value) != bool(right_value) or (left_value and left_value != right_value):
            return False
    return True


_CONTEXT_ROOT_VALUE_SQL = (
    "json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.root')"
)
_CONTEXT_ROOT_SQL = (
    "canonical_scope_root(json_extract("
    "CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.root'))"
)
_RELATION_ROOT_SQL = "json_extract(CASE WHEN json_valid(metadata) THEN metadata ELSE '{}' END, '$.root')"
_MEMORY_PRIVATE_FIELD_PARTS = {"content", "output", "prompt", "raw", "source", "text", "transcript"}
_MEMORY_SECRET_FIELD_PARTS = {"authorization", "credential", "password", "secret", "token"}
_MEMORY_SECRET_FIELD_NAMES = {
    "access_key", "access_token", "api_key", "authorization", "client_secret",
    "credential", "password", "private_key", "refresh_token", "secret", "token",
}
_MEMORY_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|secret|authorization|credential)\s*([=:])\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_MEMORY_PROMPT_SOURCE_RE = re.compile(
    r"(?is)\b(prompt|source(?:\s+text)?|raw[_ -]?(?:source|text)|transcript)\s*([=:])\s*.*$"
)
_MEMORY_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_MEMORY_TOKEN_RE = re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{16,}\b|\bgh[pousr]_[A-Za-z0-9_]{12,}\b|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_MAX_STALE_CHANGED_PATHS = 32
MAX_MEMORY_QUERY_LIMIT = 100


def _bounded_memory_limit(limit: int, cap: int = MAX_MEMORY_QUERY_LIMIT) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError) as exc:
        raise ValueError("memory limit must be an integer") from exc
    effective_cap = max(1, min(int(cap), MAX_MEMORY_QUERY_LIMIT))
    return max(1, min(value, effective_cap))


def _context_scope_sql(
    *, root: str, task_id: str, session_id: str = "", clone_id: str,
    worktree_id: str, branch: str, coordination_id: str = "",
) -> tuple[str, list[Any]]:
    identities = {
        AgentScope.TASK: task_id, AgentScope.SESSION: session_id,
        AgentScope.CLONE: clone_id, AgentScope.WORKTREE: worktree_id, AgentScope.BRANCH: branch,
    }
    for value in (root, coordination_id, *identities.values()):
        if not isinstance(value, str) or value != value.strip() or "\x00" in value:
            raise ValueError("memory context identities must be canonical strings")
    canonical_root = _normalise_scope_root(root) if root else ""
    clauses = ["(scope = ?)"]
    params: list[Any] = [AgentScope.GLOBAL.value]
    if coordination_id:
        clauses.append(
            "(scope = ? AND json_extract(CASE WHEN json_valid(provenance) "
            "THEN provenance ELSE '{}' END, '$.repository_id') = ?)"
        )
        params.extend([AgentScope.REPOSITORY.value, coordination_id])
    for scope, identity in identities.items():
        if not identity or (scope is not AgentScope.SESSION and not root):
            continue
        clauses.append(f"(scope = ? AND scope_id = ? AND COALESCE({_CONTEXT_ROOT_SQL}, '') = ?)")
        params.extend([scope.value, identity, canonical_root])
    return "(" + " OR ".join(clauses) + ")", params



@dataclass(frozen=True)
class MemoryRecord:
    record_id: str
    kind: MemoryKind
    scope: AgentScope
    scope_id: str = ""
    key: str = ""
    value: Any = None
    confidence: float = 1.0
    status: MemoryStatus = MemoryStatus.ACTIVE
    source: str = "agent"
    evidence_ids: tuple[str, ...] = ()
    sensitivity: str = "normal"
    contradicts_record_id: str | None = None
    supersedes_record_id: str | None = None
    quarantine_reason: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0
    expires_at: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.provenance, dict):
            raise ValueError("memory provenance must be an object")
        if _RETIRED_TENANT_IDENTITY_FIELDS.intersection(self.provenance):
            raise ValueError("retired memory provenance field: tenant identity")

    @classmethod
    def create(
        cls,
        kind: MemoryKind,
        scope: AgentScope,
        key: str,
        value: Any = None,
        scope_id: str = "",
        confidence: float = 1.0,
        status: MemoryStatus | None = None,
        source: str = "agent",
        evidence_ids: tuple[str, ...] = (),
        sensitivity: str = "normal",
        provenance: dict[str, Any] | None = None,
        expires_at: float | None = None,
        repository_revision: str | None = None,
        path_refs: tuple[str, ...] | list[str] = (),
        symbol_refs: tuple[str, ...] | list[str] = (),
        related_task: str | None = None,
        contradicts_record_id: str | None = None,
        supersedes_record_id: str | None = None,
        quarantine_reason: str | None = None,
    ) -> MemoryRecord:
        if isinstance(kind, str):
            try:
                kind = MemoryKind(kind.lower())
            except ValueError:
                kind = MemoryKind.FACT
        scope = AgentScope.parse(scope, AgentScope.REPOSITORY)
        now = time.time()
        # Default status based on source & kind
        determined_status = status
        if determined_status is None:
            if source == "model" or kind in (MemoryKind.HYPOTHESIS, MemoryKind.ASSUMPTION):
                determined_status = MemoryStatus.CANDIDATE
            else:
                determined_status = MemoryStatus.ACTIVE

        provenance_data = dict(provenance or {})
        if repository_revision is not None:
            provenance_data["repository_revision"] = repository_revision
        if path_refs:
            provenance_data["path_refs"] = list(path_refs)
        if symbol_refs:
            provenance_data["symbol_refs"] = list(symbol_refs)
        if related_task is not None:
            provenance_data["related_task"] = related_task

        return cls(
            record_id=f"mem_{uuid.uuid4().hex[:12]}",
            kind=kind,
            scope=scope,
            scope_id=scope_id,
            key=key,
            value=value,
            confidence=float(confidence),
            status=determined_status,
            source=source,
            evidence_ids=tuple(evidence_ids),
            sensitivity=sensitivity,
            contradicts_record_id=contradicts_record_id,
            supersedes_record_id=supersedes_record_id,
            quarantine_reason=quarantine_reason,
            provenance=provenance_data,
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )

    @property
    def repository_revision(self) -> str | None:
        value = self.provenance.get("repository_revision") if isinstance(self.provenance, Mapping) else None
        return str(value) if value is not None else None

    @staticmethod
    def _provenance_refs(value: Any) -> tuple[str, ...]:
        if isinstance(value, str):
            return (value,) if value else ()
        if isinstance(value, (list, tuple, set, frozenset)):
            return tuple(str(item) for item in value if item is not None and str(item))
        return ()

    @property
    def path_refs(self) -> tuple[str, ...]:
        value = self.provenance.get("path_refs") if isinstance(self.provenance, Mapping) else None
        return self._provenance_refs(value)

    @property
    def symbol_refs(self) -> tuple[str, ...]:
        value = self.provenance.get("symbol_refs") if isinstance(self.provenance, Mapping) else None
        return self._provenance_refs(value)

    @property
    def related_task(self) -> str | None:
        value = self.provenance.get("related_task") if isinstance(self.provenance, Mapping) else None
        return str(value) if value is not None else None

    def with_status(
        self,
        new_status: MemoryStatus,
        reason: str | None = None,
    ) -> MemoryRecord:
        return MemoryRecord(
            record_id=self.record_id,
            kind=self.kind,
            scope=self.scope,
            scope_id=self.scope_id,
            key=self.key,
            value=self.value,
            confidence=self.confidence,
            status=new_status,
            source=self.source,
            evidence_ids=self.evidence_ids,
            sensitivity=self.sensitivity,
            contradicts_record_id=self.contradicts_record_id,
            supersedes_record_id=self.supersedes_record_id,
            quarantine_reason=reason or self.quarantine_reason,
            provenance=self.provenance,
            created_at=self.created_at,
            updated_at=time.time(),
            expires_at=self.expires_at,
        )

    def with_scope(self, new_scope: AgentScope, new_status: MemoryStatus = MemoryStatus.CONFIRMED) -> MemoryRecord:
        return MemoryRecord(
            record_id=self.record_id,
            kind=self.kind,
            scope=new_scope,
            scope_id=self.scope_id,
            key=self.key,
            value=self.value,
            confidence=self.confidence,
            status=new_status,
            source=self.source,
            evidence_ids=self.evidence_ids,
            sensitivity=self.sensitivity,
            contradicts_record_id=self.contradicts_record_id,
            supersedes_record_id=self.supersedes_record_id,
            quarantine_reason=None,
            provenance=self.provenance,
            created_at=self.created_at,
            updated_at=time.time(),
            expires_at=self.expires_at,
        )

    def with_superseded_by(self, new_record_id: str) -> MemoryRecord:
        return MemoryRecord(
            record_id=self.record_id,
            kind=self.kind,
            scope=self.scope,
            scope_id=self.scope_id,
            key=self.key,
            value=self.value,
            confidence=self.confidence,
            status=MemoryStatus.SUPERSEDED,
            source=self.source,
            evidence_ids=self.evidence_ids,
            sensitivity=self.sensitivity,
            contradicts_record_id=self.contradicts_record_id,
            supersedes_record_id=new_record_id,
            quarantine_reason=self.quarantine_reason,
            provenance=self.provenance,
            created_at=self.created_at,
            updated_at=time.time(),
            expires_at=self.expires_at,
        )

    def to_dict(self) -> dict[str, Any]:
        safe = _sanitise_memory_record(self, reject_sensitive=False)
        return {
            "record_id": safe.record_id,
            "kind": safe.kind.value,
            "scope": safe.scope.value,
            "scope_id": safe.scope_id,
            "key": safe.key,
            "value": safe.value,
            "confidence": safe.confidence,
            "status": safe.status.value,
            "source": safe.source,
            "evidence_ids": list(safe.evidence_ids),
            "sensitivity": safe.sensitivity,
            "contradicts_record_id": safe.contradicts_record_id,
            "supersedes_record_id": safe.supersedes_record_id,
            "quarantine_reason": safe.quarantine_reason,
            "provenance": dict(safe.provenance),
            "created_at": safe.created_at,
            "updated_at": safe.updated_at,
            "expires_at": safe.expires_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MemoryRecord:
        if _RETIRED_TENANT_IDENTITY_FIELDS.intersection(data):
            raise ValueError("retired memory field: tenant identity")
        if set(data) != set(cls.__dataclass_fields__):
            raise ValueError("memory record fields are not canonical")
        return cls(
            record_id=str(data["record_id"]),
            kind=MemoryKind(data["kind"]),
            scope=AgentScope.parse(data.get("scope", AgentScope.REPOSITORY)),
            scope_id=str(data.get("scope_id", "")),
            key=str(data.get("key", "")),
            value=data.get("value"),
            confidence=float(data.get("confidence", 1.0)),
            status=MemoryStatus(data.get("status", MemoryStatus.ACTIVE.value)),
            source=str(data.get("source", "agent")),
            evidence_ids=_normalise_memory_evidence_ids(data.get("evidence_ids", ()), allow_none=True),
            sensitivity=str(data.get("sensitivity", "normal")),
            contradicts_record_id=data.get("contradicts_record_id"),
            supersedes_record_id=data.get("supersedes_record_id"),
            quarantine_reason=data.get("quarantine_reason"),
            provenance=dict(data.get("provenance") or {}),
            created_at=float(data.get("created_at", 0.0)),
            updated_at=float(data.get("updated_at", 0.0)),
            expires_at=float(data["expires_at"]) if data.get("expires_at") is not None else None,
        )


def _memory_field_is_private(value: Any) -> bool:
    field_name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value)).casefold()
    parts = {part for part in re.split(r"[^a-z0-9]+", field_name) if part}
    joined = "_".join(part for part in field_name.split("_") if part)
    return (
        bool(parts & (_MEMORY_PRIVATE_FIELD_PARTS | _MEMORY_SECRET_FIELD_PARTS))
        or joined in _MEMORY_SECRET_FIELD_NAMES
        or ("api" in parts and "key" in parts)
    )


def _sanitise_memory_text(value: Any, limit: int = 4096) -> str:
    try:
        text = str(value)
    except Exception:
        return "[omitted]"
    text = _MEMORY_PROMPT_SOURCE_RE.sub(r"\1\2[redacted]", text)
    text = _MEMORY_SECRET_ASSIGNMENT_RE.sub(r"\1\2[redacted]", text)
    text = _MEMORY_BEARER_RE.sub("Bearer [redacted]", text)
    text = _MEMORY_TOKEN_RE.sub("[redacted]", text)
    return text[:limit]


def _sanitise_memory_value(value: Any, depth: int = 0, *, allow_source_root: bool = False) -> Any:
    if depth > 4:
        return "[omitted]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _sanitise_memory_text(value)
    if isinstance(value, bytes):
        return "[binary omitted]"
    if isinstance(value, Mapping):
        safe: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 64:
                break
            if not isinstance(key, str):
                continue
            if key == "source_root" and allow_source_root and depth == 0:
                if (
                    isinstance(item, str)
                    and item == item.strip()
                    and len(item) <= 1024
                    and bool(re.match(r"^(?:[A-Za-z]:[\\/]|\\\\[^\\/]+[\\/][^\\/]+|/)", item))
                    and not re.search(r"[\r\n]", item)
                ):
                    safe["source_root"] = _sanitise_memory_text(item, limit=1024)
                continue
            if _memory_field_is_private(key):
                continue
            safe_key = _sanitise_memory_text(key, limit=120)
            safe_item = _sanitise_memory_value(item, depth + 1)
            if isinstance(item, Mapping) and item and isinstance(safe_item, Mapping) and not safe_item:
                continue
            safe[safe_key] = safe_item
        return safe
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_sanitise_memory_value(item, depth + 1) for item in list(value)[:64]]
    return _sanitise_memory_text(value)


def _normalise_memory_evidence_ids(value: Any, *, allow_none: bool = False) -> tuple[str, ...]:
    if value is None and allow_none:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError("memory evidence_ids must be a sequence of strings")
    if any(not isinstance(item, str) for item in value):
        raise ValueError("memory evidence_ids must contain only strings")
    return tuple(value)

def _sanitise_memory_record(record: MemoryRecord, *, reject_sensitive: bool = True) -> MemoryRecord:
    sensitivity = str(record.sensitivity or "").strip().casefold()
    if reject_sensitive and sensitivity != "normal":
        raise ValueError("sensitive memory cannot be persisted")
    source = str(record.source or "").strip()
    safe_source = _sanitise_memory_text(source, limit=64)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", safe_source) or safe_source != source:
        source = "unknown"
    else:
        source = safe_source
    safe_provenance = _sanitise_memory_value(record.provenance, allow_source_root=True)
    if not isinstance(safe_provenance, dict):
        safe_provenance = {}
    return replace(
        record,
        key=_sanitise_memory_text(record.key, limit=240),
        value=None if sensitivity != "normal" else _sanitise_memory_value(record.value),
        source=source,
        evidence_ids=tuple(
            _sanitise_memory_text(item, limit=240)
            for item in _normalise_memory_evidence_ids(record.evidence_ids)
        ),
        sensitivity=sensitivity or "normal",
        quarantine_reason=(
            _sanitise_memory_text(record.quarantine_reason, limit=500)
            if record.quarantine_reason is not None
            else None
        ),
        provenance=safe_provenance,
    )


class MemoryStore:
    max_query_limit = MAX_MEMORY_QUERY_LIMIT

    def __init__(self, state_store: AgentStateStore) -> None:
        self.state_store = state_store
        self._lock = threading.RLock()
        self._initialized = False
        self._init_table()

    def _init_table(self) -> None:
        if self._initialized or not self.state_store.enabled:
            return
        with self._lock:
            if self._initialized or not self.state_store.enabled:
                return
            self.state_store._ensure_schema()
            def _setup() -> None:
                con = connect_sqlite(self.state_store.db_path)
                try:
                    from .sqlite_support import validate_durable_schema

                    validate_durable_schema(
                        con,
                        self.state_store.db_path,
                        {
                            "agent_memory_records": [
                                ("record_id", "TEXT", 0, 1), ("kind", "TEXT", 1, 0),
                                ("scope", "TEXT", 1, 0), ("scope_id", "TEXT", 1, 0),
                                ("key", "TEXT", 1, 0), ("value", "TEXT", 1, 0),
                                ("status", "TEXT", 1, 0), ("confidence", "REAL", 1, 0),
                                ("source", "TEXT", 1, 0), ("evidence_ids", "TEXT", 1, 0),
                                ("sensitivity", "TEXT", 1, 0),
                                ("contradicts_record_id", "TEXT", 0, 0),
                                ("supersedes_record_id", "TEXT", 0, 0),
                                ("quarantine_reason", "TEXT", 0, 0),
                                ("provenance", "TEXT", 1, 0), ("created_at", "REAL", 1, 0),
                                ("updated_at", "REAL", 1, 0), ("expires_at", "REAL", 0, 0),
                            ],
                            "agent_entity_relations": [
                                ("relation_id", "TEXT", 0, 1), ("source_entity", "TEXT", 1, 0),
                                ("relation", "TEXT", 1, 0), ("target_entity", "TEXT", 1, 0),
                                ("weight", "REAL", 1, 0), ("metadata", "TEXT", 1, 0),
                                ("created_at", "REAL", 1, 0), ("updated_at", "REAL", 1, 0),
                                ("repository_id", "TEXT", 1, 0),
                            ],
                            "agent_memory_embeddings": [
                                ("record_id", "TEXT", 0, 1), ("embedding", "TEXT", 1, 0),
                                ("created_at", "REAL", 1, 0),
                                ("embedding_space_id", "TEXT", 1, 0),
                                ("model_name", "TEXT", 1, 0), ("dimension", "INTEGER", 1, 0),
                            ],
                        },
                        complete_groups=(("agent_memory_records", "agent_entity_relations"),),
                        required_if_event_kinds={"agent_memory_records": ("memory.%",)},
                    )
                    if con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'agent_memory_records'"
                    ).fetchone() is not None:
                        invalid = con.execute(
                            "SELECT 1 FROM agent_memory_records WHERE provenance IS NOT NULL AND ("
                            "json_valid(provenance) = 0 OR "
                            "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END) != 'object') "
                            "LIMIT 1"
                        ).fetchone()
                        if invalid is not None:
                            raise RuntimeError("invalid memory provenance; explicit offline data conversion is required")
                        legacy = con.execute(
                            "SELECT 1 FROM agent_memory_records WHERE "
                            "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant') IS NOT NULL "
                            "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_id') IS NOT NULL "
                            "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_key') IS NOT NULL "
                            "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_scope') IS NOT NULL "
                            "LIMIT 1"
                        ).fetchone()
                        if legacy is not None:
                            raise RuntimeError("retired memory identity found; explicit offline data conversion is required")
                    # SQLite DDL may autocommit statement by statement. Keep the
                    # durable table group invisible until both tables exist.
                    with write_transaction(
                        con,
                        max_duration_seconds=5.0,
                        rollback_label="agent memory schema initialization",
                    ):
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_memory_records (
                                record_id TEXT PRIMARY KEY,
                                kind TEXT NOT NULL,
                                scope TEXT NOT NULL,
                                scope_id TEXT NOT NULL,
                                key TEXT NOT NULL,
                                value TEXT NOT NULL,
                                status TEXT NOT NULL,
                                confidence REAL NOT NULL,
                                source TEXT NOT NULL,
                                evidence_ids TEXT NOT NULL,
                                sensitivity TEXT NOT NULL,
                                contradicts_record_id TEXT,
                                supersedes_record_id TEXT,
                                quarantine_reason TEXT,
                                provenance TEXT NOT NULL,
                                created_at REAL NOT NULL,
                                updated_at REAL NOT NULL,
                                expires_at REAL
                            );
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_memory_scope_key
                            ON agent_memory_records (scope, key, status);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_memory_scope_identity
                            ON agent_memory_records (scope, scope_id, status, updated_at DESC);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_root
                            ON agent_memory_records (
                                scope,
                                json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.root'),
                                status,
                                updated_at DESC
                            );
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_repository
                            ON agent_memory_records (
                                scope,
                                json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.repository_id'),
                                status,
                                updated_at DESC
                            );
                            """
                        )
                        for identity_name in ("clone_id", "worktree_id", "branch"):
                            con.execute(
                                f"""
                                CREATE INDEX IF NOT EXISTS idx_agent_memory_provenance_{identity_name}
                                ON agent_memory_records (
                                    scope,
                                    json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{{}}' END, '$.{identity_name}'),
                                    status,
                                    updated_at DESC
                                );
                                """
                            )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_memory_updated
                            ON agent_memory_records (updated_at DESC);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_memory_expires
                            ON agent_memory_records (expires_at)
                            WHERE expires_at IS NOT NULL;
                            """
                        )
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_entity_relations (
                                relation_id TEXT PRIMARY KEY,
                                source_entity TEXT NOT NULL,
                                relation TEXT NOT NULL,
                                target_entity TEXT NOT NULL,
                                weight REAL NOT NULL DEFAULT 1.0,
                                metadata TEXT NOT NULL DEFAULT '{}',
                                created_at REAL NOT NULL,
                                updated_at REAL NOT NULL,
                                repository_id TEXT NOT NULL DEFAULT ''
                            );
                            """
                        )
                        con.execute(
                            "CREATE INDEX IF NOT EXISTS idx_entity_rel_source ON agent_entity_relations(source_entity);"
                        )
                        con.execute(
                            "CREATE INDEX IF NOT EXISTS idx_entity_rel_target ON agent_entity_relations(target_entity);"
                        )
                        con.execute(
                            "CREATE INDEX IF NOT EXISTS idx_entity_rel_type ON agent_entity_relations(relation);"
                        )
                        try:
                            con.execute(
                                """
                                CREATE VIRTUAL TABLE IF NOT EXISTS agent_memory_fts USING fts5(
                                    record_id UNINDEXED,
                                    key,
                                    value,
                                    tokenize='unicode61'
                                );
                                """
                            )
                        except sqlite3.OperationalError as exc:
                            if "no such module: fts5" not in str(exc).casefold():
                                raise
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_memory_embeddings (
                                record_id TEXT PRIMARY KEY,
                                embedding TEXT NOT NULL,
                                created_at REAL NOT NULL,
                                embedding_space_id TEXT NOT NULL DEFAULT '',
                                model_name TEXT NOT NULL DEFAULT '',
                                dimension INTEGER NOT NULL DEFAULT 0
                            );
                            """
                        )
                finally:
                    con.close()
            with self.state_store._schema_init_lock:
                retry_busy(_setup, retries=5, base_delay_seconds=0.02)
            self._initialized = True

    def record(
        self,
        record: MemoryRecord,
        *,
        actor: str = "agent",
        idempotency_key: str = "",
    ) -> MemoryRecord:
        target_record = _sanitise_memory_record(record)
        # Enforce candidate status for model output or hypothesis
        if target_record.source == "model" or target_record.kind in (MemoryKind.HYPOTHESIS, MemoryKind.ASSUMPTION):
            if target_record.status not in (MemoryStatus.QUARANTINED, MemoryStatus.REJECTED):
                target_record = target_record.with_status(MemoryStatus.CANDIDATE)

        effective_idempotency_key = idempotency_key or f"rec_{target_record.record_id}"
        durable_kinds = (MemoryKind.FACT, MemoryKind.DECISION, MemoryKind.CONVENTION,
                         MemoryKind.GOTCHA, MemoryKind.PLAYBOOK)
        if target_record.scope is AgentScope.REPOSITORY and target_record.kind in durable_kinds:
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            raise ValueError("durable repository memory must be published through canonical Git knowledge")
=======
            if self._canonical_project_memory_root(target_record):
                raise ValueError("repository memory must be published through canonical Git knowledge")
>>>>>>> codex/pr9-v4-clean-publish
=======
            raise ValueError("durable repository memory must be published through canonical Git knowledge")
>>>>>>> codex/pr9-v4-completion
=======
            raise ValueError("durable repository memory must be published through canonical Git knowledge")
>>>>>>> codex/pr9-v4-final-publish-20261130
        if (
            effective_idempotency_key and target_record.scope in (AgentScope.TASK, AgentScope.BRANCH)
            and target_record.status in (MemoryStatus.ACTIVE, MemoryStatus.CONFIRMED)
            and target_record.kind in durable_kinds
        ):
            stable_id = hashlib.sha256(
                f"{target_record.scope.value}:{target_record.scope_id}:{effective_idempotency_key}".encode()
            ).hexdigest()[:24]
            target_record = replace(target_record, record_id=f"mem_{stable_id}")

        project_id = self._publish_canonical_scoped_memory(target_record)
        if project_id:
            provenance = dict(target_record.provenance)
            provenance["_agent_project_scope"] = {
                "version": 2,
                "repo_root": str(Path(provenance["root"]).resolve()),
                "project_id": project_id,
            }
            target_record = replace(target_record, provenance=provenance)

        saved_record, duplicate, _ = self._record_event_and_save(
            target_record,
            actor=actor,
            idempotency_key=idempotency_key,
        )
        saved_record = _sanitise_memory_record(saved_record, reject_sensitive=False)
        if not duplicate:
            self._auto_link_record(saved_record, actor=actor)
        return saved_record

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
    @staticmethod
    def _canonical_project_memory_root(record: MemoryRecord) -> bool:
        root = record.provenance.get("root")
        if not isinstance(root, str) or not root:
            return False
        try:
            from .repo_knowledge import RepoKnowledgeStore

            RepoKnowledgeStore(root).manifest()
            return True
        except (OSError, ValueError):
            return False

>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
    def _publish_canonical_scoped_memory(self, record: MemoryRecord) -> str | None:
        """Publish durable task/branch facts to Git before updating the local projection."""
        if record.scope not in (AgentScope.TASK, AgentScope.BRANCH) or record.status not in (
            MemoryStatus.ACTIVE, MemoryStatus.CONFIRMED,
=======
    def _publish_canonical_scoped_memory(self, record: MemoryRecord) -> str | None:
        """Publish durable task/branch facts to Git before updating the local projection."""
        if record.scope not in (AgentScope.TASK, AgentScope.BRANCH) or record.status not in (
            MemoryStatus.ACTIVE, MemoryStatus.CONFIRMED, MemoryStatus.QUARANTINED,
            MemoryStatus.SUPERSEDED,
>>>>>>> codex/pr9-v4-final-publish-20261130
        ):
            return None
        kind_map = {
            MemoryKind.FACT: "fact", MemoryKind.DECISION: "decision",
            MemoryKind.CONVENTION: "rule", MemoryKind.GOTCHA: "negative_knowledge",
            MemoryKind.PLAYBOOK: "pattern",
        }
        kind = kind_map.get(record.kind)
        if kind is None:
            return None
        root = record.provenance.get("root")
        if not isinstance(root, str) or not root:
            raise ValueError("durable task/branch memory requires a repository root")
        from .evidence import EvidenceStore, _evidence_path_under_root, is_evidence_id
        from .repo_knowledge import RepoKnowledgeStore
        from .repo_project_memory import build_project_memory_record
        from .repo_plan.storage import get_git_context

        repo = RepoKnowledgeStore(root)
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        try:
            manifest, _ = repo.manifest()
        except FileNotFoundError as exc:
            raise ValueError(
                "A stable project identity must be bootstrapped before project memory operations"
            ) from exc
<<<<<<< HEAD
<<<<<<< HEAD
=======
        manifest, _ = repo.manifest()
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        if record.provenance.get("repository_id") not in (None, manifest["project_id"]):
            raise ValueError("memory repository identity does not match the Git project")
        scope_id = record.scope_id
        task_revision = ""
        if record.scope is AgentScope.TASK:
            task = repo.get("task", scope_id, verify_sources=False)
            if task["record"].get("project_id") != manifest["project_id"]:
                raise ValueError("task memory belongs to another project")
            task_revision = task["revision"]
        else:
            branch, _ = get_git_context(Path(root))
            if not branch or branch != scope_id:
                raise ValueError("branch memory must match the current Git checkout")

        evidence = []
        for ref in record.evidence_ids:
            if is_evidence_id(ref):
                state_db = self.state_store.db_path.parent
                evidence_store = EvidenceStore(state_db) if (state_db / "evidence.sqlite3").is_file() else None
                locator = evidence_store.export_portable_locator(ref, root=root) if evidence_store else None
                if locator is None:
                    raise ValueError("canonical memory evidence ID is unavailable or stale")
                evidence.append(locator)
                continue
            source = _evidence_path_under_root(root, ref, strict=True)
            if source is None:
                raise ValueError("canonical memory evidence must resolve to a repository file")
            digest = EvidenceStore._hash_source_file(source)
            line_count = len(source.read_text(encoding="utf-8").splitlines())
            evidence.append({
                "schema_version": 1, "path": ref.replace("\\", "/"),
                "content_digest": digest, "start_line": 1,
                "end_line": max(1, line_count),
            })

        canonical = build_project_memory_record(repo, {
            "record_id": record.record_id, "kind": kind,
            "scope": record.scope.value, "scope_id": scope_id,
<<<<<<< HEAD
=======
            "status": record.status,
>>>>>>> codex/pr9-v4-final-publish-20261130
            "key": record.key, "value": record.value,
            "confidence": record.confidence, "source": record.source,
            "sensitivity": "internal", "evidence": evidence,
            "created_at": record.created_at, "updated_at": record.updated_at,
            "expires_at": record.expires_at,
<<<<<<< HEAD
        }, provenance={"origin_kind": "human_review"})
        try:
            existing = repo.get("memory", record.record_id, verify_sources=False)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            current = existing["record"]
            if (
                current["project_id"] == canonical["project_id"]
                and current["payload"].get("scope") == canonical["payload"].get("scope")
                and current["payload"].get("scope_id") == canonical["payload"].get("scope_id")
                and current["payload"].get("kind") == canonical["payload"].get("kind")
                and current["payload"].get("key") == canonical["payload"].get("key")
                and current["payload"].get("value") == canonical["payload"].get("value")
                and current.get("evidence") == canonical.get("evidence")
<<<<<<< HEAD
<<<<<<< HEAD
                and not current["payload"].get("quarantine_reason")
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
            ):
                return manifest["project_id"]
            raise ValueError("canonical memory record already exists with different content")
=======
            "quarantine_reason": record.quarantine_reason,
            "supersedes_record_id": record.supersedes_record_id,
        }, provenance={"origin_kind": "human_review"})
>>>>>>> codex/pr9-v4-final-publish-20261130

        def fence() -> bool:
            if record.scope is AgentScope.TASK:
                current = repo.get("task", scope_id, verify_sources=False)
                return current["revision"] == task_revision and current["record"].get("project_id") == manifest["project_id"]
            branch, _ = get_git_context(Path(root))
            return branch == scope_id

<<<<<<< HEAD
=======
        try:
            existing = repo.get("memory", record.record_id, verify_sources=False)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            current = existing["record"]
            identity_fields = ("scope", "scope_id", "kind", "key", "value")
            if (
                current.get("project_id") != canonical.get("project_id")
                or any(current.get("payload", {}).get(field) != canonical["payload"].get(field)
                       for field in identity_fields)
                or current.get("evidence") != canonical.get("evidence")
            ):
                raise ValueError("canonical memory record already exists with different content")
            if current == canonical:
                return manifest["project_id"]
            repo.save(
                canonical,
                expected_revision=existing["revision"],
                owner=f"memory:{record.record_id}",
                idempotency_key=f"memory_{record.record_id}_{record.updated_at:.6f}",
                authorize_write=fence,
            )
            return manifest["project_id"]

>>>>>>> codex/pr9-v4-final-publish-20261130
        repo.save(
            canonical, expected_revision="", owner=f"memory:{record.record_id}",
            idempotency_key=f"memory_{record.record_id}", authorize_write=fence,
        )
        return manifest["project_id"]

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    def _publish_canonical_memory_lifecycle(self, record: MemoryRecord) -> str | None:
        """Publish a Git-owned memory status change before updating its projection."""
        marker = record.provenance.get("_agent_project_scope")
        if not isinstance(marker, Mapping):
            return None
        root = record.provenance.get("root")
        project_id = marker.get("project_id")
        if not isinstance(root, str) or not root or not isinstance(project_id, str):
            raise ValueError("canonical memory projection identity is invalid")

        from .repo_knowledge import RepoKnowledgeStore
        from .repo_plan.storage import get_git_context

        repo = RepoKnowledgeStore(root)
        manifest, manifest_revision = repo.manifest()
        if manifest["project_id"] != project_id:
            raise ValueError("canonical memory project identity changed")
        existing = repo.get("memory", record.record_id, verify_sources=False)
        canonical = existing["record"]
        payload = canonical["payload"]
        kind_map = {
            MemoryKind.FACT: "fact", MemoryKind.DECISION: "decision",
            MemoryKind.CONVENTION: "rule", MemoryKind.GOTCHA: "negative_knowledge",
            MemoryKind.PLAYBOOK: "pattern",
        }
        if (
            payload.get("scope") != record.scope.value
            or payload.get("scope_id", "") != record.scope_id
            or payload.get("kind") != kind_map.get(record.kind)
            or payload.get("key") != record.key
            or payload.get("value") != record.value
        ):
            raise ValueError("canonical memory no longer matches its local projection")
        if payload.get("quarantine_reason") == record.quarantine_reason:
            return project_id

        task_revision = ""
        if record.scope is AgentScope.TASK:
            task = repo.get("task", record.scope_id, verify_sources=False)
            if task["record"].get("project_id") != project_id:
                raise ValueError("canonical task memory belongs to another project")
            task_revision = task["revision"]
        else:
            branch, _ = get_git_context(Path(root))
            if record.scope is not AgentScope.BRANCH or branch != record.scope_id:
                raise ValueError("canonical branch memory must match the current checkout")

        updated = dict(canonical)
        updated_payload = dict(payload)
        if record.quarantine_reason:
            updated_payload["quarantine_reason"] = record.quarantine_reason
        else:
            updated_payload.pop("quarantine_reason", None)
        updated_payload["updated_at"] = record.updated_at
        updated["payload"] = updated_payload

        def fence() -> bool:
            if repo.manifest()[1] != manifest_revision:
                return False
            if record.scope is AgentScope.TASK:
                current_task = repo.get("task", record.scope_id, verify_sources=False)
                return current_task["revision"] == task_revision
            branch, _ = get_git_context(Path(root))
            return branch == record.scope_id

        mutation_hash = hashlib.sha256(
            f"{record.quarantine_reason or ''}:{record.updated_at}".encode("utf-8")
        ).hexdigest()[:16]
        repo.save(
            updated, expected_revision=existing["revision"],
            owner=f"memory-lifecycle:{record.record_id}",
            idempotency_key=f"memory_lifecycle_{record.record_id}_{record.status.value}_{mutation_hash}",
            authorize_write=fence,
        )
        return project_id

    def _get_canonical_scoped_memory(
        self,
        record_id: str,
        *,
        scope: AgentScope | str | None,
        scope_id: str | None,
        root: str | None,
        repository_id: str | None,
        task_id: str | None,
        session_id: str | None,
        clone_id: str | None,
        worktree_id: str | None,
        branch: str | None,
        include_expired: bool,
    ) -> MemoryRecord | None:
        if not root or session_id or clone_id or worktree_id:
            return None
        from .repo_knowledge import RepoKnowledgeStore
        from .repo_plan.storage import get_git_context

        try:
            repo = RepoKnowledgeStore(root)
            manifest, _ = repo.manifest()
        except FileNotFoundError:
            return None
        project_id = manifest["project_id"]
        if repository_id and repository_id != project_id:
            return None
        try:
            result = repo.get("memory", record_id)
        except FileNotFoundError:
            return None
        if result.get("freshness") == "stale":
            return None
        record = result["record"]
        payload = record["payload"]
        expires_at = float(payload["expires_at"]) if payload.get("expires_at") is not None else None
        if expires_at is not None and expires_at <= time.time() and not include_expired:
            return None
        scope_map = {
            "task": AgentScope.TASK,
            "branch": AgentScope.BRANCH,
            "project": AgentScope.REPOSITORY,
            "workspace": AgentScope.REPOSITORY,
        }
        canonical_scope = str(payload.get("scope", ""))
        memory_scope = scope_map.get(canonical_scope)
        canonical_scope_id = str(payload.get("scope_id", ""))
        requested_scope = AgentScope.parse(scope, default=None) if scope is not None else None
        if memory_scope is None or (requested_scope is not None and requested_scope is not memory_scope):
            return None
        if canonical_scope == "task":
            if branch or (task_id and task_id != canonical_scope_id):
                return None
            if scope_id and scope_id != canonical_scope_id:
                return None
            task = repo.get("task", canonical_scope_id, verify_sources=False)["record"]
            if task.get("project_id") != project_id:
                return None
        elif canonical_scope == "branch":
            if task_id:
                return None
            current_branch, _ = get_git_context(Path(root))
            if current_branch != canonical_scope_id or (branch and branch != canonical_scope_id):
                return None
            if scope_id and scope_id != canonical_scope_id:
                return None
        elif task_id or branch or (scope_id and scope_id not in {project_id, ""}):
            return None

        kind_map = {
            "concept": MemoryKind.FACT, "fact": MemoryKind.FACT,
            "pattern": MemoryKind.PLAYBOOK, "rule": MemoryKind.CONVENTION,
            "decision": MemoryKind.DECISION, "negative_knowledge": MemoryKind.GOTCHA,
        }
        memory_kind = kind_map.get(str(payload.get("kind", "")))
        if memory_kind is None:
            return None
        provenance = {
            **(record.get("provenance", {}) if isinstance(record.get("provenance"), dict) else {}),
            "root": str(Path(root).resolve()),
            "repository_id": project_id,
            "_agent_project_scope": {
                "version": 2, "repo_root": str(Path(root).resolve()), "project_id": project_id,
            },
        }
        if canonical_scope == "task":
            provenance["task_id"] = canonical_scope_id
        elif canonical_scope == "branch":
            provenance["branch"] = canonical_scope_id
        return MemoryRecord(
            record_id=record_id,
            kind=memory_kind,
            scope=memory_scope,
            scope_id=canonical_scope_id if memory_scope is not AgentScope.REPOSITORY else project_id,
            key=str(payload.get("key", "")),
            value=payload.get("value"),
            confidence=float(payload.get("confidence", 1.0)),
            status=(MemoryStatus.QUARANTINED if payload.get("quarantine_reason") else MemoryStatus.ACTIVE),
            source=str(payload.get("source", "git")),
            evidence_ids=tuple(
                str(item.get("path", "")) for item in record.get("evidence", []) if isinstance(item, dict)
            ),
            sensitivity="normal",
            supersedes_record_id=payload.get("supersedes_record_id"),
            quarantine_reason=payload.get("quarantine_reason"),
            provenance=provenance,
            created_at=float(payload.get("created_at", 0.0) or 0.0),
            updated_at=float(payload.get("updated_at", 0.0) or 0.0),
            expires_at=(float(payload["expires_at"]) if payload.get("expires_at") is not None else None),
        )

=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    def _record_event_and_save(
        self,
        record: MemoryRecord,
        *,
        actor: str,
        idempotency_key: str,
    ) -> tuple[MemoryRecord, bool, AgentEvent | None]:
        if not self.state_store.enabled:
            self._save_record(record)
            return record, False, None
        self._init_table()
        def _do_record() -> tuple[MemoryRecord, bool, AgentEvent | None]:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                with self.state_store.ordered_event_publication(con) as publish:
                    with write_transaction(con, rollback_label="agent memory"):
                        stream_id = _memory_event_stream_id(
                            record.scope,
                            record.scope_id,
                            record.key or record.record_id,
                        )
                        event_idempotency_key = idempotency_key or f"rec_{record.record_id}"
                        existing = con.execute(
                            """
                            SELECT stream_id, seq, event_id, kind, payload, idempotency_key, correlation_id, actor, created_at
                            FROM agent_events WHERE stream_id = ? AND idempotency_key = ?
                            """,
                            (stream_id, event_idempotency_key),
                        ).fetchone()
                        if existing:
                            existing_event = AgentEvent.from_row(existing)
                            existing_record_id = str(existing_event.payload.get("record_id", ""))
                            if _memory_deletion_event(
                                con,
                                record_id=existing_record_id,
                            ) is not None:
                                raise ValueError("memory record was deleted and cannot be replayed")
                            appended = self.state_store.append_in_transaction(
                                con,
                                existing_event,
                                strict_idempotency=False,
                            )
                            if not appended.succeeded():
                                raise RuntimeError(
                                    appended.error or "agent memory event append did not succeed"
                                )
                            existing_record_id = str(existing_event.payload.get("record_id", ""))
                            existing_row = con.execute(
                                """
                                SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source,
                                       evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id,
                                       quarantine_reason, provenance, created_at, updated_at, expires_at
                                FROM agent_memory_records WHERE record_id = ?
                                """,
                                (existing_record_id,),
                            ).fetchone()
                            if existing_row:
                                existing_record = self._row_to_record(existing_row)
                            else:
                                existing_record = MemoryRecord.from_dict(existing_event.payload)
                                self._save_record_row(con, existing_record)
                            return existing_record, True, None

                        if _memory_deletion_event(
                            con,
                            record_id=record.record_id,
                        ) is not None:
                            raise ValueError("memory record was deleted and cannot be replayed")
                        final_record = self._resolve_conflict_in_transaction(con, record)
                        event = AgentEvent.create(
                            stream_id=stream_id,
                            kind="memory.recorded",
                            payload=final_record.to_dict(),
                            idempotency_key=event_idempotency_key,
                            actor=actor,
                        )
                        appended = self.state_store.append_in_transaction(
                            con,
                            event,
                            strict_idempotency=False,
                        )
                        if not appended.succeeded():
                            raise RuntimeError(
                                appended.error or "agent memory event append did not succeed"
                            )
                        self._save_record_row(con, final_record)
                    publish([appended.event])
                    return final_record, False, appended.event
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                con.close()


        saved_record, duplicate, persisted_event = retry_busy(
            _do_record,
            retries=5,
            base_delay_seconds=0.02,
        )
        return saved_record, duplicate, persisted_event

    def _resolve_conflict_in_transaction(self, con: Any, record: MemoryRecord) -> MemoryRecord:
        """Resolve high-confidence contradictions while write lock is held."""
        if record.status not in (MemoryStatus.ACTIVE, MemoryStatus.CONFIRMED):
            return record
        scope_value = record.scope.value if hasattr(record.scope, "value") else str(record.scope)
        rows = con.execute(
            """
            SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source,
                   evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id,
                   quarantine_reason, provenance, created_at, updated_at, expires_at
            FROM agent_memory_records
            WHERE scope = ? AND scope_id = ? AND key = ?
              AND status IN (?, ?)
            ORDER BY updated_at DESC
            """,
            (
                scope_value,
                record.scope_id,
                record.key,
                MemoryStatus.ACTIVE.value,
                MemoryStatus.CONFIRMED.value,
            ),
        ).fetchall()
        for row in rows:
            try:
                existing = self._row_to_record(row)
            except (TypeError, ValueError, OverflowError):
                continue
            if not isinstance(existing.provenance, Mapping):
                continue
            if not _memory_conflict_context_matches(existing, record):
                continue
            if existing.confidence >= 0.8 and record.confidence >= 0.8 and existing.value != record.value:
                return record.with_status(
                    MemoryStatus.QUARANTINED,
                    reason=f"Conflicting high-confidence record exists: {existing.record_id}",
                )
        return record

    def _auto_link_record(self, record: MemoryRecord, actor: str = "agent") -> None:
        """Automatically create entity relations for recorded memory items."""
        try:
            scope = getattr(record.scope, "value", record.scope)
            provenance = record.provenance if isinstance(record.provenance, Mapping) else {}
            root = provenance.get("root")
            if not isinstance(root, str):
                return
            root = _canonical_relation_root(root)
            repository_id = _canonical_relation_repository_id(provenance.get("repository_id"))
            relation_metadata: dict[str, Any] = {
                "root": root,
                "scope": scope if isinstance(scope, str) else "",
                "scope_id": record.scope_id,
                "provenance": {"repository_id": repository_id},
            }
            for source, relation, target, weight in self._auto_link_specs(record):
                self.record_relation(
                    source=source,
                    relation=relation,
                    target=target,
                    root=root,
                    repository_id=repository_id,
                    weight=weight,
                    metadata=relation_metadata,
                    actor=actor,
                )
        except Exception:
            pass

    def _save_record_mutation(self, record: MemoryRecord, event: AgentEvent) -> MemoryRecord:
        """Persist a memory mutation and its event in the durable transaction."""
        if not self.state_store.enabled:
            self._save_record(record)
            return record

        self._init_table()
        con = connect_sqlite(self.state_store.db_path, isolation_level=None)
        try:
            # T08 contract: enter publication before BEGIN; projection, cursor, and
            # outbox event commit together; publish only the committed row.
            with self.state_store.ordered_event_publication(con) as publish:
                with write_transaction(con, rollback_label="agent memory"):
                    appended = self.state_store.append_in_transaction(
                        con,
                        event,
                        strict_idempotency=False,
                    )
                    self._save_record_row(con, record)
                publish([appended.event])
            return record
        except Exception:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()
    @staticmethod
    def _auto_link_specs(record: MemoryRecord) -> list[tuple[str, str, str, float]]:
        specs: list[tuple[str, str, str, float]] = []
        if record.key:
            specs.append((record.record_id, "defines", record.key, record.confidence))
        if record.scope_id:
            specs.append((record.record_id, "scoped_in", record.scope_id, 1.0))
        text_corpus = f"{record.key or ''} {record.value or ''}"
        matches = set(re.findall(r"\b[\w\-./\\]+\.(?:py|js|ts|tsx|jsx|go|rs|cs|java|cpp|h|json|toml|yaml|md)\b", text_corpus))
        source_ent = record.key or record.record_id
        for target_path in list(matches)[:10]:
            norm_path = target_path.replace("\\", "/").strip("./")
            if norm_path and norm_path != source_ent:
                specs.append((source_ent, "targets", norm_path, 0.8))
        if isinstance(record.provenance, dict) and "relations" in record.provenance:
            for rel in record.provenance["relations"]:
                if isinstance(rel, dict) and "target" in rel and "relation" in rel:
                    specs.append((
                        str(rel.get("source", source_ent)),
                        str(rel["relation"]),
                        str(rel["target"]),
                        float(rel.get("weight", 1.0)),
                    ))
        return specs

    def promote(
        self,
        record_id: str,
        target_scope: AgentScope,
        *,
        approver: str,
        scope: AgentScope | str | None = None,
        scope_id: str | None = None,
        root: str | None = None,
        repository_id: str | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        clone_id: str | None = None,
        worktree_id: str | None = None,
        branch: str | None = None,
    ) -> MemoryRecord:
        if target_scope == AgentScope.GLOBAL and approver != "user":
            raise ApprovalRequiredError("global promotion requires user approval")
        current = self.get(
            record_id,
            scope=scope,
            scope_id=scope_id,
            root=root,
            repository_id=repository_id,
            task_id=task_id,
            session_id=session_id,
            clone_id=clone_id,
            worktree_id=worktree_id,
            branch=branch,
        )
        if not current:
            raise KeyError(f"Memory record {record_id} not found")
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        if target_scope is AgentScope.REPOSITORY:
            raise ValueError("repository memory must be published through canonical Git knowledge")

        promoted = current.with_scope(target_scope, MemoryStatus.CONFIRMED)
<<<<<<< HEAD
<<<<<<< HEAD
        if current.provenance.get("_agent_project_scope") and target_scope is not current.scope:
            raise ValueError("Git-backed scoped memory must retain its canonical task or branch scope")
        project_id = self._publish_canonical_memory_lifecycle(promoted)
        if project_id is None:
            project_id = self._publish_canonical_scoped_memory(promoted)
=======
        if target_scope is AgentScope.REPOSITORY and self._canonical_project_memory_root(current):
            raise ValueError("repository memory must be published through canonical Git knowledge")

        promoted = current.with_scope(target_scope, MemoryStatus.CONFIRMED)
        project_id = self._publish_canonical_scoped_memory(promoted)
>>>>>>> codex/pr9-v4-clean-publish
=======
        project_id = self._publish_canonical_scoped_memory(promoted)
>>>>>>> codex/pr9-v4-completion
=======
        project_id = self._publish_canonical_scoped_memory(promoted)
>>>>>>> codex/pr9-v4-final-publish-20261130
        if project_id:
            provenance = dict(promoted.provenance)
            provenance["_agent_project_scope"] = {
                "version": 2,
                "repo_root": str(Path(provenance["root"]).resolve()),
                "project_id": project_id,
            }
            promoted = replace(promoted, provenance=provenance)
        event = AgentEvent.create(
            stream_id=f"memory:{target_scope.value}:{promoted.key or promoted.record_id}",
            kind="memory.promoted",
            payload={"record_id": record_id, "from_scope": current.scope.value, "to_scope": target_scope.value, "approver": approver},
            idempotency_key=f"promote_{record_id}_{target_scope.value}",
            actor=approver,
        )
        return self._save_record_mutation(promoted, event)

    def quarantine(
        self,
        record_id: str,
        reason: str,
        *,
        actor: str,
        scope: AgentScope | str | None = None,
        scope_id: str | None = None,
        root: str | None = None,
        repository_id: str | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        clone_id: str | None = None,
        worktree_id: str | None = None,
        branch: str | None = None,
    ) -> MemoryRecord:
        identity = {
            "scope": scope,
            "scope_id": scope_id,
            "root": root,
            "repository_id": repository_id,
            "task_id": task_id,
            "session_id": session_id,
            "clone_id": clone_id,
            "worktree_id": worktree_id,
            "branch": branch,
        }
        authorised = self.get(record_id, **identity)
        if authorised is None:
            raise KeyError(f"Memory record {record_id} not found")
        quarantined = authorised.with_status(MemoryStatus.QUARANTINED, reason=reason)
        project_id = self._publish_canonical_memory_lifecycle(quarantined)
        if project_id:
            provenance = dict(quarantined.provenance)
            provenance["_agent_project_scope"] = {
                **dict(provenance.get("_agent_project_scope", {})),
                "version": 2,
                "repo_root": str(Path(provenance["root"]).resolve()),
                "project_id": project_id,
            }
            quarantined = replace(quarantined, provenance=provenance)
        if not self.state_store.enabled or not self.state_store.db_path.exists():
<<<<<<< HEAD
            self._save_record(quarantined)
=======
            quarantined = authorised.with_status(MemoryStatus.QUARANTINED, reason=reason)
            self._publish_canonical_scoped_memory(quarantined)
>>>>>>> codex/pr9-v4-final-publish-20261130
            return quarantined
        self._init_table()
        quarantined = authorised.with_status(MemoryStatus.QUARANTINED, reason=reason)
        self._publish_canonical_scoped_memory(quarantined)

        def _do_quarantine() -> tuple[MemoryRecord, AgentEvent | None]:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                with self.state_store.ordered_event_publication(con) as publish:
                    with write_transaction(con, rollback_label="agent memory quarantine"):
                        row = con.execute(
                            """
                            SELECT record_id, kind, scope, scope_id, key, value, status,
                                   confidence, source, evidence_ids, sensitivity,
                                   contradicts_record_id, supersedes_record_id,
                                   quarantine_reason, provenance, created_at, updated_at,
                                   expires_at
                            FROM agent_memory_records
                            WHERE record_id = ?
                            """,
                            (record_id,),
                        ).fetchone()
                        current = self._row_to_record(row) if row is not None else authorised
                        if (
                            current.scope != authorised.scope
                            or current.scope_id != authorised.scope_id
                        ):
                            raise KeyError(f"Memory record {record_id} not found")
                        event = AgentEvent.create(
                            stream_id=_memory_event_stream_id(
                                current.scope,
                                current.scope_id,
                                current.key or current.record_id,
                            ),
                            kind="memory.quarantined",
                            payload={"record_id": record_id, "reason": reason},
                            idempotency_key=(
                                f"quar_{record_id}_"
                                f"{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:16]}"
                            ),
                            actor=actor,
                        )
                        appended = self.state_store.append_in_transaction(
                            con,
                            event,
                            strict_idempotency=False,
                        )
                        self._save_record_row(con, quarantined)
                    persisted_event = appended.event
                    publish([persisted_event] if persisted_event is not None else [])
                    return quarantined, persisted_event
            finally:
                con.close()

        quarantined, _event = retry_busy(
            _do_quarantine,
            retries=5,
            base_delay_seconds=0.02,
        )
        return quarantined

    @staticmethod
    def _normalise_path(value: str) -> str:
        return os.path.normcase(os.path.normpath(str(value).replace("\\", "/"))).replace("\\", "/")

    @classmethod
    def _canonical_repo_path(cls, root: str, value: str) -> str:
        root_abs = os.path.normcase(os.path.abspath(os.path.normpath(str(root).replace("\\", "/"))))
        raw_path = str(value).replace("\\", "/")
        path_abs = os.path.normcase(
            os.path.abspath(
                os.path.normpath(raw_path if os.path.isabs(raw_path) else os.path.join(root_abs, raw_path))
            )
        )
        return os.path.normcase(os.path.relpath(path_abs, root_abs)).replace("\\", "/")

    @classmethod
    def _paths_overlap(cls, left: str, right: str, *, root: str = "") -> bool:
        if root:
            return cls._canonical_repo_path(root, left) == cls._canonical_repo_path(root, right)
        return cls._normalise_path(left).strip("/") == cls._normalise_path(right).strip("/")

    def mark_stale_for_revision(self, root: str, revision: str, changed_paths: Collection[str] | None) -> int:
        """Atomically stale matching memories; transition or event errors roll back the batch."""
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return 0

        raw_changed_paths: Collection[str]
        if isinstance(changed_paths, str):
            raw_changed_paths = (changed_paths,)
        else:
            raw_changed_paths = changed_paths or ()
        changed_values: list[str] = []
        seen_paths: set[str] = set()
        for path in raw_changed_paths:
            if path is None or not str(path).strip() or str(path).strip().lower() == "none":
                continue
            normalized_path = self._canonical_repo_path(root, str(path))
            if normalized_path in seen_paths:
                continue
            seen_paths.add(normalized_path)
            changed_values.append(normalized_path)
            if len(changed_values) >= _MAX_STALE_CHANGED_PATHS:
                break
        changed = tuple(changed_values)
        if not changed:
            return 0

        changed_placeholders = ", ".join("?" for _ in changed)
        revision_sql = (
            "json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, "
            "'$.repository_revision')"
        )
        path_refs_sql = (
            "CASE "
            "WHEN json_valid(provenance) AND json_type(provenance, '$.path_refs') = 'array' "
            "THEN json_extract(provenance, '$.path_refs') "
            "WHEN json_valid(provenance) AND json_type(provenance, '$.path_refs') = 'text' "
            "THEN json_array(json_extract(provenance, '$.path_refs')) "
            "ELSE '[]' END"
        )
        select_sql = f"""
            SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source,
                   evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id,
                   quarantine_reason, provenance, created_at, updated_at, expires_at
            FROM agent_memory_records
            WHERE scope = ?
              AND status <> ?
              AND {_CONTEXT_ROOT_SQL} = ?
              AND COALESCE({revision_sql}, '') <> ?
              AND EXISTS (
                  SELECT 1
                  FROM json_each({path_refs_sql}) AS path_ref
                  WHERE canonical_repo_path(path_ref.value, ?) IN ({changed_placeholders})
              )
        """
        select_params = (
            AgentScope.REPOSITORY.value,
            MemoryStatus.STALE.value,
            _normalise_scope_root(root),
            str(revision),
            root,
            *changed,
        )

        def _mark_batch() -> tuple[int, list[AgentEvent]]:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            published_events: list[AgentEvent] = []
            stale_count = 0
            try:
                # SQLite evaluates these UDFs for every candidate row.
                # Repository roots often repeat across hundreds of thousands
                # of records; do not normalize the same root on every row.
                scope_roots: dict[str, str] = {}

                def canonical_scope_root_cached(value: Any) -> str:
                    if not value:
                        return ""
                    key = str(value)
                    cached = scope_roots.get(key)
                    if cached is not None:
                        return cached
                    normalized = _normalise_scope_root(key)
                    if len(scope_roots) >= 64:
                        scope_roots.clear()
                    scope_roots[key] = normalized
                    return normalized

                def canonical_repo_path_fast(value: Any, repo_root: Any) -> str:
                    if value is None:
                        return ""
                    raw = str(value).replace("\\", "/")
                    # The common case is already a normalized relative path.
                    # Avoid abspath/normpath/relpath and root normalization for
                    # every row. All other inputs must use the canonical path
                    # resolver so traversal, absolute paths and Windows drives
                    # preserve existing matching semantics.
                    if (
                        raw
                        and not raw.startswith("/")
                        and ":" not in raw
                        and all(part not in {"", ".", ".."} for part in raw.split("/"))
                        and not os.path.isabs(raw)
                    ):
                        return os.path.normcase(raw).replace("\\", "/")
                    return self._canonical_repo_path(str(repo_root), str(value))

                con.create_function("canonical_scope_root", 1, canonical_scope_root_cached)
                con.create_function("canonical_repo_path", 2, canonical_repo_path_fast)
                with self.state_store.ordered_event_publication(con) as publish:
                    with write_transaction(
                        con,
                        max_duration_seconds=5.0,
                        rollback_label="agent memory revision",
                    ):
                        rows = con.execute(select_sql, select_params).fetchall()
                        for row in rows:
                            current = self._row_to_record(row)

                            original = current.to_dict()
                            updated_provenance = dict(current.provenance)
                            updated_provenance["staled_by_revision"] = str(revision)
                            updated_provenance["staled_changed_paths"] = list(changed)[:32]
                            updated_provenance["superseded_metadata"] = original
                            stale = replace(
                                current,
                                status=MemoryStatus.STALE,
                                quarantine_reason=f"Repository revision changed to {revision}",
                                provenance=updated_provenance,
                                updated_at=time.time(),
                            )
                            provenance_raw = row[14]
                            update = con.execute(
                                """
                                UPDATE agent_memory_records
                                SET status = ?, quarantine_reason = ?, provenance = ?, updated_at = ?
                                WHERE record_id = ? AND status = ? AND updated_at = ? AND provenance = ?
                                """,
                                (
                                    stale.status.value,
                                    stale.quarantine_reason,
                                    json_dumps(stale.provenance),
                                    stale.updated_at,
                                    current.record_id,
                                    current.status.value,
                                    current.updated_at,
                                    provenance_raw,
                                ),
                            )
                            if update.rowcount != 1:
                                continue

                            event = AgentEvent.create(
                                stream_id=_memory_event_stream_id(
                                    current.scope,
                                    current.scope_id,
                                    current.key or current.record_id,
                                ),
                                kind="memory.staled",
                                payload={
                                    "record_id": current.record_id,
                                    "root": root,
                                    "revision": str(revision),
                                    "changed_paths": list(changed)[:32],
                                },
                                idempotency_key=f"stale_{current.record_id}_{revision}",
                                actor="system",
                            )
                            append_result = self.state_store.append_in_transaction(
                                con,
                                event,
                                strict_idempotency=False,
                            )
                            if not append_result.duplicate:
                                published_events.append(append_result.event)
                            stale_count += 1
                    publish(published_events)
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                con.close()
            return stale_count, published_events

        stale_count, _published_events = retry_busy(_mark_batch, retries=5, base_delay_seconds=0.02)
        return stale_count

    def diagnostic_summary(
        self,
        *,
        id_limit: int = 8,
        root: str | None = None,
        coordination_id: str = "",
        task_id: str | None = None,
        session_id: str | None = None,
        clone_id: str | None = None,
        worktree_id: str | None = None,
        branch: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Return request-scoped excluded-memory counts with bounded newest IDs."""
        statuses = (
            MemoryStatus.STALE.value,
            MemoryStatus.QUARANTINED.value,
            MemoryStatus.REJECTED.value,
            MemoryStatus.SUPERSEDED.value,
        )
        summary = {status: {"count": 0, "ids": []} for status in statuses}
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return summary
        self._init_table()
        capped_limit = max(0, min(32, int(id_limit)))
        request_scope_provided = any(
            value is not None for value in (root, task_id, session_id, clone_id, worktree_id, branch)
        )
        request_scope_provided = request_scope_provided or bool(coordination_id)
        con = connect_sqlite(self.state_store.db_path)
        try:
            con.create_function(
                "canonical_scope_root",
                1,
                lambda value: _normalise_scope_root(str(value)) if value else "",
            )
            scope_sql = ""
            scope_params: list[Any] = []
            if request_scope_provided:
                scope_sql, scope_params = _context_scope_sql(
                    root=root or "",
                    coordination_id=coordination_id,
                    task_id=task_id or "",
                    session_id=session_id or "",
                    clone_id=clone_id or "",
                    worktree_id=worktree_id or "",
                    branch=branch or "",
                )
            for status in statuses:
                where = "status = ? AND (expires_at IS NULL OR expires_at > ?)"
                params: list[Any] = [status, time.time()]
                if scope_sql:
                    where += f" AND {scope_sql}"
                    params.extend(scope_params)
                count_row = con.execute(
                    f"SELECT COUNT(1) FROM agent_memory_records WHERE {where}", tuple(params)
                ).fetchone()
                summary[status]["count"] = int(count_row[0]) if count_row else 0
                if capped_limit:
                    rows = con.execute(
                        f"SELECT record_id FROM agent_memory_records WHERE {where} "
                        "ORDER BY updated_at DESC LIMIT ?",
                        (*params, capped_limit),
                    ).fetchall()
                    summary[status]["ids"] = [str(row[0]) for row in rows]

        finally:
            con.close()
        return summary

    def get(
        self,
        record_id: str,
        *,
        include_expired: bool = False,
        scope: AgentScope | str | None = None,
        scope_id: str | None = None,
        root: str | None = None,
        repository_id: str | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        clone_id: str | None = None,
        worktree_id: str | None = None,
        branch: str | None = None,
    ) -> MemoryRecord | None:
        requested_scope = AgentScope.parse(scope).value if scope is not None else ""
<<<<<<< HEAD
        canonical_lookup = requested_scope in {
            AgentScope.REPOSITORY.value, AgentScope.TASK.value, AgentScope.BRANCH.value,
        } or bool(str(task_id or "").strip() or str(branch or "").strip())
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            if canonical_lookup:
                return self._get_canonical_scoped_memory(
                    record_id,
                    scope=scope,
                    scope_id=scope_id,
                    root=root,
                    repository_id=repository_id,
                    task_id=task_id,
                    session_id=session_id,
                    clone_id=clone_id,
                    worktree_id=worktree_id,
                    branch=branch,
                    include_expired=include_expired,
                )
=======
        if not self.state_store.enabled:
>>>>>>> codex/pr9-v4-final-publish-20261130
            return None
        if record_id and root and (
            task_id or branch or scope in (AgentScope.REPOSITORY, AgentScope.TASK, AgentScope.BRANCH)
        ):
            records = self._canonical_project_memory(
                root=root,
                scope=scope or (AgentScope.TASK if task_id else AgentScope.BRANCH if branch else AgentScope.REPOSITORY),
                scope_id=str(scope_id or task_id or branch or repository_id or ""),
                repository_id=str(repository_id or ""), task_id=str(task_id or ""),
                branch=str(branch or ""), record_id=record_id, key=None, query=None,
                status=None, kind=None, include_expired=include_expired, limit=1,
            )
            if records:
                return records[0]
        if not self.state_store.db_path.exists():
            if not (root or repository_id or task_id or branch or scope in (AgentScope.REPOSITORY, AgentScope.TASK, AgentScope.BRANCH)):
                return None
            records = self._canonical_project_memory(
                root=root or "", scope=scope or (AgentScope.TASK if task_id else AgentScope.BRANCH if branch else AgentScope.REPOSITORY),
                scope_id=str(scope_id or task_id or branch or repository_id or ""),
                repository_id=str(repository_id or ""), task_id=str(task_id or ""),
                branch=str(branch or ""), record_id=record_id, key=None, query=None,
                status=None, kind=None, include_expired=include_expired, limit=1,
            )
            return records[0] if records else None
        if (
            requested_scope == AgentScope.SESSION.value
            and not str(session_id or "").strip()
            and str(scope_id or "").strip()
        ):
            session_id = str(scope_id).strip()
        if (
            requested_scope == AgentScope.REPOSITORY.value
            or (not requested_scope and str(repository_id or "").strip())
        ) and not str(repository_id or "").strip():
            return None
        if canonical_lookup:
            canonical_record = self._get_canonical_scoped_memory(
                record_id,
                scope=scope,
                scope_id=scope_id,
                root=root,
                repository_id=repository_id,
                task_id=task_id,
                session_id=session_id,
                clone_id=clone_id,
                worktree_id=worktree_id,
                branch=branch,
                include_expired=include_expired,
            )
            if canonical_record is not None:
                return canonical_record
        if any(value is not None for value in (scope, scope_id, root, repository_id)) or any(
            str(value or "").strip() for value in (task_id, session_id, clone_id, worktree_id, branch)
        ):
            records = self.find(
                scope=scope,
                record_id=record_id,
                scope_id=scope_id,
                root=root,
                repository_id=repository_id,
                task_id=task_id,
                session_id=session_id,
                clone_id=clone_id,
                worktree_id=worktree_id,
                branch=branch,
                include_expired=include_expired,
                semantic=False,
                limit=1,
            )
            record = next((
                candidate for candidate in records
                if not canonical_lookup or (
                    not candidate.provenance.get("_agent_project_scope")
                    and candidate.kind in {MemoryKind.FINDING, MemoryKind.HYPOTHESIS}
                )
            ), None)
            if requested_scope == AgentScope.GLOBAL.value and record is not None:
                # Direct lookup must provide every stored owner identity. This
                # does not constrain intentional cross-project GLOBAL context
                # sharing; explicit provenance constraints still apply.
                if str(record.scope_id or "").strip():
                    return None
                for identity_key, requested_identity in (
                    ("root", root), ("repository_id", repository_id),
                    ("task_id", task_id), ("session_id", session_id),
                    ("clone_id", clone_id), ("worktree_id", worktree_id),
                    ("branch", branch),
                ):
                    stored_identity = str(record.provenance.get(identity_key) or "").strip()
                    if stored_identity and not str(requested_identity or "").strip():
                        return None
            return record
        self._init_table()
        con = connect_sqlite(self.state_store.db_path)
        try:
            sql = (
                "SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source, "
                "evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id, "
                "quarantine_reason, provenance, created_at, updated_at, expires_at "
                "FROM agent_memory_records WHERE record_id = ? AND scope = ? AND scope_id = '' "
                "AND sensitivity = 'normal' "
                "AND COALESCE(json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.root'), '') = '' "
                "AND COALESCE(json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.repository_id'), '') = '' "
                "AND COALESCE(json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.task_id'), '') = '' "
                "AND COALESCE(json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.session_id'), '') = '' "
                "AND COALESCE(json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.clone_id'), '') = '' "
                "AND COALESCE(json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.worktree_id'), '') = '' "
                "AND COALESCE(json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.branch'), '') = '' "
                "AND (value IS NULL OR value = '' OR json_valid(value)) "
                "AND (evidence_ids IS NULL OR evidence_ids = '' OR "
                "json_type(CASE WHEN json_valid(evidence_ids) THEN evidence_ids ELSE 'null' END) = 'array') "
                "AND (provenance IS NULL OR provenance = '' OR "
                "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE 'null' END) = 'object')"
            )
            params: list[Any] = [record_id, AgentScope.GLOBAL.value]
            if not include_expired:
                sql += " AND (expires_at IS NULL OR expires_at > ?)"
                params.append(time.time())
            row = con.execute(sql, tuple(params)).fetchone()
            if not row:
                return None
            try:
                record = self._row_to_record(row)
            except (TypeError, ValueError, OverflowError):
                return None
            return _sanitise_memory_record(record, reject_sensitive=False)
        finally:
            con.close()

    def _canonical_project_memory(
        self,
        *,
        root: str,
        scope: AgentScope | None,
        scope_id: str,
        repository_id: str,
        task_id: str,
        branch: str,
        record_id: str | None,
        key: str | None,
        query: str | None,
        status: MemoryStatus | str | None,
        kind: MemoryKind | str | None,
        include_expired: bool,
        limit: int,
    ) -> list[MemoryRecord]:
        if not root:
            return []
        from .repo_knowledge import RepoKnowledgeStore
        from .repo_project_memory import list_project_memory

        try:
            project_root = Path(root).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            return []
        if not (project_root / ".local-ai-hub" / "project.json").is_file():
            return []
        repo = RepoKnowledgeStore(project_root)
        manifest, _ = repo.manifest()
        project_id = str(manifest["project_id"])
        if repository_id and repository_id != project_id:
            return []
        scope_map = {
            "project": AgentScope.REPOSITORY,
            "task": AgentScope.TASK,
            "branch": AgentScope.BRANCH,
        }
        kind_map = {
            "fact": MemoryKind.FACT,
            "decision": MemoryKind.DECISION,
            "rule": MemoryKind.CONVENTION,
            "negative_knowledge": MemoryKind.GOTCHA,
            "pattern": MemoryKind.PLAYBOOK,
        }
        wanted_scope = scope
        wanted_id = scope_id or task_id or branch
        if wanted_scope is None:
            if task_id:
                wanted_scope = AgentScope.TASK
            elif branch:
                wanted_scope = AgentScope.BRANCH
            elif root or repository_id:
                wanted_scope = AgentScope.REPOSITORY
        if wanted_scope is AgentScope.REPOSITORY:
            wanted_scope_name = "project"
        elif wanted_scope is not None:
            wanted_scope_name = wanted_scope.value
        else:
            wanted_scope_name = ""
        wanted_kind = kind.value if hasattr(kind, "value") else str(kind or "")
        wanted_status = status.value if hasattr(status, "value") else str(status or "")
        now = time.time()
        records: list[MemoryRecord] = []
        for envelope in list_project_memory(project_root):
            payload = envelope["payload"]
            memory_kind = kind_map.get(str(payload["kind"]))
            memory_scope = scope_map.get(str(payload["scope"]))
            memory_scope_id = str(payload.get("scope_id", ""))
            if memory_kind is None or memory_scope is None:
                continue
            if record_id and payload["record_id"] != record_id:
                continue
            if wanted_scope_name and payload["scope"] != wanted_scope_name:
                continue
            if wanted_id and memory_scope_id != wanted_id:
                continue
            if task_id and (memory_scope is not AgentScope.TASK or memory_scope_id != task_id):
                continue
            if branch and (memory_scope is not AgentScope.BRANCH or memory_scope_id != branch):
                continue
            if key is not None and payload["key"] != key:
                continue
            if wanted_kind and memory_kind.value != wanted_kind:
                continue
            if query and query.casefold() not in (
                f"{payload['key']} {json_dumps(payload['value'], ensure_ascii=False)}".casefold()
            ):
                continue
            if not include_expired and payload.get("expires_at") is not None and payload["expires_at"] <= now:
                continue
            memory_status = MemoryStatus(payload.get("status", MemoryStatus.ACTIVE.value))
            if wanted_status and memory_status.value != wanted_status:
                continue
            provenance = dict(envelope.get("provenance", {}))
            provenance.update({
                "root": str(project_root),
                "repository_id": project_id,
                "_agent_project_scope": {
                    "version": 2, "repo_root": str(project_root), "project_id": project_id,
                },
            })
            for identity_key, identity_value in (("task_id", task_id), ("branch", branch)):
                if identity_value:
                    provenance[identity_key] = identity_value
            evidence_ids = tuple(
                str(item["path"]) for item in envelope.get("evidence", [])
                if isinstance(item, Mapping) and isinstance(item.get("path"), str)
            )
            records.append(_sanitise_memory_record(MemoryRecord(
                record_id=str(payload["record_id"]),
                kind=memory_kind,
                scope=memory_scope,
                scope_id=memory_scope_id,
                key=str(payload["key"]),
                value=payload["value"],
                confidence=payload.get("confidence", 1.0),
                status=memory_status,
                source=str(payload.get("source", "agent")),
                evidence_ids=evidence_ids,
                sensitivity="normal",
                contradicts_record_id=payload.get("contradicts_record_id"),
                supersedes_record_id=payload.get("supersedes_record_id"),
                quarantine_reason=payload.get("quarantine_reason"),
                provenance=provenance,
                created_at=payload.get("created_at", 0.0),
                updated_at=payload.get("updated_at", 0.0),
                expires_at=payload.get("expires_at"),
            ), reject_sensitive=False))
        return sorted(records, key=lambda item: (item.updated_at, item.record_id), reverse=True)[:limit]

    @contextmanager
    def task_retrieval_scope(self, goal: str, *, root: str, task_id: str):
        """Apply goal relevance only within this request's exact memory identity."""
        identity = (_normalise_scope_root(root), str(task_id).strip())
        token = _TASK_MEMORY_QUERY.set((self, identity, _goal_words(str(goal or ""))))
        try:
            yield
        finally:
            _TASK_MEMORY_QUERY.reset(token)

    def task_relevance_score(self, record: MemoryRecord, goal: str, *, task_id: str) -> int:
        """Rank a scoped, already validated task candidate without mutating it."""
        return _task_memory_relevance(
            record.kind.value, record.scope.value, record.scope_id, record.key,
            json_dumps(record.value, ensure_ascii=False), _goal_words(goal), task_id,
        )

    def find_for_context(
        self,
        *,
        root: str = "",
        task_id: str = "",
        session_id: str = "",
        clone_id: str = "",
        worktree_id: str = "",
        branch: str = "",
        coordination_id: str | None = None,
        include_kinds: Collection[str] = (),
        limit: int = 20,
    ) -> list[MemoryRecord]:
        """Find bounded memory for exact context identity; GLOBAL belongs to the owner; declared project and session scopes remain distinct."""
        if not self.state_store.enabled:
            return []
        if not self.state_store.db_path.exists():
            return []
        self._init_table()
        scope_sql, scope_params = _context_scope_sql(
            root=root,
            task_id=task_id,
            session_id=session_id,
            clone_id=clone_id,
            worktree_id=worktree_id,
            branch=branch,
            coordination_id=str(coordination_id or "").strip(),
        )
        sql = (
            "SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source, "
            "evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id, "
            "quarantine_reason, provenance, created_at, updated_at, expires_at "
                "FROM agent_memory_records WHERE sensitivity = 'normal' "
                "AND status IN (?, ?) AND (expires_at IS NULL OR expires_at > ?) "
                "AND (source != ? OR status = ?) "
            f"AND {scope_sql} "
            "AND (value IS NULL OR value = '' OR json_valid(value)) "
            "AND (evidence_ids IS NULL OR evidence_ids = '' OR "
            "json_type(CASE WHEN json_valid(evidence_ids) THEN evidence_ids ELSE 'null' END) = 'array') "
            "AND (provenance IS NULL OR provenance = '' OR "
            "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE 'null' END) = 'object') "
            "AND typeof(confidence) IN ('integer', 'real') "
            "AND typeof(created_at) IN ('integer', 'real') "
            "AND typeof(updated_at) IN ('integer', 'real') "
            "AND (expires_at IS NULL OR typeof(expires_at) IN ('integer', 'real')) "
            f"AND kind IN ({', '.join('?' for _ in MemoryKind)})"
            f" AND NOT (scope IN (?, ?, ?) AND kind IN ({', '.join('?' for _ in _CANONICAL_PROJECT_MEMORY_KINDS)}) "
            f"AND status IN ({', '.join('?' for _ in _CANONICAL_PROJECT_MEMORY_STATUSES)}))"
        )
        params: list[Any] = [
            MemoryStatus.ACTIVE.value,
            MemoryStatus.CONFIRMED.value,
            time.time(),
            "consistency_guard",
            MemoryStatus.CONFIRMED.value,
            *scope_params,
            *(kind.value for kind in MemoryKind),
            AgentScope.REPOSITORY.value, AgentScope.TASK.value, AgentScope.BRANCH.value,
            *_CANONICAL_PROJECT_MEMORY_KINDS,
            *_CANONICAL_PROJECT_MEMORY_STATUSES,
        ]
        kinds = tuple(
            kind.value if hasattr(kind, "value") else str(kind).strip().lower()
            for kind in include_kinds
            if str(kind).strip()
        )
        if kinds:
            placeholders = ", ".join("?" for _ in kinds)
            sql += f" AND kind IN ({placeholders})"
            params.extend(kinds)
        bound_query = _TASK_MEMORY_QUERY.get()
        identity = (_normalise_scope_root(root), str(task_id).strip())
        goal_terms = (
            bound_query[2]
            if bound_query is not None and bound_query[0] is self and bound_query[1] == identity
            else None
        )
        relevance_expression = "task_memory_relevance(kind,scope,scope_id,key,value)"
        if goal_terms is not None:
            sql += f" AND {relevance_expression} > 0 ORDER BY {relevance_expression} DESC, updated_at DESC, record_id ASC LIMIT ?"
        else:
            sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(20, _bounded_memory_limit(limit, 20))))
        con = connect_sqlite(self.state_store.db_path)
        try:
            if goal_terms is not None:
                con.create_function(
                    "task_memory_relevance", 5,
                    lambda kind, scope, scope_id, key, value: _task_memory_relevance(
                        kind, scope, scope_id, key, value, goal_terms, str(task_id).strip(),
                    ),
                    deterministic=True,
                )
            con.create_function(
                "canonical_scope_root",
                1,
                lambda value: _normalise_scope_root(str(value)) if value else "",
            )
            records: list[MemoryRecord] = []
            for row in con.execute(sql, tuple(params)).fetchall():
                try:
                    record = self._row_to_record(row)
                except (TypeError, ValueError, OverflowError):
                    continue
                if not isinstance(record.provenance, Mapping):
                    continue
                if any(not isinstance(evidence_id, str) for evidence_id in record.evidence_ids):
                    continue
                records.append(_sanitise_memory_record(record, reject_sensitive=False))
            return records
        finally:
            con.close()

    def find(
        self,
        scope: AgentScope | None = None,
        key: str | None = None,
        query: str | None = None,
        status: MemoryStatus | None = None,
        limit: int = 100,
        *,
        include_expired: bool = False,
        include_all_scopes: bool = False,
        semantic: bool = True,
        services: Any = None,
        min_score: float = 0.1,
        record_id: str | None = None,
        scope_id: str | None = None,
        root: str | None = None,
        repository_id: str | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        clone_id: str | None = None,
        worktree_id: str | None = None,
        branch: str | None = None,
        kind: MemoryKind | str | None = None,
    ) -> list[MemoryRecord]:
        scope = AgentScope.parse(scope) if scope is not None else None
        if not self.state_store.enabled:
            return []
        if not self.state_store.db_path.exists():
            return []
        self._init_table()
        sql = (
            "SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source, "
            "evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id, "
            "quarantine_reason, provenance, created_at, updated_at, expires_at "
            "FROM agent_memory_records WHERE sensitivity = 'normal' "
            "AND (value IS NULL OR value = '' OR json_valid(value)) "
            "AND (evidence_ids IS NULL OR evidence_ids = '' OR "
            "json_type(CASE WHEN json_valid(evidence_ids) THEN evidence_ids ELSE 'null' END) = 'array') "
            "AND (provenance IS NULL OR provenance = '' OR "
            "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE 'null' END) = 'object') "
            f"AND NOT (scope IN (?, ?, ?) AND kind IN ({', '.join('?' for _ in _CANONICAL_PROJECT_MEMORY_KINDS)}) "
            f"AND status IN ({', '.join('?' for _ in _CANONICAL_PROJECT_MEMORY_STATUSES)}))"
        )
        params: list[Any] = [
            AgentScope.REPOSITORY.value, AgentScope.TASK.value, AgentScope.BRANCH.value,
            *_CANONICAL_PROJECT_MEMORY_KINDS,
            *_CANONICAL_PROJECT_MEMORY_STATUSES,
        ]
        scope_val: str | None = None
        task_id_val = str(task_id or "").strip()
        session_id_val = str(session_id or "").strip()
        clone_id_val = str(clone_id or "").strip()
        worktree_id_val = str(worktree_id or "").strip()
        branch_val = str(branch or "").strip()
        scope_id_val = str(scope_id or "").strip()
        root = str(root or "").strip()
        repository_id = str(repository_id or "").strip()
        identity_scopes = [
            (task_id_val, AgentScope.TASK.value),
            (session_id_val, AgentScope.SESSION.value),
            (clone_id_val, AgentScope.CLONE.value),
            (worktree_id_val, AgentScope.WORKTREE.value),
            (branch_val, AgentScope.BRANCH.value),
        ]
        identity_scopes = [(value, scope_name) for value, scope_name in identity_scopes if value]
        identity_fields = {
            AgentScope.TASK.value: "task_id",
            AgentScope.SESSION.value: "session_id",
            AgentScope.CLONE.value: "clone_id",
            AgentScope.WORKTREE.value: "worktree_id",
            AgentScope.BRANCH.value: "branch",
        }
        if not include_expired:
            sql += " AND (expires_at IS NULL OR expires_at > ?)"
            params.append(time.time())
        if scope is not None:
            scope_val = scope.value
            sql += " AND scope = ?"
            params.append(scope_val)
        elif len(identity_scopes) == 1:
            scope_val = identity_scopes[0][1]
            sql += " AND scope = ?"
            params.append(scope_val)
            if not scope_id_val:
                scope_id_val = identity_scopes[0][0]
        elif len(identity_scopes) > 1:
            sql += " AND 0"
        elif root or repository_id:
            scope_val = AgentScope.REPOSITORY.value
            sql += " AND scope = ?"
            params.append(scope_val)
        elif scope_id_val:
            sql += " AND 0"

        primary_identity = ""
        if scope_val in {scope_name for _, scope_name in identity_scopes}:
            primary_identity = next(value for value, scope_name in identity_scopes if scope_name == scope_val)
        if identity_scopes:
            if scope is None:
                if len(identity_scopes) > 1:
                    sql += " AND 0"
                elif scope_val != identity_scopes[0][1]:
                    sql += " AND 0"
                else:
                    scope_id_val = identity_scopes[0][0]
            elif primary_identity:
                if scope_id_val and scope_id_val != primary_identity:
                    sql += " AND 0"
                else:
                    scope_id_val = primary_identity
            elif scope_val == AgentScope.GLOBAL.value:
                sql += " AND 0"

        if scope_val != AgentScope.GLOBAL.value:
            if scope_id_val:
                sql += " AND scope_id = ?"
                params.append(scope_id_val)
            elif scope_val is not None:
                if scope_val == AgentScope.REPOSITORY.value:
                    if not repository_id and not scope_id_val:
                        sql += " AND 0"
                elif scope_val in {AgentScope.TASK.value, AgentScope.SESSION.value}:
                    sql += " AND 0"
                else:
                    sql += " AND 0"
        elif scope_id_val:
            sql += " AND 0"
        if key is not None:
            sql += " AND key = ?"
            params.append(key)
        if status is not None:
            sql += " AND status = ?"
            params.append(status.value if hasattr(status, "value") else str(status))
        if record_id is not None:
            sql += " AND record_id = ?"
            params.append(str(record_id))
        if root and scope_val != AgentScope.REPOSITORY.value:
            canonical_root = _normalise_scope_root(root)
            sql += f" AND {_CONTEXT_ROOT_SQL} = ?"
            params.append(canonical_root)
        elif scope_val is None and not include_all_scopes:
            sql += " AND scope = ?"
            params.append(AgentScope.GLOBAL.value)
        if repository_id:
            provenance_repository_id = (
                "json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, "
                "'$.repository_id')"
            )
            sql += f" AND {provenance_repository_id} = ?"
            params.append(repository_id)
        if scope_val == AgentScope.REPOSITORY.value and not repository_id and not scope_id_val:
            sql += " AND 0"
        if kind is not None:
            sql += " AND kind = ?"
            params.append(kind.value if hasattr(kind, "value") else str(kind))
        if scope_val == AgentScope.TASK.value:
            # A task identity still requires its repository root.
            if not (root and (task_id_val or scope_id_val)):
                sql += " AND 0"
        if scope_val == AgentScope.SESSION.value and not session_id_val:
            sql += " AND 0"
        if scope_val in {AgentScope.CLONE.value, AgentScope.WORKTREE.value, AgentScope.BRANCH.value} and not root:
            sql += " AND 0"
        for identity_value, identity_scope in identity_scopes:
            if identity_scope == scope_val:
                continue
            identity_field = identity_fields[identity_scope]
            provenance_identity = (
                "json_extract(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, "
                f"'$.{identity_field}')"
            )
            sql += f" AND {provenance_identity} = ?"
            params.append(identity_value)

        base_sql = sql
        base_params = list(params)

        if query:
            escaped_q = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += " AND (key LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\')"
            pat = f"%{escaped_q}%"
            params.extend([pat, pat])

        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(_bounded_memory_limit(limit, self.max_query_limit))

        con = connect_sqlite(self.state_store.db_path)
        try:
            con.create_function(
                "canonical_scope_root",
                1,
                lambda value: _normalise_scope_root(str(value)) if value else "",
            )
            cur = con.execute(sql, tuple(params))
            exact_records = self._decode_memory_rows(cur.fetchall())

            if not query or not semantic:
                return exact_records

            # Hybrid Semantic Search: Vector Embeddings + FTS5 BM25 + Token Overlap
            base_id_sql = "SELECT record_id FROM agent_memory_records " + base_sql.split("FROM agent_memory_records ", 1)[1]

            fts_scores: dict[str, float] = {}
            clean_terms = [re.sub(r"[^\w_]", "", t) for t in query.split()]
            clean_terms = [t for t in clean_terms if len(t) > 1]
            if clean_terms:
                fts_query = " OR ".join(f'"{t}"' for t in clean_terms[:8])
                try:
                    fts_sql = (
                        "SELECT record_id, rank FROM agent_memory_fts "
                        f"WHERE agent_memory_fts MATCH ? AND record_id IN ({base_id_sql}) "
                        "ORDER BY rank LIMIT 100"
                    )
                    fts_cur = con.execute(fts_sql, (fts_query, *base_params))
                    for r_id, rk in fts_cur.fetchall():
                        fts_scores[r_id] = 1.0 / (1.0 + abs(float(rk)))
                except sqlite3.OperationalError as exc:
                    if "no such table: agent_memory_fts" not in str(exc).casefold():
                        raise

            vec_scores: dict[str, float] = {}
            embed_fn = getattr(services, "embed", None)
            if embed_fn and callable(embed_fn):
                try:
                    emb_res = embed_fn([query])
                    q_vec = emb_res.get("embeddings", [[]])[0]
                    if q_vec:
                        q_space = str(emb_res.get("embedding_space_id") or emb_res.get("model") or "").strip()
                        q_dim = len(q_vec)
                        emb_sql = (
                            "SELECT record_id, embedding, embedding_space_id, model_name, dimension "
                            "FROM agent_memory_embeddings "
                            f"WHERE record_id IN ({base_id_sql})"
                        )
                        cur_emb = con.execute(emb_sql, tuple(base_params))
                        exact_ids = {record.record_id for record in exact_records}
                        vector_heap: list[tuple[float, str]] = []
                        vector_limit = _bounded_memory_limit(limit, self.max_query_limit)
                        while rows := cur_emb.fetchmany(512):
                            valid_rows: list[tuple[str, list[float]]] = []
                            for r_id, emb_json, space, model, dimension in rows:
                                r_space = str(space or "").strip() or str(model or "").strip()
                                if not q_space or q_space != r_space:
                                    continue
                                try:
                                    if int(dimension or 0) != q_dim:
                                        continue
                                    rec_vec = json.loads(emb_json)
                                    if not isinstance(rec_vec, list) or len(rec_vec) != q_dim:
                                        continue
                                except (ValueError, TypeError, OverflowError, RecursionError):
                                    continue
                                valid_rows.append((r_id, rec_vec))
                            for r_id, score in self._embedding_similarities(q_vec, valid_rows):
                                if math.isfinite(score) and score >= min_score:
                                    if r_id in fts_scores or r_id in exact_ids:
                                        vec_scores[r_id] = score
                                    elif len(vector_heap) < vector_limit:
                                        heapq.heappush(vector_heap, (score, r_id))
                                    elif (score, r_id) > vector_heap[0]:
                                        heapq.heapreplace(vector_heap, (score, r_id))
                        vec_scores.update({r_id: score for score, r_id in vector_heap})
                except Exception:
                    pass

            cand_ids = set(fts_scores.keys()) | set(vec_scores.keys())
            cand_records: list[MemoryRecord] = []
            if cand_ids:
                candidate_ids = list(cand_ids)
                for start in range(0, len(candidate_ids), 500):
                    batch_ids = candidate_ids[start : start + 500]
                    placeholders = ",".join("?" for _ in batch_ids)
                    fetch_sql = base_sql + f" AND record_id IN ({placeholders})"
                    fetch_rows = con.execute(fetch_sql, tuple(base_params) + tuple(batch_ids)).fetchall()
                    cand_records.extend(self._decode_memory_rows(fetch_rows))

            cand_sql = base_sql + " ORDER BY updated_at DESC LIMIT 100"
            cand_rows = con.execute(cand_sql, tuple(base_params)).fetchall()
            seen_cand = {r.record_id for r in cand_records}
            for rec in self._decode_memory_rows(cand_rows):
                if rec.record_id not in seen_cand:
                    cand_records.append(rec)
                    seen_cand.add(rec.record_id)

            scored: list[tuple[float, MemoryRecord]] = []
            seen_ids = set()

            for rec in exact_records:
                seen_ids.add(rec.record_id)
                v_s = vec_scores.get(rec.record_id, 0.0)
                f_s = fts_scores.get(rec.record_id, 0.0)
                base = 1.0 + (v_s * 0.5 + f_s * 0.3)
                scored.append((base, rec))

            for rec in cand_records:
                if rec.record_id not in seen_ids:
                    seen_ids.add(rec.record_id)
                    v_s = vec_scores.get(rec.record_id, 0.0)
                    f_s = fts_scores.get(rec.record_id, 0.0)
                    score = v_s * 0.7 + f_s * 0.3
                    if score >= min_score:
                        scored.append((score, rec))

            scored.sort(key=lambda x: x[0], reverse=True)
            return [rec for _, rec in scored[:limit]]
        finally:
            con.close()

    def _decode_memory_rows(self, rows: Collection[tuple[Any, ...]]) -> list[MemoryRecord]:
        records: list[MemoryRecord] = []
        for row in rows:
            try:
                record = self._row_to_record(row)
            except (TypeError, ValueError, OverflowError):
                continue
            if record.sensitivity != "normal":
                continue
            if not isinstance(record.provenance, Mapping):
                continue
            if any(not isinstance(evidence_id, str) for evidence_id in record.evidence_ids):
                continue
            records.append(_sanitise_memory_record(record, reject_sensitive=False))
        return records

    def _embedding_similarities(
        self, query: list[float], rows: list[tuple[str, list[float]]],
    ) -> Iterator[tuple[str, float]]:
        if _NUMPY_AVAILABLE and len(rows) > 4:
            try:
                matrix = np.asarray([vector for _, vector in rows])
            except (TypeError, ValueError, OverflowError):
                pass
            else:
                if matrix.shape == (len(rows), len(query)) and matrix.dtype.kind in "biuf":
                    with np.errstate(over="ignore", invalid="ignore"):
                        matrix = matrix.astype(np.float32, copy=False)
                        q = np.asarray(query, dtype=np.float32)
                        q_norm = float(np.linalg.norm(q))
                        if not math.isfinite(q_norm) or q_norm <= 0:
                            return
                        norms = np.linalg.norm(matrix, axis=1) * q_norm
                        norms[norms == 0] = 1.0
                        scores = (matrix @ q) / norms
                    for (record_id, _), score in zip(rows, scores):
                        yield record_id, float(score)
                    return
        for record_id, vector in rows:
            try:
                score = self._cosine_similarity(query, vector)
            except (TypeError, ValueError, OverflowError):
                continue
            yield record_id, score

    @staticmethod
    def _cosine_similarity(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    def set_embedding(
        self,
        record_id: str,
        embedding: list[float],
        *,
        model_name: str = "",
        embedding_space_id: str = "",
        dimension: int | None = None,
    ) -> bool:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return False
        self._init_table()
        now = time.time()
        emb_json = json_dumps([round(float(x), 5) for x in embedding])
        dim = int(dimension if dimension is not None else len(embedding))
        m_name = str(model_name or "").strip()
        space_id = str(embedding_space_id or m_name or "").strip()
        with self._lock:
            def _insert():
                con = connect_sqlite(self.state_store.db_path)
                try:
                    with con:
                        con.execute(
                            """
                            INSERT INTO agent_memory_embeddings(
                                record_id, embedding, created_at, embedding_space_id, model_name, dimension
                            )
                            VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(record_id) DO UPDATE SET
                                embedding = excluded.embedding,
                                created_at = excluded.created_at,
                                embedding_space_id = excluded.embedding_space_id,
                                model_name = excluded.model_name,
                                dimension = excluded.dimension
                            """,
                            (record_id, emb_json, now, space_id, m_name, dim),
                        )
                finally:
                    con.close()
            retry_busy(_insert, retries=5, base_delay_seconds=0.02)
        return True

    store_embedding = set_embedding

    def reap_expired(self, now: float | None = None) -> int:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return 0
        self._init_table()
        cutoff = float(time.time() if now is None else now)
        with self._lock:
            def _do_reap() -> tuple[int, list[AgentEvent]]:
                con = connect_sqlite(self.state_store.db_path, isolation_level=None)
                try:
                    with self.state_store.ordered_event_publication(con) as publish:
                        events: list[AgentEvent] = []
                        with write_transaction(
                            con, max_duration_seconds=2.0, rollback_label="expired memory reap"
                        ):
                            expired_rows = con.execute(
                                """
                                SELECT record_id, scope, scope_id, key, expires_at
                                FROM agent_memory_records
                                WHERE expires_at IS NOT NULL AND expires_at <= ?
                                ORDER BY record_id
                                """,
                                (cutoff,),
                            ).fetchall()
                            for row in expired_rows:
                                record_id = str(row[0])
                                event = AgentEvent.create(
                                    stream_id=_memory_event_stream_id(
                                        AgentScope(str(row[1])),
                                        str(row[2] or ""),
                                        str(row[3] or record_id),
                                    ),
                                    kind="memory.expired",
                                    payload={
                                        "record_id": record_id,
                                        "expires_at": float(row[4]),
                                    },
                                    idempotency_key=f"expired_{record_id}",
                                    actor="system",
                                )
                                appended = self.state_store.append_in_transaction(
                                    con,
                                    event,
                                    strict_idempotency=False,
                                )
                                if not appended.duplicate and appended.event is not None:
                                    events.append(appended.event)
                            count = int(
                                con.execute(
                                    "DELETE FROM agent_memory_records WHERE expires_at IS NOT NULL AND expires_at <= ?",
                                    (cutoff,),
                                ).rowcount
                            )
                            if count > 0:
                                con.execute(
                                    "DELETE FROM agent_memory_embeddings WHERE record_id NOT IN (SELECT record_id FROM agent_memory_records)"
                                )
                                try:
                                    con.execute(
                                        "DELETE FROM agent_memory_fts WHERE record_id NOT IN (SELECT record_id FROM agent_memory_records)"
                                    )
                                except Exception:
                                    pass
                                try:
                                    con.execute(
                                        "DELETE FROM agent_entity_relations WHERE source_entity NOT IN (SELECT record_id FROM agent_memory_records) AND target_entity NOT IN (SELECT record_id FROM agent_memory_records)"
                                    )
                                except Exception:
                                    pass
                        publish(events)
                        return count, events
                finally:
                    con.close()
            count, _events = retry_busy(_do_reap, retries=5, base_delay_seconds=0.02)
            return count

    def count(self) -> int:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return 0
        self._init_table()
        con = connect_sqlite(self.state_store.db_path)
        try:
            row = con.execute("SELECT COUNT(1) FROM agent_memory_records").fetchone()
            return int(row[0]) if row else 0
        finally:
            con.close()

    def _save_record(self, record: MemoryRecord) -> None:
        if not self.state_store.enabled:
            return
        self._init_table()

        def _do_save() -> None:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                with write_transaction(
                    con,
                    max_duration_seconds=5.0,
                    rollback_label="agent memory projection",
                ):
                    self._save_record_row(con, record)
            finally:
                con.close()

        retry_busy(_do_save, retries=5, base_delay_seconds=0.02)

    def _save_record_and_event(self, record: MemoryRecord, event: AgentEvent) -> MemoryRecord:
        if not self.state_store.enabled:
            return record
        self._init_table()
        def _do_save() -> tuple[MemoryRecord, AgentEvent | None]:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                persisted_event: AgentEvent | None = None
                with write_transaction(
                    con,
                    max_duration_seconds=5.0,
                    rollback_label="agent memory projection event",
                ):
                    existing_event = con.execute(
                        "SELECT stream_id, seq, event_id, kind, payload, idempotency_key, "
                        "correlation_id, actor, created_at FROM agent_events "
                        "WHERE stream_id = ? AND idempotency_key = ?",
                        (event.stream_id, event.idempotency_key),
                    ).fetchone()
                    if existing_event:
                        checked = self.state_store.append_in_transaction(
                            con, event, strict_idempotency=True
                        )
                        if checked.error or checked.event is None:
                            raise RuntimeError(checked.error or "memory duplicate event append returned no persisted event")
                        if not checked.duplicate:
                            raise RuntimeError("memory event disappeared during duplicate reconciliation")
                        row = con.execute(
                            """
                            SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source,
                                   evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id,
                                   quarantine_reason, provenance, created_at, updated_at, expires_at
                            FROM agent_memory_records WHERE record_id = ?
                            """,
                            (record.record_id,),
                        ).fetchone()
                        saved = self._row_to_record(row) if row else record
                        if row is None:
                            self._save_record_row(con, record)
                    else:
                        self._save_record_row(con, record)
                        appended = self.state_store.append_in_transaction(
                            con, event, strict_idempotency=True
                        )
                        if appended.error or appended.event is None:
                            raise RuntimeError(appended.error or "memory event append returned no persisted event")
                        if appended.duplicate:
                            raise RuntimeError("memory projection/event idempotency mismatch")
                        persisted_event = appended.event
                        saved = record
                return saved, persisted_event
            finally:
                con.close()

        with self.state_store._append_publish_lock:
            saved, persisted = retry_busy(_do_save, retries=5, base_delay_seconds=0.02)
            if persisted is not None:
                self.state_store._publish(persisted)
        return saved

    def _save_record_row(self, con: Any, record: MemoryRecord) -> None:
        record = _sanitise_memory_record(record)
        con.execute(
            """
            INSERT INTO agent_memory_records (
                record_id, kind, scope, scope_id, key, value, status, confidence, source,
                evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id,
                quarantine_reason, provenance, created_at, updated_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                kind = excluded.kind,
                scope = excluded.scope,
                scope_id = excluded.scope_id,
                key = excluded.key,
                value = excluded.value,
                status = excluded.status,
                confidence = excluded.confidence,
                source = excluded.source,
                evidence_ids = excluded.evidence_ids,
                sensitivity = excluded.sensitivity,
                contradicts_record_id = excluded.contradicts_record_id,
                supersedes_record_id = excluded.supersedes_record_id,
                quarantine_reason = excluded.quarantine_reason,
                provenance = excluded.provenance,
                updated_at = excluded.updated_at,
                expires_at = excluded.expires_at
            """,
            (
                record.record_id,
                record.kind.value,
                record.scope.value,
                record.scope_id,
                record.key,
                json_dumps(record.value),
                record.status.value,
                record.confidence,
                record.source,
                json_dumps(list(record.evidence_ids)),
                record.sensitivity,
                record.contradicts_record_id,
                record.supersedes_record_id,
                record.quarantine_reason,
                json_dumps(record.provenance),
                record.created_at,
                record.updated_at,
                record.expires_at,
            ),
        )
        fts_table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'agent_memory_fts'"
        ).fetchone()
        if fts_table is None:
            return
        val_str = json_dumps(record.value) if isinstance(record.value, (dict, list)) else str(record.value)
        con.execute("DELETE FROM agent_memory_fts WHERE record_id = ?", (record.record_id,))
        con.execute(
            "INSERT INTO agent_memory_fts(record_id, key, value) VALUES(?, ?, ?)",
            (record.record_id, str(record.key), val_str),
        )

    def _row_to_record(self, row: tuple[Any, ...]) -> MemoryRecord:
        (
            record_id,
            kind_val,
            scope_val,
            scope_id,
            key,
            val_raw,
            status_val,
            confidence,
            source,
            evidence_ids_raw,
            sensitivity,
            contradicts_record_id,
            supersedes_record_id,
            quarantine_reason,
            provenance_raw,
            created_at,
            updated_at,
            expires_at,
        ) = row
        return MemoryRecord(
            record_id=record_id,
            kind=MemoryKind(kind_val),
            scope=AgentScope.parse(scope_val, AgentScope.REPOSITORY),
            scope_id=scope_id,
            key=key,
            value=json.loads(val_raw) if val_raw else None,
            confidence=float(confidence),
            status=MemoryStatus(status_val),
            source=source,
            evidence_ids=_normalise_memory_evidence_ids(json.loads(evidence_ids_raw) if evidence_ids_raw else ()),
            sensitivity=sensitivity,
            contradicts_record_id=contradicts_record_id,
            supersedes_record_id=supersedes_record_id,
            quarantine_reason=quarantine_reason,
            provenance=json.loads(provenance_raw) if provenance_raw else {},
            created_at=float(created_at),
            updated_at=float(updated_at),
            expires_at=float(expires_at) if expires_at is not None else None,
        )

    def delete(
        self,
        record_id: str,
        *,
        scope: AgentScope | str | None = None,
        scope_id: str | None = None,
        root: str | None = None,
        repository_id: str | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        clone_id: str | None = None,
        worktree_id: str | None = None,
        branch: str | None = None,
    ) -> bool:
        # Never derive authorization from the record being deleted. Callers must
        # provide the scope identity they already verified.
        if isinstance(scope, AgentScope):
            parsed_scope = scope
        elif isinstance(scope, str):
            try:
                parsed_scope = AgentScope.parse(scope, default=None)
            except ValueError:
                return False
        else:
            return False
        scope_value = parsed_scope.value
        if parsed_scope in {AgentScope.TASK, AgentScope.CLONE, AgentScope.WORKTREE, AgentScope.BRANCH} and not root:
            return False
        for supplied_identity in (root, scope_id):
            if supplied_identity is not None and (
                not isinstance(supplied_identity, str)
                or not supplied_identity
                or supplied_identity != supplied_identity.strip()
            ):
                return False
        if parsed_scope is AgentScope.REPOSITORY and (
            not isinstance(repository_id, str)
            or not repository_id
            or repository_id != repository_id.strip()
        ):
            return False
        scope_identity_key = {
            AgentScope.TASK: "task_id",
            AgentScope.SESSION: "session_id",
            AgentScope.CLONE: "clone_id",
            AgentScope.WORKTREE: "worktree_id",
            AgentScope.BRANCH: "branch",
        }.get(parsed_scope)
        supplied_scope_identity = {
            "task_id": task_id,
            "session_id": session_id,
            "clone_id": clone_id,
            "worktree_id": worktree_id,
            "branch": branch,
        }.get(scope_identity_key)
        if supplied_scope_identity is not None and (
            not isinstance(supplied_scope_identity, str)
            or not supplied_scope_identity
            or supplied_scope_identity != supplied_scope_identity.strip()
        ):
            return False
        identity_values = {
            "root": root if isinstance(root, str) else "",
            "repository_id": (
                repository_id
                if isinstance(repository_id, str)
                else str(repository_id or "").strip()
            ),
            "task_id": str(task_id or "").strip(),
            "session_id": str(session_id or "").strip(),
            "clone_id": str(clone_id or "").strip(),
            "worktree_id": str(worktree_id or "").strip(),
            "branch": str(branch or "").strip(),
        }
        scope_id_value = scope_id if isinstance(scope_id, str) else ""
        if scope_identity_key:
            supplied_scope_identity = identity_values[scope_identity_key]
            if supplied_scope_identity:
                if scope_id_value and scope_id_value != supplied_scope_identity:
                    return False
                scope_id_value = supplied_scope_identity
            if not scope_id_value:
                return False
        elif parsed_scope is AgentScope.REPOSITORY:
            if not identity_values["repository_id"]:
                return False
        elif parsed_scope is AgentScope.GLOBAL:
            # The single owner's global scope has no identity partition.
            # Supplied project/task/session identities still constrain provenance.
            scope_id_value = ""
        elif not scope_id_value:
            return False
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return False
        canonical_record = self.get(
            record_id,
            scope=parsed_scope,
            scope_id=scope_id_value,
            root=identity_values["root"] or None,
            repository_id=identity_values["repository_id"] or None,
            task_id=identity_values["task_id"] or None,
            session_id=identity_values["session_id"] or None,
            clone_id=identity_values["clone_id"] or None,
            worktree_id=identity_values["worktree_id"] or None,
            branch=identity_values["branch"] or None,
        )
        if canonical_record and canonical_record.provenance.get("_agent_project_scope"):
            return False
        self._init_table()

        def _do_delete() -> tuple[bool, AgentEvent | None]:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                with self.state_store.ordered_event_publication(con) as publish:
                    with write_transaction(con, max_duration_seconds=5.0, rollback_label="agent memory delete"):
                        if parsed_scope is AgentScope.REPOSITORY and not scope_id_value:
                            row = con.execute(
                                """
                                SELECT scope_id, key, provenance
                                FROM agent_memory_records
                                WHERE record_id = ? AND scope = ?
                                """,
                                (record_id, scope_value),
                            ).fetchone()
                        else:
                            row = con.execute(
                                """
                                SELECT scope_id, key, provenance
                                FROM agent_memory_records
                                WHERE record_id = ? AND scope = ? AND scope_id = ?
                                """,
                                (record_id, scope_value, scope_id_value),
                            ).fetchone()
                        if row is None:
                            return False, None
                        stored_scope_id = str(row[0] or "")
                        provenance_valid = False
                        provenance: Any = {}
                        try:
                            if isinstance(row[2], str):
                                provenance = json.loads(row[2])
                                provenance_valid = isinstance(provenance, dict)
                        except (TypeError, ValueError):
                            provenance = {}
                        if not isinstance(provenance, dict):
                            provenance = {}
                            provenance_valid = False
                        if not provenance_valid:
                            return False, None
                        if _RETIRED_TENANT_IDENTITY_FIELDS.intersection(provenance):
                            raise RuntimeError("retired memory identity found; explicit offline data conversion is required")
                        for identity_key, expected in identity_values.items():
                            if not expected or identity_key == scope_identity_key:
                                continue
                            if identity_key == "root":
                                actual_root = provenance.get("root")
                                if (
                                    not isinstance(actual_root, str)
                                    or not actual_root
                                    or actual_root != actual_root.strip()
                                ):
                                    return False, None
                                actual = actual_root
                                if not actual or _normalise_scope_root(actual) != _normalise_scope_root(expected):
                                    return False, None
                            elif str(provenance.get(identity_key, "") or "").strip() != expected:
                                return False, None

                        stream_id = _memory_event_stream_id(
                            parsed_scope,
                            str(row[0] or ""),
                            str(row[1] or record_id),
                        )
                        event = AgentEvent.create(
                            stream_id=stream_id,
                            kind="memory.deleted",
                            payload={"record_id": record_id},
                            idempotency_key=f"deleted_{record_id}",
                            actor="memory-store",
                        )
                        appended = self.state_store.append_in_transaction(
                            con,
                            event,
                            strict_idempotency=True,
                        )
                        if appended.error or appended.event is None:
                            raise RuntimeError(appended.error or "memory deletion event append returned no persisted event")

                        cur = con.execute(
                            "DELETE FROM agent_memory_records WHERE record_id = ? AND scope = ? AND scope_id = ?",
                            (record_id, scope_value, stored_scope_id),
                        )
                        cnt = cur.rowcount
                        if cnt <= 0:
                            raise RuntimeError("memory record disappeared during deletion")
                        if cnt > 0:
                            con.execute(
                                "DELETE FROM agent_memory_embeddings WHERE record_id = ?",
                                (record_id,),
                            )
                            if con.execute(
                                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_memory_fts'"
                            ).fetchone() is not None:
                                con.execute(
                                    "DELETE FROM agent_memory_fts WHERE record_id = ?",
                                    (record_id,),
                                )
                            try:
                                relation_root = _canonical_relation_root(provenance.get("root"))
                                relation_repository_id = _canonical_relation_repository_id(provenance.get("repository_id"))
                            except ValueError:
                                pass
                            else:
                                con.execute(
                                    f"DELETE FROM agent_entity_relations WHERE repository_id = ? AND {_RELATION_ROOT_SQL} = ?"
                                    " AND (source_entity = ? OR target_entity = ?)",
                                    (relation_repository_id, relation_root, record_id, record_id),
                                )
                    publish([appended.event])
                    return True, appended.event
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except sqlite3.Error as rollback_error:
                    logging.getLogger(__name__).warning(
                        "memory_delete_rollback_failed exception_type=%s",
                        type(rollback_error).__name__,
                    )
                raise
            finally:
                con.close()

        deleted, _ = retry_busy(
            _do_delete,
            retries=5,
            base_delay_seconds=0.02,
        )
        return deleted

    def compact(
        self,
        *,
        scope: AgentScope | str | None = None,
        older_than_seconds: float = 0.0,
        min_records: int = 3,
        target_scope: AgentScope | str | None = None,
        actor: str = "compactor",
    ) -> dict[str, Any]:
        """Compact older or fragmented memories of the same scope/kind into a digest record."""
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return {"success": False, "compacted_groups": 0, "compacted_records": 0, "created_records": []}

        now = time.time()
        self._init_table()
        scope_value = (
            scope.value if hasattr(scope, "value")
            else (AgentScope.parse(scope, AgentScope.REPOSITORY).value if scope is not None else None)
        )
        select_sql = (
            "SELECT record_id, kind, scope, scope_id, key, value, status, confidence, source, "
            "evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id, "
            "quarantine_reason, provenance, created_at, updated_at, expires_at "
            "FROM agent_memory_records WHERE (expires_at IS NULL OR expires_at > ?)"
        )
        select_params: list[Any] = [now]
        if scope_value is not None:
            select_sql += " AND scope = ?"
            select_params.append(scope_value)
        select_sql += " ORDER BY updated_at DESC LIMIT 1000"
        con = connect_sqlite(self.state_store.db_path)
        try:
            records = self._decode_memory_rows(con.execute(select_sql, tuple(select_params)).fetchall())
        finally:
            con.close()
        candidates = [
            r for r in records
            if r.status in (MemoryStatus.ACTIVE, MemoryStatus.CONFIRMED)
            and r.scope not in (AgentScope.TASK, AgentScope.BRANCH)
            and not r.provenance.get("_agent_project_scope")
            and not r.key.startswith("compacted_")
            and (older_than_seconds <= 0.0 or (now - r.updated_at) >= older_than_seconds)
        ]

        groups: dict[tuple[AgentScope, str, MemoryKind, str], list[MemoryRecord]] = defaultdict(list)
        for r in candidates:
            provenance_key = json_dumps(r.provenance or {}, sort_keys=True)
            groups[(r.scope, r.scope_id, r.kind, provenance_key)].append(r)

        created_records: list[dict[str, Any]] = []
        total_compacted = 0

        for (grp_scope, grp_scope_id, grp_kind, provenance_key), grp_records in groups.items():
            if len(grp_records) < max(2, min_records):
                continue

            out_scope = grp_scope
            if target_scope is not None:
                out_scope = AgentScope.parse(target_scope, grp_scope)

            group_identity = json_dumps(
                [
                    grp_scope.value,
                    grp_scope_id,
                    grp_kind.value,
                    provenance_key,
                    sorted(record.record_id for record in grp_records),
                ],
                sort_keys=True,
            )
            digest_suffix = hashlib.sha256(group_identity.encode("utf-8")).hexdigest()[:12]
            digest_key = f"compacted_{grp_kind.value}_{int(now)}_{digest_suffix}"
            all_ev: set[str] = set()
            for r in grp_records:
                all_ev.update(r.evidence_ids)

            avg_conf = sum(r.confidence for r in grp_records) / len(grp_records)

            digest_value = {
                "type": "compacted_memory_digest",
                "kind": grp_kind.value,
                "record_count": len(grp_records),
                "keys": [r.key for r in grp_records if r.key],
                "items": [
                    {"key": r.key, "value": r.value, "confidence": r.confidence, "created_at": r.created_at}
                    for r in grp_records
                ],
                "summary": f"Compacted digest of {len(grp_records)} {grp_kind.value} records across sessions."
            }

            digest_record = MemoryRecord.create(
                kind=grp_kind,
                scope=out_scope,
                scope_id=grp_scope_id if out_scope == grp_scope else "",
                key=digest_key,
                value=digest_value,
                confidence=round(avg_conf, 3),
                provenance=dict(grp_records[0].provenance),
                status=MemoryStatus.CONFIRMED if out_scope != grp_scope else MemoryStatus.ACTIVE,
                source="memory_compactor",
                evidence_ids=tuple(sorted(all_ev)),
            )
            digest_record = replace(
                digest_record,
                record_id=f"mem_{digest_suffix}",
                key=f"compacted_{grp_kind.value}_{digest_suffix}",
                created_at=min(record.created_at for record in grp_records),
                updated_at=max(record.updated_at for record in grp_records),
            )
            digest_key = digest_record.key

            superseded_records = [
                source.with_superseded_by(digest_record.record_id)
                for source in grp_records
            ]
            relation_specs = [
                (source.record_id, "compacted_into", digest_record.record_id, 1.0)
                for source in grp_records
            ]
            try:
                relation_root = _canonical_relation_root(digest_record.provenance.get("root"))
                relation_repository_id = _canonical_relation_repository_id(
                    digest_record.provenance.get("repository_id")
                )
                relation_specs.extend(self._auto_link_specs(digest_record))
            except (AttributeError, TypeError, ValueError):
                relation_specs = []
                relation_root = ""
                relation_repository_id = ""
            relation_rows = [
                (
                    f"rel_{uuid.uuid4().hex[:12]}",
                    relation_repository_id,
                    source,
                    relation,
                    target,
                    weight,
                    json_dumps(
                        {"root": relation_root, "provenance": {"repository_id": relation_repository_id}},
                        ensure_ascii=False,
                    ),
                )
                for source, relation, target, weight in relation_specs
            ]
            compaction_event = AgentEvent.create(
                stream_id=_memory_event_stream_id(out_scope, digest_record.scope_id, digest_key),
                kind="memory.compacted",
                payload={
                    "digest_record_id": digest_record.record_id,
                    "compacted_count": len(grp_records),
                    "source_record_ids": [r.record_id for r in grp_records],
                },
                idempotency_key=f"compact_{digest_record.record_id}",
                actor=actor,
            )

            self._publish_canonical_scoped_memory(digest_record)
            for record in superseded_records:
                self._publish_canonical_scoped_memory(record)

            def _commit_group(con: Any) -> list[AgentEvent]:
                published: list[AgentEvent] = []
                with write_transaction(con, max_duration_seconds=5.0, rollback_label="agent memory compaction"):
                    records_to_event = [digest_record, *superseded_records]
                    for record in records_to_event:
                        record_event = AgentEvent.create(
                            stream_id=_memory_event_stream_id(record.scope, record.scope_id, record.key or record.record_id),
                            kind="memory.recorded",
                            payload=record.to_dict(),
                            idempotency_key=f"compact-record:{digest_record.record_id}:{record.record_id}",
                            actor=actor,
                        )
                        appended = self.state_store.append_in_transaction(
                            con, record_event, strict_idempotency=True
                        )
                        if appended.error or appended.event is None:
                            raise RuntimeError(appended.error or "compaction record append returned no persisted event")
                        if appended.duplicate:
                            raise RuntimeError("compaction record event already exists without its projection commit")
                        if appended.event:
                            published.append(appended.event)
                        self._save_record_row(con, record)

                    for relation_index, (relation_id, repository_id, source_id, relation, target_id, weight, relation_meta) in enumerate(relation_rows):
                        con.execute(
                            """
                            INSERT INTO agent_entity_relations (
                                relation_id, repository_id, source_entity, relation, target_entity, weight,
                                metadata, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (relation_id, repository_id, source_id, relation, target_id, weight,
                             relation_meta, now, now),
                        )
                        relation_event = AgentEvent.create(
                            stream_id=_relation_event_stream_id(repository_id, relation_root, source_id, target_id),
                            kind="relation.recorded",
                            payload={
                                "relation_id": relation_id,
                                "source": source_id,
                                "relation": relation,
                                "target": target_id,
                                "weight": weight,
                                "repository_id": repository_id,
                                "metadata": {"root": relation_root},
                            },
                            idempotency_key=f"compact-relation:{digest_record.record_id}:{relation_index}",
                            actor=actor,
                        )
                        appended = self.state_store.append_in_transaction(
                            con, relation_event, strict_idempotency=True
                        )
                        if appended.error or appended.event is None:
                            raise RuntimeError(appended.error or "compaction relation append returned no persisted event")
                        if appended.duplicate:
                            raise RuntimeError("compaction relation event already exists without its projection commit")
                        if appended.event:
                            published.append(appended.event)

                    appended = self.state_store.append_in_transaction(
                        con, compaction_event, strict_idempotency=True
                    )
                    if appended.error or appended.event is None:
                        raise RuntimeError(appended.error or "memory compaction append returned no persisted event")
                    if appended.duplicate:
                        raise RuntimeError("compaction event already exists without its projection commit")
                    if appended.event:
                        published.append(appended.event)
                    return published
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                with self.state_store.ordered_event_publication(con) as publish_committed:
                    persisted_events = retry_busy(
                        lambda: _commit_group(con), retries=5, base_delay_seconds=0.02
                    )
                    publish_committed(persisted_events)
            finally:
                con.close()
            total_compacted += len(grp_records)
            created_records.append(digest_record.to_dict())

        return {
            "success": True,
            "compacted_groups": len(created_records),
            "compacted_records": total_compacted,
            "created_records": created_records,
        }

    def record_relation(
        self,
        source: str,
        relation: str,
        target: str,
        *,
        root: str,
        repository_id: str,
        weight: float = 1.0,
        metadata: dict[str, Any] | None = None,
        actor: str = "agent",
    ) -> dict[str, Any]:
        canonical_root = _canonical_relation_root(root)
        canonical_repository_id = _canonical_relation_repository_id(repository_id)
        relation_metadata = dict(metadata or {})
        if "root" in relation_metadata and relation_metadata["root"] != canonical_root:
            raise ValueError("relation metadata root must match root")
        relation_metadata["root"] = canonical_root
        self._init_table()
        rel_id = f"rel_{uuid.uuid4().hex[:12]}"
        now = time.time()
        meta_json = json_dumps(relation_metadata, ensure_ascii=False)
        event = AgentEvent.create(
            stream_id=_relation_event_stream_id(canonical_repository_id, canonical_root, source.strip(), target.strip()),
            kind="relation.recorded",
            payload={"relation_id": rel_id, "source": source, "relation": relation, "target": target, "weight": weight, "repository_id": canonical_repository_id, "metadata": relation_metadata},
            actor=actor,
        )

        def _insert() -> AgentEvent | None:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                with write_transaction(con, max_duration_seconds=5.0, rollback_label="agent memory relation"):
                    con.execute(
                        """
                        INSERT INTO agent_entity_relations (
                            relation_id, repository_id, source_entity, relation, target_entity, weight, metadata, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (rel_id, canonical_repository_id, source.strip(), relation.strip(), target.strip(), float(weight), meta_json, now, now),
                    )
                    appended = self.state_store.append_in_transaction(
                        con, event, strict_idempotency=True
                    )
                    if appended.error or appended.event is None:
                        raise RuntimeError(appended.error or "relation event append returned no persisted event")
                    if appended.duplicate:
                        raise RuntimeError("relation projection/event idempotency mismatch")
                    return appended.event
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                con.close()
        with self.state_store._append_publish_lock:
            persisted = retry_busy(_insert, retries=5, base_delay_seconds=0.02)
            if persisted is not None:
                self.state_store._publish(persisted)
        return {
            "success": True,
            "relation_id": rel_id,
            "source_entity": source,
            "relation": relation,
            "target_entity": target,
            "repository_id": canonical_repository_id,
            "weight": weight,
            "metadata": relation_metadata,
        }

    def find_relations(
        self,
        entity: str = "",
        *,
        root: str,
        repository_id: str,
        source_entity: str | None = None,
        target_entity: str | None = None,
        direction: str = "both",
        relation: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        canonical_root = _canonical_relation_root(root)
        canonical_repository_id = _canonical_relation_repository_id(repository_id)
        self._init_table()
        def _fetch():
            con = connect_sqlite(self.state_store.db_path)
            try:
                params: list[Any] = [canonical_repository_id, canonical_root]
                where_clauses: list[str] = ["repository_id = ?", f"{_RELATION_ROOT_SQL} = ?"]
                if source_entity and target_entity:
                    where_clauses.append("source_entity = ? AND target_entity = ?")
                    params.extend([source_entity.strip(), target_entity.strip()])
                elif source_entity:
                    where_clauses.append("source_entity = ?")
                    params.append(source_entity.strip())
                elif target_entity:
                    where_clauses.append("target_entity = ?")
                    params.append(target_entity.strip())
                elif entity:
                    ent = entity.strip()
                    if direction == "out":
                        where_clauses.append("source_entity = ?")
                        params.append(ent)
                    elif direction == "in":
                        where_clauses.append("target_entity = ?")
                        params.append(ent)
                    else:
                        where_clauses.append("(source_entity = ? OR target_entity = ?)")
                        params.extend([ent, ent])
                if relation:
                    where_clauses.append("relation = ?")
                    params.append(relation.strip())
                sql = "SELECT relation_id, source_entity, relation, target_entity, weight, metadata, updated_at FROM agent_entity_relations"
                if where_clauses:
                    sql += " WHERE " + " AND ".join(where_clauses)
                sql += " ORDER BY weight DESC, updated_at DESC LIMIT ?"
                params.append(max(1, int(limit)))
                cur = con.execute(sql, params)
                results = []
                for row in cur.fetchall():
                    results.append({
                        "relation_id": row[0],
                        "source_entity": row[1],
                        "relation": row[2],
                        "target_entity": row[3],
                        "weight": float(row[4]),
                        "metadata": json.loads(row[5]) if row[5] else {},
                        "updated_at": float(row[6]),
                    })
                return results
            finally:
                con.close()
        return retry_busy(_fetch, retries=5, base_delay_seconds=0.02)

    def traverse_graph(
        self,
        start_entity: str,
        *,
        root: str,
        repository_id: str,
        max_depth: int = 2,
        max_nodes: int = 50,
    ) -> dict[str, Any]:
        """Return a bounded subgraph with up to 1,000 highest-ranked edges."""
        canonical_root = _canonical_relation_root(root)
        canonical_repository_id = _canonical_relation_repository_id(repository_id)
        self._init_table()
        start = start_entity.strip()
        if not start:
            return {
                "success": True,
                "start_entity": start_entity,
                "nodes": [],
                "edges": [],
                "total_nodes": 0,
                "total_edges": 0,
                "truncated": False,
            }

        limit_nodes = max(1, min(1000, int(max_nodes)))
        limit_depth = max(0, min(10, int(max_depth)))

        def _fetch():
            con = connect_sqlite(self.state_store.db_path)
            try:
                visited: dict[str, int] = {start: 0}
                queue: list[tuple[str, int]] = [(start, 0)]
                truncated = False

                while queue:
                    curr, depth = queue.pop(0)
                    if depth >= limit_depth:
                        continue
                    cur = con.execute(
                        f"""
                        SELECT CASE WHEN source_entity = ? THEN target_entity ELSE source_entity END
                        FROM agent_entity_relations
                        WHERE repository_id = ? AND {_RELATION_ROOT_SQL} = ? AND (source_entity = ? OR target_entity = ?)
                        """,
                        (curr, canonical_repository_id, canonical_root, curr, curr),
                    )
                    for (neighbor,) in cur:
                        neighbor_str = str(neighbor or "").strip()
                        if not neighbor_str:
                            continue
                        if neighbor_str not in visited:
                            if len(visited) >= limit_nodes:
                                truncated = True
                                break
                            visited[neighbor_str] = depth + 1
                            queue.append((neighbor_str, depth + 1))
                    if truncated:
                        cur.close()
                        break

                node_list = sorted(visited.keys())
                if not node_list:
                    return {
                        "success": True,
                        "start_entity": start_entity,
                        "nodes": [],
                        "edges": [],
                        "total_nodes": 0,
                        "total_edges": 0,
                        "truncated": False,
                    }

                placeholders = ",".join("?" for _ in node_list)
                edge_sql = f"""
                SELECT relation_id, source_entity, relation, target_entity, weight, metadata, updated_at
                FROM agent_entity_relations
                WHERE repository_id = ? AND {_RELATION_ROOT_SQL} = ?
                  AND source_entity IN ({placeholders}) AND target_entity IN ({placeholders})
                ORDER BY weight DESC, updated_at DESC, relation_id
                LIMIT ?
                """
                cur_edges = con.execute(
                    edge_sql, (canonical_repository_id, canonical_root, *node_list, *node_list, _MAX_GRAPH_EDGES + 1),
                )
                collected_edges = []
                seen_edges = set()
                for index, row in enumerate(cur_edges):
                    if index == _MAX_GRAPH_EDGES:
                        truncated = True
                        break
                    rel_id = str(row[0] or "")
                    edge_key = rel_id or (str(row[1]), str(row[2]), str(row[3]))
                    if edge_key in seen_edges:
                        continue
                    seen_edges.add(edge_key)
                    meta_raw = row[5]
                    try:
                        meta_dict = json.loads(meta_raw) if meta_raw else {}
                    except Exception:
                        meta_dict = {}
                    collected_edges.append({
                        "relation_id": rel_id,
                        "source_entity": str(row[1] or ""),
                        "relation": str(row[2] or ""),
                        "target_entity": str(row[3] or ""),
                        "weight": float(row[4]) if row[4] is not None else 1.0,
                        "metadata": meta_dict,
                        "updated_at": float(row[6]) if row[6] is not None else 0.0,
                    })

                return {
                    "success": True,
                    "start_entity": start_entity,
                    "nodes": node_list,
                    "edges": collected_edges,
                    "total_nodes": len(node_list),
                    "total_edges": len(collected_edges),
                    "truncated": truncated,
                }
            finally:
                con.close()

        return retry_busy(_fetch, retries=5, base_delay_seconds=0.02)
